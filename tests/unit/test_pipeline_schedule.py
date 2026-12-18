"""Guards on the daily schedule and the pipeline's data ordering.

The deterministic 09:00 UTC execution does yesterday's work and builds the
day's list. From then on the lineup watcher (every 15 minutes, 15:00-03:45
UTC) refreshes the picks as the NHL.com article covers more games, and locks
them (final run + email) once it covers them all or the first puck drop is
near. These assertions fail if a rule drifts to the wrong hour, if a fixed
daytime refresh or email cron comes back, or if predictions/archiving move
back ahead of the lineup fetch.
"""

import json
from pathlib import Path
from unittest.mock import patch

import pytest
import yaml

from event_handler import (
    handle_backfill,
    handle_check_completed,
    handle_get_goalies,
    handle_get_injuries,
    handle_get_lineups,
    handle_get_tims,
    handle_load_working_set,
    handle_parse_teams,
    handle_save_players,
)
from service import denormalize_players_for_db

TEMPLATES = Path(__file__).resolve().parents[2] / "templates"


class CfnLoader(yaml.SafeLoader):
    """SafeLoader that keeps CloudFormation intrinsic tags inspectable (scalar or sequence values)."""


def _cfn_intrinsic(loader, suffix, node):
    if isinstance(node, yaml.SequenceNode):
        return {suffix: loader.construct_sequence(node)}
    if isinstance(node, yaml.MappingNode):
        return {suffix: loader.construct_mapping(node)}
    return {suffix: loader.construct_scalar(node)}


CfnLoader.add_multi_constructor("!", _cfn_intrinsic)

TEMPLATE = yaml.load((TEMPLATES / "template.yaml").read_text(encoding="utf-8"), Loader=CfnLoader)


def _asl(name: str) -> dict:
    # envsubst placeholders are not valid JSON, so neutralize them first.
    text = (TEMPLATES / name).read_text(encoding="utf-8")
    patched = text.replace("${AWS_REGION}", "us-east-1").replace("${AWS_ACCOUNT_ID}", "0" * 12)
    return json.loads(patched.replace("${ENV}", "prod"))


def _rule(logical_id: str) -> dict:
    return TEMPLATE["Resources"][logical_id]["Properties"]


def _target_state_machines(logical_id: str) -> list[str]:
    """The state machine name each target ARN !Sub resolves to, e.g. 'PlayerProcessingPipeline'."""
    arns = json.dumps(_rule(logical_id)["Targets"])
    return [name for name in ("PlayerProcessingPipeline", "NotifyUsers") if f"stateMachine:{name}-" in arns]


def test_deterministic_phase_stays_at_0900_utc():
    rule = _rule("DailyStepFunctionTrigger")

    assert rule["ScheduleExpression"] == "cron(0 9 * * ? *)"
    assert _target_state_machines("DailyStepFunctionTrigger") == ["PlayerProcessingPipeline"]


def test_lineup_watcher_ticks_every_15_minutes_from_10am_et():
    rule = _rule("LineupWatchTrigger")

    assert rule["ScheduleExpression"] == "cron(0/15 0-3,15-23 * * ? *)"
    assert rule["State"] == "ENABLED"
    assert json.dumps(rule["Targets"]).count("LineupWatchFunction") == 1
    permission = TEMPLATE["Resources"]["LineupWatchInvokePermission"]["Properties"]
    assert permission["Principal"] == "events.amazonaws.com"


def test_live_games_ticks_every_10_minutes_through_game_hours():
    rule = _rule("LiveGamesTrigger")

    assert rule["ScheduleExpression"] == "cron(0/10 0-7,17-23 * * ? *)"
    assert rule["State"] == "ENABLED"
    assert json.dumps(rule["Targets"]).count("LiveGamesFunction") == 1
    permission = TEMPLATE["Resources"]["LiveGamesInvokePermission"]["Properties"]
    assert permission["Principal"] == "events.amazonaws.com"


@pytest.mark.parametrize(
    "logical_id",
    [
        "ProjectionsStepFunctionTrigger",
        "LineupRefreshStepFunctionTrigger",
        "EveningRefreshStepFunctionTrigger",
        "ConfirmationStepFunctionTrigger",
        "DailySendEmailTrigger",
    ],
)
def test_retired_fixed_refreshes_and_email_stay_gone(logical_id):
    """The fixed daytime refreshes and the 10:45 AM email were replaced by the lineup watcher."""
    assert logical_id not in TEMPLATE["Resources"]


def test_only_the_morning_run_is_a_fixed_pipeline_schedule():
    """Per-game restarts come from schedule_run and daytime runs from the watcher."""
    pipeline_rules = sorted(
        logical_id
        for logical_id, resource in TEMPLATE["Resources"].items()
        if resource["Type"] == "AWS::Events::Rule"
        and _target_state_machines(logical_id) == ["PlayerProcessingPipeline"]
    )
    assert pipeline_rules == ["DailyStepFunctionTrigger"]


