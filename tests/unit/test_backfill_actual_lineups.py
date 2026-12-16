"""backfill_actual_lineups: dump rows -> the NHL box score and shift chart
shapes actual_lineups.build_rows reads, so backfilled rows match the daily
step's."""

import gzip
import json
import sys
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "smartscore" / "scripts"))

import backfill_actual_lineups as bf  # noqa: E402

import actual_lineups as al  # noqa: E402

GAME = 2024020001
DAY = "2024-10-04"


def _record(pid, pos, home, toi="15:00", **stats):
    team = "BUF" if home else "NJD"
    return {
        "game_id": GAME,
        "game_date": DAY,
        "player_id": pid,
        "name": f"P{pid}",
        "team_abbrev": team,
        "position": pos,
        "home": home,
        "toi": toi,
        "pim": 0,
        "goals": stats.get("goals", 0),
        "assists": 0,
        "points": stats.get("goals", 0),
        "shots": stats.get("shots", 0),
        "power_play_goals": 0,
    }


RECORDS = [
    _record(1, "C", True, goals=1, shots=3),
    _record(2, "D", True),
    _record(30, "G", True, toi="60:00"),
    _record(31, "G", True, toi="00:00"),
    _record(5, "L", False, shots=2),
    _record(40, "G", False, toi="60:00"),
]


def _dump(tmp_path):
    payload = json.dumps(RECORDS).replace("'", "''")
    lines = [
        "BEGIN TRANSACTION;",
        f"INSERT INTO boxscores_raw (game_id, season, payload) VALUES ({GAME}, '20242025', '{payload}');",
        "INSERT INTO boxscores_raw (game_id, season, payload) VALUES (2024010001, '20242025', '[]');",
        "INSERT INTO shifts (game_id, season, player_id, team_id, period, shift_number, start_time, end_time) "
        f"VALUES ({GAME}, '20242025', 1, 7, 1, 1, '00:00', '01:00');",
        "INSERT INTO player_games (player_id, game_id, position, shots_against, saves, goals_against, decision, "
        f"games_started) VALUES (30, {GAME}, 'G', 22, 19, 3, 'L', 1);",
        "INSERT INTO player_games (player_id, game_id, position, shots_against, saves, goals_against, decision, "
        f"games_started) VALUES (40, {GAME}, 'G', 30, 29, 1, 'W', 1);",
        "INSERT INTO schedule_raw (season, payload) VALUES ('20242025', '[]');",
        "COMMIT;",
    ]
    path = tmp_path / "20242025.sql.gz"
    with gzip.open(path, "wt", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    return path


def test_dump_game_becomes_nhl_shapes(tmp_path):
    conn = bf.load_dump(_dump(tmp_path))
    games = list(bf.dump_games(conn))
    assert [(g[0], g[1]) for g in games] == [(DAY, GAME)]  # preseason id skipped
    _, _, box, shifts = games[0]
    assert box["homeTeam"]["abbrev"] == "BUF" and box["awayTeam"]["abbrev"] == "NJD"
    home = box["playerByGameStats"]["homeTeam"]
    assert [p["playerId"] for p in home["forwards"]] == [1]
    assert [p["playerId"] for p in home["defense"]] == [2]
    assert home["forwards"][0]["sog"] == 3
    assert shifts == [{"playerId": 1, "teamId": 7, "period": 1, "startTime": "00:00", "endTime": "01:00"}]


def test_goalies_take_the_game_log_and_backups_read_zero(tmp_path):
    conn = bf.load_dump(_dump(tmp_path))
    _, _, box, shifts = next(bf.dump_games(conn))
    rows = {r["player_id"]: r for r in al.build_rows(DAY, GAME, box, shifts)}
    assert rows[30]["started"] is True and rows[30]["shots_against"] == 22 and rows[30]["saves"] == 19
    assert rows[31]["started"] is False and rows[31]["shots_against"] == 0 and rows[31]["goals_against"] == 0
    assert rows[30]["decision"] == "L" and rows[31]["decision"] is None
    assert rows[30]["goals"] is None  # the live goalie line has no goals field
    assert rows[1]["goals"] == 1 and rows[1]["opponent_abbrev"] == "NJD"


def test_played_goalie_without_a_log_falls_back_to_most_toi():
    line = bf._goalie_line({"toi": "30:00"}, None)
    assert line == {"starter": None}


def test_dry_run_writes_nothing_and_skips_stored_games(tmp_path):
    path = _dump(tmp_path)
    with (
        patch.object(bf, "DUMP_DIR", tmp_path),
        patch.object(al, "stored_game_ids", return_value=set()),
        patch.object(al, "upsert_rows") as upsert,
    ):
        summary = bf.backfill_season(path.name.split(".")[0], bf.Throttled(0), dry=True)
    upsert.assert_not_called()
    assert summary["games"] == 1 and summary["rows"] == 6

    with (
        patch.object(bf, "DUMP_DIR", tmp_path),
        patch.object(al, "stored_game_ids", return_value={GAME}),
        patch.object(al, "upsert_rows") as upsert,
    ):
        summary = bf.backfill_season("20242025", bf.Throttled(0))
    upsert.assert_not_called()
    assert summary["skipped"] == 1
