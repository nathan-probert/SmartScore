"""Unit tests for the Live-Games publisher (smartscore/live_games.py)."""

import datetime
from unittest.mock import MagicMock, patch

import live_games
from live_games import build_live_rows, needs_refresh, refresh_live_games

UTC = datetime.timezone.utc
DATE = "2026-12-17"
NOW = datetime.datetime(2026, 12, 18, 1, 0, tzinfo=UTC)  # 8 PM EST

SCHEDULE = [
    {"date": DATE, "game_id": 1, "start_time_utc": "2026-12-18T00:00:00Z", "home_abbr": "TOR", "away_abbr": "MTL"},
    {"date": DATE, "game_id": 2, "start_time_utc": "2026-12-18T03:00:00Z", "home_abbr": "EDM", "away_abbr": "CGY"},
]


def _score():
    return {
        "games": [
            {
                "id": 1,
                "gameState": "LIVE",
                "periodDescriptor": {"number": 2, "periodType": "REG"},
                "clock": {"timeRemaining": "08:41", "inIntermission": False},
                "homeTeam": {"abbrev": "TOR", "score": 2},
                "awayTeam": {"abbrev": "MTL", "score": 1},
                "goals": [
                    {"playerId": 8479318, "periodDescriptor": {"number": 1, "periodType": "REG"}},
                    {"playerId": 8480018, "periodDescriptor": {"number": 1, "periodType": "REG"}},
                    {"playerId": 8479318, "periodDescriptor": {"number": 2, "periodType": "REG"}},
                    {"playerId": 9999999, "periodDescriptor": {"number": 5, "periodType": "SO"}},
                ],
            },
            {"id": 2, "gameState": "FUT", "homeTeam": {"abbrev": "EDM"}, "awayTeam": {"abbrev": "CGY"}},
            {"id": 77, "gameState": "LIVE", "homeTeam": {"abbrev": "SEA"}, "awayTeam": {"abbrev": "VAN"}},
        ]
    }


def test_build_live_rows_lists_each_goal_and_skips_shootout_and_other_slates():
    rows = build_live_rows(_score(), DATE, {1, 2}, NOW.isoformat())
    assert [row["game_id"] for row in rows] == [1, 2]
    live = rows[0]
    assert live["scorer_ids"] == [8479318, 8480018, 8479318]
    assert (live["period"], live["clock"], live["in_intermission"]) == (2, "08:41", False)
    assert (live["home_score"], live["away_score"]) == (2, 1)
    assert rows[1]["scorer_ids"] == []
    assert rows[1]["game_state"] == "FUT"


def test_needs_refresh_waits_for_first_puck_drop():
    before = datetime.datetime(2026, 12, 17, 23, 0, tzinfo=UTC)
    assert not needs_refresh(SCHEDULE, [], before)
    assert needs_refresh(SCHEDULE, [], NOW)


def test_needs_refresh_stops_once_every_game_is_final():
    one_final = [{"game_id": 1, "game_state": "OFF"}]
    assert needs_refresh(SCHEDULE, one_final, NOW)
    all_final = [{"game_id": 1, "game_state": "OFF"}, {"game_id": 2, "game_state": "FINAL"}]
    assert not needs_refresh(SCHEDULE, all_final, NOW)


def _supabase(schedule, live_rows):
    writes = []

    def request(table, method="get", json_data=None, eq=None, **_):
        if method == "post":
            writes.append((table, json_data))
            return None
        return schedule if table.startswith("Schedule-") else live_rows

    return request, writes


def test_refresh_skips_nhl_call_when_nothing_is_live():
    request, writes = _supabase(SCHEDULE, [])
    client = MagicMock()
    with patch.object(live_games, "exponential_backoff_supabase_request", side_effect=request):
        result = refresh_live_games(client, now=datetime.datetime(2026, 12, 17, 20, 0, tzinfo=UTC))
    assert result["action"] == "skip"
    client.get_score.assert_not_called()
    assert writes == []


def test_refresh_writes_slate_rows_under_the_schedule_date():
    request, writes = _supabase(SCHEDULE, [])
    client = MagicMock()
    client.get_score.return_value = _score()
    # 1 AM Eastern the next calendar day: the slate date still comes from Schedule.
    late = datetime.datetime(2026, 12, 18, 6, 0, tzinfo=UTC)
    with patch.object(live_games, "exponential_backoff_supabase_request", side_effect=request):
        result = refresh_live_games(client, now=late)
    client.get_score.assert_called_once_with(DATE)
    assert result == {"action": "write", "date": DATE, "games": 2, "states": ["FUT", "LIVE"]}
    ((table, rows),) = writes
    assert table.startswith("Live-Games-")
    assert {row["date"] for row in rows} == {DATE}


def test_refresh_skips_empty_slate():
    request, _ = _supabase([], [])
    with patch.object(live_games, "exponential_backoff_supabase_request", side_effect=request):
        assert refresh_live_games(MagicMock(), now=NOW)["reason"] == "no slate"