def test_no_fixed_email_schedule():
    """The watcher schedules the email when the picks lock."""
    email_rules = [
        logical_id
        for logical_id, resource in TEMPLATE["Resources"].items()
        if resource["Type"] == "AWS::Events::Rule" and _target_state_machines(logical_id) == ["NotifyUsers"]
    ]
    assert email_rules == []


def test_first_run_fetches_lineups_before_tims():
    pipeline = _asl("player_processing_pipeline.asl.json")["States"]

    assert pipeline["CheckIfPlayersOutputIsEmpty"]["Default"] == "GetInjuries"
    assert pipeline["GetInjuries"]["Next"] == "GetGoalies"
    assert pipeline["GetGoalies"]["Next"] == "GetLineups"
    assert pipeline["GetLineups"]["Next"] == "GetTims"
    assert "MakePredictions" not in pipeline


def test_normal_run_archives_before_publishing():
    pipeline = _asl("player_processing_pipeline.asl.json")["States"]

    # The former CheckInitialRun Choice state was a no-op once PR #134 made
    # normal_run archive too (all three branches went to the same SaveToDb);
    # GetTims now routes straight to SaveToDb.
    assert pipeline["GetTims"]["Next"] == "SaveToDb"
    assert "CheckInitialRun" not in pipeline

    assert pipeline["SaveToDb"]["Next"] == "CheckSaveHistory"
    history = {choice["StringEquals"]: choice["Next"] for choice in pipeline["CheckSaveHistory"]["Choices"]}
    assert history["first_run"] == "UpdateHistory"
    assert pipeline["CheckSaveHistory"]["Default"] == "PublishToDb"

    # The ML kick is no longer a parallel EventBridge target: it fires after
    # the write path completes (PublishToDb -> KickMLPicks -> End).
    assert pipeline["PublishToDb"]["Next"] == "KickMLPicks"


def test_kick_ml_picks_is_the_terminal_write_path_consumer():
    """Race fix (PR #146 follow-up): KickMLPicks runs at the END of the run.

    The kick must be the terminal Task of BOTH first_run and
    normal_run/last_run rounds, pass ONLY the pipeline's own pick date
    ($.date), and keep the state lean via ResultPath NONE. No Retry: a
    failed dispatch fails the run loudly, and re-triggering is an idempotent
    re-kick.
    """
    pipeline = _asl("player_processing_pipeline.asl.json")

    kick = pipeline["States"]["KickMLPicks"]
    assert kick["Type"] == "Task"
    assert kick["Resource"].endswith(":function:MLPicksKick-prod")
    # started: the execution start time, so a run that began after the
    # day's lock is final (lineup_watch.is_final_kick).
    assert kick["Parameters"] == {"date.$": "$.date", "started.$": "$$.Execution.StartTime"}
    assert kick["ResultPath"] is None
    assert kick["End"] is True
    assert "Retry" not in kick


def test_publish_to_db_is_no_longer_the_terminal_state():
    pipeline = _asl("player_processing_pipeline.asl.json")["States"]

    # Serialization point: PublishToDb hands off to KickMLPicks instead of
    # ending the run, so the Actions pass starts only after the LIVE
    # snapshot rows (incl. fresh tims) are published.
    assert pipeline["PublishToDb"]["Next"] == "KickMLPicks"
    assert "End" not in pipeline["PublishToDb"]


_PLAYERS = [
    {
        "id": 1,
        "name": "Player 1",
        "team_id": 10,
        "gpg": 0.5,
        "hgpg": 0.5,
        "five_gpg": 0.5,
        "hppg": 0.1,
        "lineup_unit": "F1",
        "lineup_position_group": "F",
        "pp_unit": "POWER PLAY #1",
        "lineup_status": "PROJECTED",
        "injury_status": "HEALTHY",
        "injury_desc": "",
    }
]
_TEAMS = [
    {"team_id": 10, "opponent_id": 11, "team_name": "Team A", "home": True, "tgpg": 3.0, "otga": 2.5, "otshga": 0.5}
]


