"""Unit tests for the lineup watcher (smartscore/lineup_watch.py)."""

import datetime
import json
from unittest.mock import MagicMock, patch

import pytest

import event_handler
import lineup_watch
from lineup_watch import ACTION_LOCK, ACTION_NONE, ACTION_REFRESH, decide, is_final_kick, run_watch, slate_for

UTC = datetime.timezone.utc
DATE = "2026-12-17"
FIRST_PUCK = datetime.datetime(2026, 12, 18, 0, 0, tzinfo=UTC)  # 7 PM EST


def _schedule():
    games = [
        {"awayTeam": {"abbrev": "STL"}, "homeTeam": {"abbrev": "BOS"}, "startTimeUTC": "2026-12-18T00:00:00Z"},
        {"awayTeam": {"abbrev": "DAL"}, "homeTeam": {"abbrev": "EDM"}, "startTimeUTC": "2026-12-18T02:00:00Z"},
    ]
    return {"gameWeek": [{"date": DATE, "games": games}, {"date": "2026-12-18", "games": games[:1]}]}


SLATE = {frozenset(("STL", "BOS")), frozenset(("DAL", "EDM"))}


@pytest.fixture(autouse=True)
def status_writes():
    """Capture Lineup-Status writes instead of calling Supabase."""
    with patch.object(lineup_watch, "exponential_backoff_supabase_request") as request:
        yield request


def _status_row(request):
    table = request.call_args.args[0]
    assert table == lineup_watch.STATUS_TABLE
    assert request.call_args.kwargs["method"] == "post"
    (row,) = request.call_args.kwargs["json_data"]
    return row


class _Ssm:
    """In-memory SSM parameter store."""

    def __init__(self, value=None):
        self.values = {} if value is None else {lineup_watch.STATE_PARAMETER: json.dumps(value)}

    def get_parameter(self, Name):
        if Name not in self.values:
            if Name.startswith("/event_bridge_role/"):
                return {"Parameter": {"Value": "arn:aws:iam::0:role/eb"}}
            raise KeyError(Name)
        return {"Parameter": {"Value": self.values[Name]}}

    def put_parameter(self, Name, Value, Type, Overwrite):
        self.values[Name] = Value

    def state(self):
        return json.loads(self.values[lineup_watch.STATE_PARAMETER])


def test_slate_for_reads_only_the_target_date():
    pairs, first = slate_for(_schedule(), DATE)
    assert pairs == SLATE
    assert first == FIRST_PUCK


@pytest.mark.parametrize(
    ("state", "covered", "modified", "now", "expected"),
    [
        # nothing posted yet, hours before puck drop
        ({"covered": 0}, 0, None, FIRST_PUCK - datetime.timedelta(hours=6), ACTION_NONE),
        # one of two games posted: refresh, don't lock
        ({"covered": 0}, 1, "m1", FIRST_PUCK - datetime.timedelta(hours=4), ACTION_REFRESH),
        # same coverage, same article: nothing to do
        ({"covered": 1, "modified": "m1"}, 1, "m1", FIRST_PUCK - datetime.timedelta(hours=3), ACTION_NONE),
        # same coverage, republished article: refresh
        ({"covered": 1, "modified": "m1"}, 1, "m2", FIRST_PUCK - datetime.timedelta(hours=3), ACTION_REFRESH),
        # every game covered: lock
        ({"covered": 1}, 2, "m2", FIRST_PUCK - datetime.timedelta(hours=3), ACTION_LOCK),
        # deadline reached with partial coverage: lock anyway
        ({"covered": 1}, 1, "m1", FIRST_PUCK - datetime.timedelta(minutes=40), ACTION_LOCK),
        # deadline reached with nothing posted: lock on the fallback
        ({"covered": 0}, 0, None, FIRST_PUCK - datetime.timedelta(minutes=30), ACTION_LOCK),
        # already locked: never again
        ({"covered": 2, "locked_at": "2026-12-17T20:00:00+00:00"}, 2, "m3", FIRST_PUCK, ACTION_NONE),
    ],
)
def test_decide(state, covered, modified, now, expected):
    assert decide(state, len(SLATE), covered, modified, now, FIRST_PUCK) == expected


def test_decide_without_games_does_nothing():
    assert decide({}, 0, 0, None, FIRST_PUCK, None) == ACTION_NONE


def _run(ssm, covered, now):
    events = MagicMock()
    sfn = MagicMock()
    sfn.start_execution.return_value = {"executionArn": "arn:exec"}
    with (
        patch.object(lineup_watch, "get_ssm_client", return_value=ssm),
        patch.object(lineup_watch, "get_events_client", return_value=events),
        patch.object(
            lineup_watch, "get_sts_client", return_value=MagicMock(get_caller_identity=lambda: {"Account": "0"})
        ),
        patch.object(lineup_watch, "get_nhl_com_article", return_value=(covered, "m1")),
        patch("boto3.client", return_value=sfn),
    ):
        result = run_watch(DATE, _schedule(), now=now)
    return result, events, sfn


def test_partial_coverage_refreshes_and_remembers_it():
    ssm = _Ssm()
    result, events, sfn = _run(ssm, {frozenset(("STL", "BOS"))}, FIRST_PUCK - datetime.timedelta(hours=4))

    assert result["action"] == ACTION_REFRESH
    assert sfn.start_execution.call_count == 1
    events.put_rule.assert_not_called()
    assert ssm.state()["covered"] == 1 and ssm.state()["locked_at"] is None


