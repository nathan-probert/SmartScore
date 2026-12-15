"""Actual lineups recorder (actual_lineups.py): box score + shift chart ->
Lineups-Actual rows, goalie starters, the lookback/skip logic, and the
never-raise contract that keeps the scored backfill safe."""

from unittest.mock import MagicMock, patch

import actual_lineups as al
import service

DAY = "2026-12-14"
GAME = 2026020500


def _boxscore(goalie_flags=(True, False, None, None)):
    def player(pid, pos, toi, starter=None):
        return {"playerId": pid, "name": {"default": f"P{pid}"}, "position": pos, "toi": toi, "starter": starter}

    return {
        "homeTeam": {"abbrev": "TOR"},
        "awayTeam": {"abbrev": "MTL"},
        "playerByGameStats": {
            "homeTeam": {
                "forwards": [
                    {
                        **player(1, "C", "18:00"),
                        "goals": 1,
                        "assists": 1,
                        "points": 2,
                        "sog": 4,
                        "powerPlayGoals": 1,
                        "pim": 2,
                    }
                ],
                "defense": [player(2, "D", "22:30")],
                "goalies": [
                    {**player(30, "G", "12:00", goalie_flags[0]), "shotsAgainst": 9, "saves": 6, "goalsAgainst": 3},
                    player(31, "G", "48:00", goalie_flags[1]),
                ],
            },
            "awayTeam": {
                "forwards": [player(3, "L", "15:00")],
                "defense": [],
                "goalies": [player(40, "G", "60:00", goalie_flags[2]), player(41, "G", "00:00", goalie_flags[3])],
            },
        },
    }


def _fake_reconstruct(shifts, positions):
    assert "G" not in {positions[p] for p in (1, 2, 3)}
    return {
        1: {"lineup_unit": "F1", "lineup_position_group": "F", "pp_unit": "PP1", "lineup_status": "ACTUAL"},
        2: {"lineup_unit": "D1", "lineup_position_group": "D", "pp_unit": None, "lineup_status": "ACTUAL"},
        3: {"lineup_unit": "F2", "lineup_position_group": "F", "pp_unit": None, "lineup_status": "ACTUAL"},
    }


@patch("actual_lineups.reconstruct_game", side_effect=_fake_reconstruct)
def test_build_rows_skaters_and_goalies(_mock):
    rows = {r["player_id"]: r for r in al.build_rows(DAY, GAME, _boxscore(), [{"playerId": 1}])}
    assert set(rows) == {1, 2, 3, 30, 31, 40, 41}
    assert rows[2]["lineup_unit"] == "D1" and rows[2]["lineup_status"] == "ACTUAL"
    assert rows[1]["pp_unit"] == "PP1" and rows[1]["started"] is None
    assert rows[3]["team_abbrev"] == "MTL" and rows[3]["opponent_abbrev"] == "TOR"
    # flag wins over ice time (the early hook); no flag -> most ice time
    assert rows[30]["started"] is True and rows[31]["started"] is False
    assert rows[40]["started"] is True and rows[41]["started"] is False
    assert rows[30]["lineup_position_group"] == "G" and rows[30]["lineup_unit"] is None
    assert rows[31]["toi_min"] == 48.0


@patch("actual_lineups.reconstruct_game", side_effect=_fake_reconstruct)
def test_build_rows_carry_the_box_score_line(_mock):
    rows = {r["player_id"]: r for r in al.build_rows(DAY, GAME, _boxscore(), [{"playerId": 1}])}
    assert {k: rows[1][k] for k in ("goals", "assists", "points", "shots", "power_play_goals", "pim")} == {
        "goals": 1,
        "assists": 1,
        "points": 2,
        "shots": 4,
        "power_play_goals": 1,
        "pim": 2,
    }
    assert rows[1]["saves"] is None and rows[1]["shots_against"] is None
    # a skater with no counts in the feed scored 0, not NULL
    assert rows[2]["goals"] == 0 and rows[2]["shots"] == 0
    # goalies carry their own line; skater-only columns stay NULL
    assert (rows[30]["shots_against"], rows[30]["saves"], rows[30]["goals_against"]) == (9, 6, 3)
    assert rows[30]["shots"] is None and rows[30]["points"] is None
    assert rows[31]["saves"] is None


def test_build_rows_without_shift_chart_keeps_goalies():
    rows = {r["player_id"]: r for r in al.build_rows(DAY, GAME, _boxscore(), [])}
    assert rows[1]["lineup_unit"] is None and rows[1]["lineup_status"] is None
    assert rows[30]["started"] is True


def _score(states=("FINAL", "LIVE")):
    return {"games": [{"id": GAME + i, "gameType": 2, "gameState": s} for i, s in enumerate(states)]}


@patch("actual_lineups.upsert_rows", side_effect=len)
@patch("actual_lineups.fetch_shiftcharts", return_value=[{"playerId": 1}])
@patch("actual_lineups.fetch_boxscore", return_value=_boxscore())
@patch("actual_lineups.reconstruct_game", side_effect=_fake_reconstruct)
@patch("actual_lineups.stored_game_ids")
def test_record_skips_stored_and_unfinished_games(mock_stored, _rec, mock_box, _shifts, mock_upsert):
    client = MagicMock()
    client.get_score.return_value = _score(("FINAL", "FINAL", "LIVE"))
    mock_stored.return_value = {GAME}  # first FINAL game already stored
    summary = al.record_actual_lineups(client, DAY, lookback_days=1)
    assert [c.args[0] for c in mock_box.call_args_list] == [GAME + 1]
    assert summary["games"] == 1 and summary["rows"] == 7 and summary["failed"] == 0
    client.get_score.assert_called_once_with(DAY)


@patch("actual_lineups.upsert_rows", side_effect=len)
@patch("actual_lineups.fetch_shiftcharts", side_effect=RuntimeError("feed down"))
@patch("actual_lineups.fetch_boxscore", return_value=_boxscore())
@patch("actual_lineups.stored_game_ids", return_value=set())
def test_record_never_raises(_stored, _box, _shifts, mock_upsert):
    client = MagicMock()
    client.get_score.side_effect = [_score(("FINAL",)), RuntimeError("score down")]
    summary = al.record_actual_lineups(client, DAY, lookback_days=2)
    assert summary["failed"] == 2
    mock_upsert.assert_not_called()


@patch("actual_lineups.stored_game_ids", side_effect=RuntimeError("table missing"))
def test_record_without_table_is_a_no_op(_stored):
    client = MagicMock()
    assert al.record_actual_lineups(client, DAY)["games"] == 0
    client.get_score.assert_not_called()


def test_service_skips_on_mock_client():
    with (
        patch("service.is_feature_enabled", return_value=True),
        patch("service.record_actual_lineups") as mock_rec,
    ):
        assert service.record_actual_lineups_for_yesterday() is None
        mock_rec.assert_not_called()