def _run_chain(status):
    """Drive the real handlers in ASL order with mocked external sources."""
    players = [dict(player) for player in _PLAYERS]
    with (
        patch("event_handler.load_working_set", return_value=(players, _TEAMS, [])),
        patch("event_handler.save_player_snapshots") as save_snapshot,
        patch("event_handler.save_working_set"),
        patch("event_handler.get_date", return_value="2026-04-15"),
        patch("event_handler.get_injury_data", return_value=[]),
        patch("event_handler.enrich_starting_goalies", return_value=[]),
        patch("event_handler.get_nhl_com_lineups", return_value=[]),
        patch("event_handler.get_rotowire_lineups", return_value=[]),
        patch("event_handler.get_tims", side_effect=lambda p, allow_empty=False: p),
    ):
        state = {"status": status, "players": players, "teams": _TEAMS}
        if status != "first_run":
            state = handle_load_working_set({"status": status}, {})
        state = handle_get_injuries(state, {})
        state = handle_get_goalies(state, {})
        state = handle_get_lineups(state, {})
        state = handle_get_tims(state, {})
        if status != "last_run":
            # ASL: last_run goes straight to PublishToDb and never archives.
            state = handle_save_players(state, {})

    return state, save_snapshot


@pytest.mark.parametrize("status", ["first_run", "normal_run", "last_run"])
def test_status_survives_the_whole_handler_chain(status):
    """B1: every handler must carry the status into CheckSaveHistory."""
    state, save_snapshot = _run_chain(status)

    assert state["status"] == status
    if status == "last_run":
        save_snapshot.assert_not_called()
    else:
        save_snapshot.assert_called_once()


@pytest.mark.parametrize("status", ["first_run", "normal_run", "last_run"])
def test_status_routes_to_the_expected_archive_branch(status):
    pipeline = _asl("player_processing_pipeline.asl.json")["States"]

    if status == "last_run":
        # last_run is routed at CheckLastRun, before the enrichment chain;
        # the enrichment branches (GetTims -> SaveToDb) must be unreachable for it.
        last_run_routing = {choice["StringEquals"]: choice["Next"] for choice in pipeline["CheckLastRun"]["Choices"]}
        assert last_run_routing["last_run"] == "PublishToDb"
        return

    assert pipeline["GetTims"]["Next"] == "SaveToDb"

    history = {choice["StringEquals"]: choice["Next"] for choice in pipeline["CheckSaveHistory"]["Choices"]}
    assert history["first_run"] == "UpdateHistory"
    assert pipeline["CheckSaveHistory"]["Default"] == "PublishToDb"


@pytest.mark.parametrize(
    "handler,event",
    [
        (handle_load_working_set, {}),
        (handle_get_tims, {"players": []}),
        (handle_save_players, {"players": []}),
    ],
)
def test_missing_status_is_an_explicit_error(handler, event):
    """A missing status must fail loudly, not silently become first_run."""
    with pytest.raises(ValueError, match="requires status"):
        handler(event, {})


@patch("event_handler.save_working_set")
@patch("event_handler.get_rotowire_lineups", return_value=[])
@patch("event_handler.get_nhl_com_lineups", return_value=[])
def test_empty_lineup_fetch_preserves_existing_projection(mock_nhl, mock_rotowire, mock_save):
    """S1: a transient empty fetch must not overwrite good lineup data."""
    players = [dict(_PLAYERS[0])]

    result = handle_get_lineups({"players": players, "status": "normal_run"}, {})

    staged = mock_save.call_args[0][0]
    assert staged[0]["lineup_unit"] == "F1"
    assert staged[0]["pp_unit"] == "POWER PLAY #1"
    assert staged[0]["lineup_status"] == "PROJECTED"
    assert result == {"statusCode": 200, "status": "normal_run"}


@patch("event_handler.save_working_set")
@patch("event_handler.merge_injury_data")
@patch("event_handler.get_injury_data", return_value=None)
def test_injury_fetch_failure_preserves_existing_fields(mock_get, mock_merge, mock_save):
    """S2: a failed injury fetch is not the same as "everyone healthy"."""
    players = [{"name": "Player 1", "injury_status": "INJURED", "injury_desc": "Upper body"}]

    result = handle_get_injuries({"players": players, "status": "normal_run"}, {})

    assert mock_save.call_args[0][0] == [{"name": "Player 1", "injury_status": "INJURED", "injury_desc": "Upper body"}]
    assert result == {"statusCode": 200, "status": "normal_run"}
    mock_merge.assert_not_called()


@patch("event_handler.save_working_set")
@patch("event_handler.enrich_starting_goalies", return_value=None)
def test_goalie_fetch_failure_preserves_existing_goalies(mock_enrich, mock_save):
    """S2: a failed goalie fetch must not erase the staged goalie slice.

    An empty roster stages nothing at all, so the Working-Goalies wipe never
    runs and the morning slice survives for the publish.
    """
    goalies = [{"team_id": 10, "goalie_name": "Starter", "status": "Confirmed"}]

    result = handle_get_goalies(
        {"players": [], "teams": [], "goalies": goalies, "status": "normal_run"},
        {},
    )

    mock_save.assert_not_called()
    assert result == {"statusCode": 200, "status": "normal_run"}