def test_full_coverage_locks_runs_the_pipeline_and_schedules_the_email():
    ssm = _Ssm({"date": DATE, "covered": 1, "modified": "m0", "locked_at": None})
    now = datetime.datetime(2026, 12, 17, 19, 45, tzinfo=UTC)
    result, events, sfn = _run(ssm, SLATE | {frozenset(("CHI", "OTT"))}, now)

    assert result["action"] == ACTION_LOCK
    assert result["covered"] == 2  # an off-slate game in the article does not count
    assert ssm.state()["locked_at"] == now.isoformat()
    assert json.loads(sfn.start_execution.call_args.kwargs["input"])["source"] == "lineupWatch"
    rule = events.put_rule.call_args.kwargs
    assert rule["Name"].startswith("SendPicksEmailAt_202612172005-")
    assert rule["ScheduleExpression"] == "cron(5 20 17 12 ? 2026)"
    target = events.put_targets.call_args.kwargs["Targets"][0]
    assert ":stateMachine:NotifyUsers-" in target["Arn"]


def test_a_locked_day_is_left_alone():
    ssm = _Ssm({"date": DATE, "covered": 2, "modified": "m1", "locked_at": "2026-12-17T19:45:00+00:00"})
    result, events, sfn = _run(ssm, SLATE, FIRST_PUCK - datetime.timedelta(hours=1))

    assert result["action"] == ACTION_NONE
    sfn.start_execution.assert_not_called()
    events.put_rule.assert_not_called()


def test_yesterdays_state_is_reset():
    ssm = _Ssm({"date": "2026-12-16", "covered": 4, "locked_at": "2026-12-16T19:00:00+00:00"})
    result, _events, _sfn = _run(ssm, set(), FIRST_PUCK - datetime.timedelta(hours=8))

    assert result["action"] == ACTION_NONE
    assert ssm.state()["date"] == DATE and ssm.state()["locked_at"] is None


@pytest.mark.parametrize(
    ("locked_at", "started", "expected"),
    [
        (None, "2026-12-17T20:00:00Z", False),
        ("2026-12-17T19:45:00+00:00", "2026-12-17T19:30:00Z", False),  # in flight before the lock
        ("2026-12-17T19:45:00+00:00", "2026-12-17T19:45:01.123Z", True),
        ("2026-12-17T19:45:00+00:00", "2026-12-17T23:05:00Z", True),
    ],
)
def test_is_final_kick(locked_at, started, expected):
    ssm = _Ssm({"date": DATE, "covered": 2, "modified": "m", "locked_at": locked_at})
    with patch.object(lineup_watch, "get_ssm_client", return_value=ssm):
        assert is_final_kick(DATE, started) is expected


def test_is_final_kick_fails_closed():
    broken = MagicMock()
    broken.get_parameter.side_effect = RuntimeError("ssm down")
    with patch.object(lineup_watch, "get_ssm_client", return_value=broken):
        assert is_final_kick(DATE, "2026-12-17T23:05:00Z") is False


def test_kick_handler_marks_runs_after_the_lock_final():
    with (
        patch.object(event_handler, "is_final_kick", return_value=True) as final,
        patch.object(event_handler, "relay_game_kick", side_effect=lambda event: event) as relay,
    ):
        event_handler.handle_ml_picks_kick({"date": DATE, "started": "2026-12-17T20:00:00Z"}, None)

    final.assert_called_once_with(DATE, "2026-12-17T20:00:00Z")
    assert relay.call_args.args[0] == {"date": DATE, "final": True}


def test_a_lock_whose_run_cannot_start_is_undone():
    ssm = _Ssm({"date": DATE, "covered": 1, "modified": "m0", "locked_at": None})
    sfn = MagicMock()
    sfn.start_execution.side_effect = RuntimeError("throttled")
    with (
        patch.object(lineup_watch, "get_ssm_client", return_value=ssm),
        patch.object(lineup_watch, "get_events_client", return_value=MagicMock()),
        patch.object(
            lineup_watch, "get_sts_client", return_value=MagicMock(get_caller_identity=lambda: {"Account": "0"})
        ),
        patch.object(lineup_watch, "get_nhl_com_article", return_value=(SLATE, "m1")),
        patch("boto3.client", return_value=sfn),
        pytest.raises(RuntimeError),
    ):
        run_watch(DATE, _schedule(), now=FIRST_PUCK - datetime.timedelta(hours=3))

    assert ssm.state()["locked_at"] is None


def test_each_tick_publishes_coverage_for_the_site(status_writes):
    ssm = _Ssm()
    now = FIRST_PUCK - datetime.timedelta(hours=4)
    _run(ssm, {frozenset(("STL", "BOS")), frozenset(("CHI", "OTT"))}, now)

    row = _status_row(status_writes)
    assert row == {
        "date": DATE,
        "slate_games": 2,
        "covered_games": 1,  # the off-slate game does not count
        "covered_teams": ["BOS", "STL"],
        "locked_at": None,
        "updated_at": now.isoformat(),
    }


def test_the_lock_tick_publishes_locked_at(status_writes):
    ssm = _Ssm({"date": DATE, "covered": 1, "modified": "m0", "locked_at": None})
    now = FIRST_PUCK - datetime.timedelta(hours=3)
    _run(ssm, SLATE, now)

    row = _status_row(status_writes)
    assert row["covered_games"] == 2 and row["locked_at"] == now.isoformat()


def test_a_failed_status_write_does_not_stop_the_lock(status_writes):
    status_writes.side_effect = RuntimeError("supabase down")
    ssm = _Ssm({"date": DATE, "covered": 1, "modified": "m0", "locked_at": None})
    result, events, sfn = _run(ssm, SLATE, FIRST_PUCK - datetime.timedelta(hours=3))

    assert result["action"] == ACTION_LOCK
    assert sfn.start_execution.call_count == 1
    events.put_rule.assert_called_once()
