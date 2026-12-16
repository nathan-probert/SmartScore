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
                    {**player(31, "G", "48:00", goalie_flags[1]), "decision": "W"},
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
    # only the goalie of record carries a decision; skaters never do
    assert rows[31]["decision"] == "W" and rows[30]["decision"] is None and rows[1]["decision"] is None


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


def _html_report(*players):
    """A trimmed TOI shift report: a heading row per player, then shift rows."""
    rows = []
    for heading, shifts in players:
        rows.append(f'<tr><td class="playerHeading + border" colspan="8">{heading}</td></tr>')
        rows.append("<tr><td>Shift #</td><td>Per</td><td>Start</td><td>End</td><td>Duration</td><td>Event</td></tr>")
        for number, period, start, end in shifts:
            rows.append(
                f"<tr><td>{number}</td><td>{period}</td><td>{start} / 20:00</td>"
                f"<td>{end} / 19:00</td><td>00:40</td><td>&nbsp;</td></tr>"
            )
        rows.append("<tr><td>Per</td><td>SHF</td><td>AVG</td><td>TOI</td><td>EV TOT</td><td>PP TOT</td></tr>")
    return "<html><body><table>" + "".join(rows) + "</table></body></html>"


def test_parse_html_shifts_maps_sweaters_and_periods():
    html = _html_report(
        ("19 MACEWEN, ZACK", [(1, "1", "2:17", "2:57"), (2, "OT", "0:00", "0:45"), (3, "SO", "0:00", "0:00")]),
        ("99 UNKNOWN, PLAYER", [(1, "1", "0:00", "0:30")]),
    )
    shifts = al.parse_html_shifts(html, 10, {19: 8481111})
    assert shifts == [
        {"playerId": 8481111, "teamId": 10, "period": 1, "startTime": "2:17", "endTime": "2:57"},
        {"playerId": 8481111, "teamId": 10, "period": 4, "startTime": "0:00", "endTime": "0:45"},
    ]


def _box_with_sweaters():
    box = _boxscore()
    box["homeTeam"]["id"], box["awayTeam"]["id"] = 10, 8
    for side in ("homeTeam", "awayTeam"):
        for group in box["playerByGameStats"][side].values():
            for player in group:
                player["sweaterNumber"] = player["playerId"]
    return box


@patch("actual_lineups.fetch_shiftcharts", return_value=[])
@patch("actual_lineups.requests.get")
def test_fetch_shifts_falls_back_to_html_reports(mock_get, _json):
    mock_get.return_value = MagicMock(text=_html_report(("1 P, ONE", [(1, "1", "0:00", "0:40")])))
    shifts = al.fetch_shifts(2026020300, _box_with_sweaters())
    urls = [c.args[0] for c in mock_get.call_args_list]
    assert urls == [
        "https://www.nhl.com/scores/htmlreports/20262027/TH020300.HTM",
        "https://www.nhl.com/scores/htmlreports/20262027/TV020300.HTM",
    ]
    # sweater 1 dresses for the home team only; the away report has no match
    assert shifts == [{"playerId": 1, "teamId": 10, "period": 1, "startTime": "0:00", "endTime": "0:40"}]


@patch("actual_lineups.fetch_shiftcharts", return_value=[{"playerId": 1}])
@patch("actual_lineups.requests.get")
def test_fetch_shifts_prefers_the_json_feed(mock_get, _json):
    assert al.fetch_shifts(GAME, _boxscore()) == [{"playerId": 1}]
    mock_get.assert_not_called()


@patch("actual_lineups.fetch_shiftcharts", return_value=[])
@patch("actual_lineups.requests.get", side_effect=al.requests.ConnectionError("down"))
def test_fetch_shifts_empty_when_both_sources_fail(_get, _json):
    assert al.fetch_shifts(GAME, _boxscore()) == []


@patch("actual_lineups.SUPABASE_ADMIN_CLIENT")
def test_stored_game_ids_pages_past_the_row_cap(mock_client):
    eq = mock_client.table.return_value.select.return_value.in_.return_value.eq
    skaters = eq.return_value.not_.is_.return_value.order.return_value.order.return_value
    full = [{"game_id": GAME + i % 7} for i in range(al.PAGE_SIZE)]
    skaters.range.return_value.execute.side_effect = [
        MagicMock(data=full),
        MagicMock(data=[{"game_id": GAME + 50}]),
        # goalie decisions: every game but GAME + 3 has one
        MagicMock(data=[{"game_id": GAME + i} for i in (0, 1, 2, 4, 5, 6, 50)]),
    ]
    assert al.stored_game_ids([DAY]) == {GAME + i for i in (0, 1, 2, 4, 5, 6)} | {GAME + 50}
    assert skaters.range.call_args_list[1].args == (al.PAGE_SIZE, 2 * al.PAGE_SIZE - 1)
    assert [c.args for c in eq.call_args_list] == [("lineup_unit", "F1")] * 2 + [("position", "G")]


@patch(
    "actual_lineups.fetch_shiftcharts",
    return_value=[{"playerId": 1, "teamId": 10}, {"playerId": 5, "teamId": 54}, {"playerId": 2, "teamId": 8}],
)
@patch("actual_lineups.requests.get")
def test_fetch_shifts_drops_other_games_shifts(mock_get, _json):
    shifts = al.fetch_shifts(GAME, _box_with_sweaters())
    assert [s["playerId"] for s in shifts] == [1, 2]
    mock_get.assert_not_called()


@patch("actual_lineups.fetch_shiftcharts", return_value=[{"playerId": 1, "teamId": 10}, {"playerId": 5, "teamId": 54}])
@patch("actual_lineups.requests.get")
def test_fetch_shifts_uses_html_when_a_club_has_no_shifts(mock_get, _json):
    mock_get.return_value = MagicMock(text=_html_report(("1 P, ONE", [(1, "1", "0:00", "0:40")])))
    al.fetch_shifts(2026020300, _box_with_sweaters())
    assert mock_get.call_count == 2