def test_failed_goalie_fetch_leaves_opp_columns_absent():
    """S2: goalies=None tells the denormalizer to leave opp_goalie_* untouched."""
    rows = denormalize_players_for_db(
        [{"name": "Player 1", "team_id": 10}],
        teams=[{"team_id": 10, "opponent_id": 11, "team_name": "Team A"}],
        goalies=None,
    )

    assert not any(key.startswith("opp_goalie_") for key in rows[0])


def test_empty_goalie_payload_still_marks_unknown():
    """A valid empty payload is different from a failure and keeps the columns."""
    rows = denormalize_players_for_db(
        [{"name": "Player 1", "team_id": 10}],
        teams=[{"team_id": 10, "opponent_id": 11, "team_name": "Team A"}],
        goalies=[],
    )

    assert rows[0]["opp_goalie_status"] == "UNKNOWN"
    assert rows[0]["opp_goalie_confirmed"] is False


def _trace_asl(pipeline, status):
    """Walk the pipeline graph for a status, returning the visited Task states."""
    states = pipeline["States"]
    name = "CheckCompletion"
    tasks = []
    for _ in range(50):
        state = states[name]
        if state["Type"] == "Choice":
            nxt = next(
                (choice["Next"] for choice in state["Choices"] if choice.get("StringEquals") == status),
                state.get("Default"),
            )
        else:
            tasks.append(name)
            if state.get("End"):
                return tasks
            nxt = state.get("Next")
        assert nxt, f"{name} has no next state for {status!r}"
        name = nxt
    raise AssertionError("pipeline graph did not terminate")


def test_asl_routing_per_run_status():
    """S4: the graph itself decides archiving, not the handler chain."""
    pipeline = _asl("player_processing_pipeline.asl.json")

    first = _trace_asl(pipeline, "first_run")
    assert first[:3] == ["Backfill", "GetPlayersStateMachine", "EnsureFirstRunStatus"]
    assert first.index("SaveToDb") < first.index("UpdateHistory") < first.index("PublishToDb")

    normal = _trace_asl(pipeline, "normal_run")
    assert normal[0] == "LoadWorkingSet"
    assert "SaveToDb" in normal
    assert "UpdateHistory" not in normal
    assert normal[-1] == "KickMLPicks"

    last = _trace_asl(pipeline, "last_run")
    assert last[0] == "LoadWorkingSet"
    assert "SaveToDb" not in last
    assert "UpdateHistory" not in last
    assert last[-1] == "KickMLPicks"

    # Every exec-round kicks AFTER the publish writes complete.
    for trace in (first, normal, last):
        assert "KickMLPicks" in trace
        assert trace.index("PublishToDb") < trace.index("KickMLPicks")


@patch("event_handler.record_actual_lineups_for_yesterday")
@patch("event_handler.backfill_dates")
@patch("event_handler.check_db_for_date", return_value=False)
def test_first_run_status_survives_check_completed_backfill_and_parse(mock_check_db, mock_backfill, mock_lineups):
    """B1: the real first-run entry must still have first_run at GetInjuries."""
    state = handle_check_completed({}, {})
    state = handle_backfill(state, {})
    assert state["status"] == "first_run"

    parsed = handle_parse_teams({"status": state["status"], "teams": []}, {})
    assert parsed["status"] == "first_run"

    pipeline = _asl("player_processing_pipeline.asl.json")["States"]
    assert pipeline["GetPlayersStateMachine"]["Next"] == "EnsureFirstRunStatus"
    restore = pipeline["EnsureFirstRunStatus"]
    assert restore["Type"] == "Pass"
    assert restore["Parameters"]["status"] == "first_run"
    assert restore["Next"] == "CheckIfPlayersOutputIsEmpty"


def test_get_players_map_retries_a_failed_team():
    """One team's exhausted NHL-API retries must not fail the whole slate.

    The 2026-12-05 outage: a 12-game slate tripped api-web.nhle.com's new
    Cloudflare rate limiter (429, Retry-After: 60), the GetPlayersFromTeam
    Lambda raised, and the Map failed the entire sub-machine - every
    scheduled run that day died and nothing was published. The iterator
    retry waits the limiter's penalty out per team; the parent's
    GetPlayersStateMachine retry (60s/5x, 3 attempts) stays the backstop.
    """
    team_task = _asl("get_players.asl.json")["States"]["MapToAddPlayersToTeams"]["Iterator"]["States"][
        "GetPlayersForThisTeam"
    ]

    retry = team_task["Retry"][0]
    assert retry["ErrorEquals"] == ["States.TaskFailed", "Lambda.Timeout"]
    assert retry["IntervalSeconds"] == 60  # the limiter's Retry-After is 60s
    assert retry["MaxAttempts"] == 2
    assert retry["BackoffRate"] == 2.0
