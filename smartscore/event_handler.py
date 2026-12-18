from aws_lambda_powertools import Logger
from smartscore_info_client.models.team import GameTeam
from smartscore_info_client.schemas.player import PLAYER_INFO_SCHEMA
from smartscore_info_client.schemas.team import TEAM_INFO_SCHEMA

from decorators import lambda_handler_error_responder
from lineup_watch import is_final_kick, run_watch
from live_games import refresh_live_games
from ml_picks_kick import relay_game_kick
from nhl_lineups import get_nhl_com_lineups, get_rotowire_lineups
from player_archive import save_player_snapshots
from service import (
    backfill_dates,
    build_goalies_with_team_id,
    build_slate_pairs,
    calculate_metrics,
    calculate_season_metrics,
    check_db_for_date,
    choose_picks,
    denormalize_players_for_db,
    enrich_starting_goalies,
    enrich_teams,
    get_all_emails,
    get_date,
    get_injury_data,
    get_nhl_client,
    get_players_from_team,
    get_published_picks,
    get_schedule_slate_pairs,
    get_teams,
    get_tims,
    get_todays_schedule,
    load_working_set,
    merge_injury_data,
    merge_lineup_data,
    merge_players_and_teams,
    publish_public_db,
    record_actual_lineups_for_yesterday,
    resolve_season_id,
    save_working_set,
    send_emails,
    update_metrics,
    update_season_metrics,
    write_historic_db,
)

logger = Logger()

_RUN_STATUSES = ("first_run", "normal_run", "last_run")


def _require_status(event, caller):
    """Return the run status, refusing to guess.

    Every branch of PlayerProcessingPipeline carries the status from
    CheckCompleted. Defaulting a missing status to ``first_run`` used to make a
    normal_run take the UpdateHistory path silently (and made last_run archive),
    so a missing/invalid value is an explicit failure instead.
    """
    status = event.get("status")
    if status not in _RUN_STATUSES:
        logger.error(f"{caller} received an invalid run status: {status!r}")
        raise ValueError(f"{caller} requires status in {_RUN_STATUSES}, got {status!r}")
    return status


def _carry_status(output, event):
    """Pass the run status through a handler that does not consume it."""
    if "status" in event:
        output["status"] = event["status"]
    return output


def _ensure_lineup_fields(players):
    """Keep existing lineup values, filling only players that never had any.

    The mid-morning refresh must not replace a good 03:00 projection with
    UNKNOWN just because both lineup fetches came back empty. On the first run
    the players have no lineup keys yet, so they still get the explicit UNKNOWN
    the archive treats as "we tried and missed".
    """
    for player in players:
        player.setdefault("lineup_unit", None)
        player.setdefault("lineup_position_group", None)
        player.setdefault("pp_unit", None)
        player.setdefault("lineup_status", "UNKNOWN")
    return players


@lambda_handler_error_responder
def handle_backfill(event, context):
    """
    Backfills the database with who scored for each game, then records the
    actual lineups and starting goalies of recently completed games.

    Args:
        event (dict): Unused event data.
        context (dict): Unused Lambda context.

    Returns:
        dict: A dictionary containing:
            - "statusCode" (int): HTTP status code.
            - "status" (str): The run status, passed through so the
              first_run chain still has it after the GetPlayers sub-machine.
    """
    backfill_dates()
    record_actual_lineups_for_yesterday()

    output = {"statusCode": 200}
    return _carry_status(output, event)


@lambda_handler_error_responder
def handle_check_completed(event, context):
    """
    Checks if the data has been previously retrieved for the day.

    Returns only the run status: the roster is well over the Step Functions
    256KB state limit, so every branch of PlayerProcessingPipeline recomputes
    it via the GetPlayers sub-machine instead of carrying it here.

    Args:
        event (dict): Optional ``last_game`` flag set by the final
            EventBridge game-start trigger of the day.
        context (dict): Unused Lambda context.

    Returns:
        dict: A dictionary containing:
            - "statusCode" (int): HTTP status code.
            - "status" (str): The current status of data retrieval.
    """

    already_published = check_db_for_date()
    if event.get("last_game"):
        status = "last_run"
    elif already_published:
        status = "normal_run"
    else:
        status = "first_run"

    return {"statusCode": 200, "status": status}


def _enrichment_slices(event):
    """Players/teams/goalies for an enrichment step.

    Pipeline states are lean: the slices come from the Working-* tables
    (staged by the previous step). An event that carries ``players`` explicitly
    (direct invocations, first_run entry from GetPlayers) is honoured instead.
    """
    if "players" in event:
        return event.get("players"), event.get("teams"), event.get("goalies")
    return load_working_set()


@lambda_handler_error_responder
def handle_load_working_set(event, context):
    """
    Verifies today's working set exists for a normal_run or last_run.

    Replaces the GetPlayers sub-machine on those branches: the morning's
    roster, stats and predictions stay in the Working-* tables and the
    enrichment steps re-read them inside their Lambdas, so this state is
    status-only -- the fully enriched roster is far over the Step Functions
    256KB state limit. ``load_working_set`` raises loudly when nothing was
    persisted for today (e.g. the day's first_run predates this feature).

    Args:
        event (dict): The status-only state from CheckCompleted; ``status`` is
            carried through so CheckSaveHistory still routes correctly.
        context (dict): Unused Lambda context.

    Returns:
        dict: A dictionary containing:
            - "statusCode" (int): HTTP status code.
            - "status" (str): The run status, passed through.
            - "date" (str): Today's pick date.
    """
    status = _require_status(event, "LoadWorkingSet")
    load_working_set()

    return {"statusCode": 200, "status": status, "date": get_date()}


@lambda_handler_error_responder
def handle_get_teams(event, context):
    """
    Gets a list of all the teams playing today.

    Args:
        event (dict): Unused event data.
        context (dict): Unused Lambda context.

    Returns:
        dict: A dictionary containing:
            - "statusCode" (int): HTTP status code.
            - "teams" (list): Retrieved team data.
    """
    data = get_todays_schedule()

    teams = enrich_teams(get_teams(data))
    logger.info(f"Found [{len(teams)}] teams")

    return {"statusCode": 200, "teams": TEAM_INFO_SCHEMA.dump(teams, many=True)}


@lambda_handler_error_responder
def handle_get_players_from_team(event, context):
    """
    Gets players for a team and returns the complete team structure with players.

    Args:
        event (dict): A dictionary of a single teams data.
        context (dict): Unused Lambda context.

    Returns:
        dict: A dictionary containing team information and players:
            - "team_name" (str): Team name.
            - "team_abbr" (str): Team abbreviation.
            - "season" (str): Season identifier.
            - "team_id" (int): Team ID.
            - "opponent_id" (int): Opponent team ID.
            - "home" (bool): Whether team is playing at home.
            - "players" (list): Retrieved player data for the given team.
    """
    team = GameTeam.from_mapping(event)

    logger.info(f"Getting players for team: {team.team_name}")
    players = get_players_from_team(team)
    logger.info(f"Found [{len(players)}] players for team")

    output = {key: event[key] for key in TEAM_INFO_SCHEMA.fields if key in event}
    output["players"] = PLAYER_INFO_SCHEMA.dump(players, many=True)

    return output


@lambda_handler_error_responder
def handle_get_tims(event, context):
    """
    Retrieve Tim Horton's data for today.

    The fully enriched set is staged to the Working-* tables by every step of
    the enrichment chain; SaveToDb, UpdateHistory and PublishToDb re-read the
    slices inside their Lambdas so the roster never round-trips through Step
    Functions state -- on heavy slates (15-game days) that hit the 256KB
    limit at this step.

    Args:
        event (dict): A dictionary of all player data.
            - "status" (str): The run status. The pipeline routes the day's
              ``last_run`` straight to PublishToDb (which clears tims itself),
              so GetTims normally never sees it; the all-tims-0 tolerance on
              ``last_run`` remains as a defensive fallback for direct
              invocations, since the picks API is locked once every game has
              started.
        context (dict): Unused Lambda context.

    Returns:
        dict: A dictionary containing:
            - "statusCode" (int): HTTP status code.
            - "date" (str): The current date.
            - "status" (str): The run status, passed through.
    """
    status = _require_status(event, "GetTims")
    players, teams, goalies = _enrichment_slices(event)

    players = get_tims(players, allow_empty=status == "last_run")
    if players:
        save_working_set(players, teams or [], goalies)

    return {"statusCode": 200, "date": get_date(), "status": status}


@lambda_handler_error_responder
def handle_publish_db(event, context):
    """
    Publishes the player data to the public database.

    Joins relational ``players`` + ``teams`` + ``goalies`` into full rows
    for the write only; the state itself stays lean. The enriched roster is
    read back from the Working-* tables (staged by GetLineups/GetTims)
    unless the caller carries ``players`` explicitly (last_run re-entry and
    the empty-roster first_run path).

    On the day's ``last_run`` every game has started, so the pipeline skips
    the enrichment chain (the picks API is locked by then and the Tims read
    can only fail) and the tims groups are cleared here instead: every player
    is published at tims=0, which the frontend renders as its "All games have
    started today" state. No external API is called on this branch.

    Args:
        event (dict): A dictionary of all player data.
            - "status" (str): The run status; ``last_run`` clears tims.
        context (dict): Unused Lambda context.

    Returns:
        dict: A dictionary containing:
            - "statusCode" (int): HTTP status code.
            - "date" (str): The pick date this run published (the event's
              carried ``date``, else the pipeline's Toronto get_date()),
              consumed downstream by the KickMLPicks state.
    """

    if "players" in event:
        entries = event.get("players") or []
        teams = event.get("teams")
        goalies = event.get("goalies")
    else:
        # Lean state from GetTims/UpdateHistory: reload the staged slices.
        entries, teams, goalies = load_working_set()

    if event.get("status") == "last_run":
        for player in entries:
            player["tims"] = 0

    if teams or goalies:
        entries = denormalize_players_for_db(entries, teams, goalies, keep_team_abbr=True)

    publish_public_db(entries)

    # The date travels back up so the KickMLPicks state can relay an EXPLICIT
    # pick date to the MLPicksKick relay (PR #146 follow-up race fix). The
    # kick used to be a parallel EventBridge target that could run the
    # Actions pass BEFORE this write path completed; now it fires from the
    # END of the run, and 'event.date or get_date()' is the same pick date
    # every handler in this run already used (first_run/normal_run paths
    # re-enter without a state-carried date, so the fallback is canonical).
    return {"statusCode": 200, "date": event.get("date") or get_date()}


@lambda_handler_error_responder
def handle_save_players(event, context):
    """
    Archives a batch of players to the Supabase Player-Snapshots table
    (Step Functions SaveToDb).

    Upserts on (date, player_id), so re-running the pipeline for a date
    refreshes that date's rows in place instead of appending a duplicate roster.

    The enriched roster is read back from the Working-* tables (staged by
    GetLineups/GetTims) instead of round-tripping through Step Functions
    state, which hit the 256KB limit on heavy slates; the returned state stays
    lean for the same reason.

    Joins relational ``players`` + ``teams`` + ``goalies`` into full rows
    for the upload only.

    Args:
        event (dict): A dictionary containing:
            - "status" (str): The run status.
            - "date" (str, optional): The date the players are for, applied to
              each row.
            - "players" (list, optional): Direct invocations may still carry
              the roster; pipeline states are lean.
        context (dict): Unused Lambda context.

    Returns:
        dict: A dictionary containing:
            - "statusCode" (int): HTTP status code.
            - "status" (str): The run status, passed through for CheckSaveHistory.
    """

    status = _require_status(event, "SavePlayers")
    date = event.get("date") or get_date()

    if "players" in event:
        players = event.get("players") or []
        teams = event.get("teams") or []
        goalies = event.get("goalies")
    else:
        players, teams, goalies = load_working_set()

    if players:
        if teams or goalies:
            upload_rows = denormalize_players_for_db(players, teams, goalies)
        else:
            upload_rows = players
        save_player_snapshots(upload_rows, date=date)

    return {"statusCode": 200, "status": status}


@lambda_handler_error_responder
def handle_parse_teams(event, context):
    # ParseData normally receives the Map's list, so the status is restored by
    # the EnsureFirstRunStatus Pass state in PlayerProcessingPipeline. A caller
    # that hands over a state dict keeps its status and its ``teams`` payload.
    if isinstance(event, dict):
        output = merge_players_and_teams(event.get("teams") or [])
        _carry_status(output, event)
    elif event == []:
        output = {"players": [], "teams": []}
    else:
        output = merge_players_and_teams(event)
    return output


@lambda_handler_error_responder
def handle_save_historic_db(event, context):
    """
    Saves the player data to the historic database.

    Picks are chosen from lean players (stat + tims only), then joined with
    ``teams``/``goalies`` for the historic write so stored rows keep the
    full denormalized columns.

    The roster is read back from the Working-* tables (staged by
    GetLineups/GetTims) unless the caller carries ``players`` explicitly
    (the empty-roster first_run path), keeping the Step Functions state lean.
    """

    came_with_players = "players" in event
    if came_with_players:
        players = event.get("players")
        teams = event.get("teams")
        goalies = event.get("goalies")
    else:
        # Lean state from SavePlayers: reload the slices GetTims staged.
        players, teams, goalies = load_working_set()

    picks = choose_picks(players)

    if picks and (teams or goalies):
        picks = denormalize_players_for_db(picks, teams, goalies)

    yesterday_results = write_historic_db(picks)

    new_metrics = calculate_metrics(yesterday_results)
    update_metrics(new_metrics)

    # Season flow runs alongside lifetime; lifetime is left untouched.
    season_id = resolve_season_id(yesterday_results)
    new_season_metrics = calculate_season_metrics(yesterday_results, season_id)
    update_season_metrics(new_season_metrics, season_id)

    output = {"statusCode": 200}
    if came_with_players:
        # Empty-roster first_run (CheckIfPlayersOutputIsEmpty routes here with
        # players: [] before the working set was ever staged): echo the tiny
        # payload so PublishToDb wipes today's Picks rows instead of raising
        # on a missing working set.
        output["players"] = players
        if teams is not None:
            output["teams"] = teams
        if goalies is not None:
            output["goalies"] = goalies
    return output


@lambda_handler_error_responder
def handle_get_injuries(event, context):
    """
    Scrape current injury data from RotoWire.

    Injury fields stay denormalized per skater (2 small fields); the enriched
    roster is staged to the Working-* tables and the returned state is lean:
    GetGoalies re-reads the slices instead of receiving the roster through
    Step Functions state, which hit the 256KB limit on heavy slates.

    Args:
        event (dict): A dictionary containing player data.
        context (dict): Unused Lambda context.

    Returns:
        dict: A dictionary containing:
            - "statusCode" (int): HTTP status code.
            - "status" (str): The run status, passed through.
    """
    players, teams, goalies = _enrichment_slices(event)

    injuries = get_injury_data()
    if injuries is None:
        # A failed fetch must not be treated as "nobody is injured": that would
        # stamp every skater HEALTHY and erase the 03:00 working-set values.
        logger.error("Injury fetch failed; keeping existing injury fields")
        merged_info = players
    else:
        merged_info = merge_injury_data(players, injuries)

    # Stage the slices for the next step (GetGoalies owns the goalies slice;
    # whatever is staged here is simply re-staged until it overwrites). An
    # empty roster must never wipe the Working-Players table.
    if merged_info:
        save_working_set(merged_info, teams, goalies)

    output = {"statusCode": 200}
    _carry_status(output, event)
    return output


@lambda_handler_error_responder
def handle_get_goalies(event, context):
    """
    Fetch starting goalies from RotoWire, enrich with NHL stats, and keep
    them relational (hard cutover: no legacy denormalized fallback).

    Starters are returned as a separate ``goalies`` list keyed by numeric
    ``team_id`` instead of duplicating ~10 ``opp_goalie_*`` fields onto every
    skater -- that duplication is what exceeded the Step Functions 256KB
    state limit. The opponent join (via ``teams[].opponent_id``) happens only
    inside the final DB lambdas. No NHL schedule fetch is needed here.

    The slices are staged to the Working-* tables and the returned state is
    lean: GetLineups re-reads them instead of receiving the roster through
    Step Functions state.

    Args:
        event (dict): A dictionary containing relational players + teams.
        context (dict): Unused Lambda context.

    Returns:
        dict: A dictionary containing:
            - "statusCode" (int): HTTP status code.
            - "status" (str): The run status, passed through.
    """
    players, teams, prior_goalies = _enrichment_slices(event)

    starters = enrich_starting_goalies()
    if starters is None:
        # A failed fetch must not overwrite the day's goalie data with
        # opp_goalie_*=None/UNKNOWN. ``None`` is the sentinel downstream
        # denormalizers use to leave those columns untouched.
        logger.error("Starting goalie fetch failed; preserving existing goalie data")
        goalies = prior_goalies
    else:
        goalies = build_goalies_with_team_id(starters, teams)

    if players:
        save_working_set(players, teams, goalies)

    output = {"statusCode": 200}
    _carry_status(output, event)
    return output


@lambda_handler_error_responder
def handle_get_lineups(event, context):
    """
    Fetch projected starting lineups and merge them into each skater.

    Forward lines and defence pairs come from the NHL.com daily projections
    article; power play units come from the RotoWire lineups page. Both sources
    are optional here: if either fails the other still contributes, and if both
    fail the player's existing lineup fields are preserved (players with no
    prior values get ``lineup_status: UNKNOWN``) rather than failing the
    pipeline or erasing the morning projection.

    The slices are staged to the Working-* tables and the returned state is
    lean: GetTims re-reads them instead of receiving the roster
    through Step Functions state.

    Args:
        event (dict): A dictionary containing player data.
        context (dict): Unused Lambda context.

    Returns:
        dict: A dictionary containing:
            - "statusCode" (int): HTTP status code.
            - "status" (str): The run status, passed through.
    """
    players, teams, goalies = _enrichment_slices(event)

    def _passthrough(payload_players):
        # Stage and return lean: the next step re-reads the staged slices.
        if payload_players:
            save_working_set(payload_players, teams, goalies)
        output = {"statusCode": 200}
        _carry_status(output, event)
        return output

    if not players:
        return _passthrough(players)

    # Each source is fetched independently so one being down still lets the other
    # contribute. Any unexpected failure here preserves the lineup fields already
    # on the working set rather than rewriting good projections as UNKNOWN.
    # The NHL.com article is edited in place and can lag a day, so it is filtered
    # against the target date's actual schedule; RotoWire carries today's games.
    date = event.get("date") or get_date()
    slate_pairs = build_slate_pairs(teams)
    if not slate_pairs:
        slate_pairs = get_schedule_slate_pairs(date)

    try:
        nhl_games = get_nhl_com_lineups(slate_pairs=slate_pairs, target_date=date)
    except Exception as e:  # noqa: BLE001
        logger.error(f"Error fetching NHL.com lineups: {e}")
        nhl_games = []

    try:
        rotowire_games = get_rotowire_lineups()
    except Exception as e:  # noqa: BLE001
        logger.error(f"Error fetching RotoWire lineups: {e}")
        rotowire_games = []

    if not nhl_games and not rotowire_games:
        logger.error("Both lineup sources returned no games; keeping existing lineup fields")
        return _passthrough(_ensure_lineup_fields(players))

    logger.info(
        f"Lineup sources for {len(players)} players: "
        f"nhl.com={len(nhl_games)} games, rotowire={len(rotowire_games)} games"
    )

    try:
        merged_info = merge_lineup_data(players, nhl_games, rotowire_games, teams=teams)
    except Exception as e:  # noqa: BLE001
        logger.error(f"Error merging lineup data: {e}")
        return _passthrough(_ensure_lineup_fields(players))

    return _passthrough(merged_info)


@lambda_handler_error_responder
def handle_emails(event, context):
    """
    Sends out emails to users with their smartscore picks.

    Picks are read here rather than carried in the Step Functions state.
    The roster is well over the 256KB state limit now that each skater row
    carries the opp_goalie_* and lineup columns, and ``choose_picks``
    reduces it to a handful of rows regardless.

    Args:
        event (dict): A dictionary containing the run status. ``players`` is
            honoured for direct invocation, but NotifyUsers does not send it.
        context (dict): Unused Lambda context.

    Returns:
        dict: A dictionary containing status code.
    """
    picks = choose_picks(event.get("players") or get_published_picks())
    if not picks:
        # A failed/racing publish can briefly leave Picks empty. Failing the
        # NotifyUsers execution is not useful; log loudly and skip this send.
        logger.error(f"No picks found for {get_date()}; skipping the email send")
        return {"statusCode": 200, "skipped": True}

    users = get_all_emails()  # Now returns list of dicts with email and display_name
    for user in users:
        logger.info(f"Sending email to {user['email']} (Display name: {user.get('display_name', '')})")

    send_emails(users, picks)

    return {
        "statusCode": 200,
    }


@lambda_handler_error_responder
def handle_ml_picks_kick(event, context):
    """
    Per-game ML picks kick relay -> GitHub Actions.

    Invoked by the KickMLPicks Task state at the END of the
    PlayerProcessingPipeline run (after SaveToDb/UpdateHistory/PublishToDb),
    so the Actions pass only ever starts once today's snapshot rows (incl.
    fresh Tims groups) are published. Understands only {date, dry} and
    performs exactly one GitHub ``repository_dispatch`` (event_type
    ml-picks-game) per invocation - no Supabase access and no picks logic;
    the ml-picks.yml workflow holds those.
    docs/ml-picks-runbook.md ("Per-game kick").

    Args:
        event (dict): The invoking state's payload; carries the explicit
            pick ``date`` (YYYY-MM-DD) and optionally a ``dry`` flag. A
            manual (owner) invoke may omit ``date`` - Toronto-today is
            used then.
        context (dict): Unused Lambda context.

    Returns:
        dict: relay outcome incl. the exact client_payload sent.
    """
    event = dict(event or {})
    started = event.pop("started", None)
    if "final" not in event and started:
        # The state passes its execution start time: a run that started
        # after the day's lock is final and may write Historic-Picks.
        event["final"] = is_final_kick(event.get("date") or get_date(), started)
    return relay_game_kick(event)


@lambda_handler_error_responder
def handle_lineup_watch(event, context):
    """
    Watch the NHL.com lineups article and lock the day's picks once it is in.

    Invoked every 15 minutes by the LineupWatchTrigger rule. Starts a
    pipeline run when the article covers more of today's games, and locks
    the picks (final pipeline run + email) once every game is covered or the
    first puck drop is near. See lineup_watch.py.

    Args:
        event (dict): Unused; an explicit ``date`` (YYYY-MM-DD) is honoured
            for manual invocations.
        context (dict): Unused Lambda context.

    Returns:
        dict: The tick's outcome (action, coverage, lock time).
    """
    date = (event or {}).get("date") or get_date()
    schedule = get_nhl_client().get_schedule(date)
    return {"statusCode": 200, **run_watch(date, schedule)}


@lambda_handler_error_responder
def handle_live_games(event, context):
    """
    Refresh the Live-Games table the UI's locked picks read.

    Invoked every 10 minutes during game hours by the LiveGamesTrigger rule.
    Calls the NHL score feed only while a slate game is in progress; see
    live_games.py.

    Args:
        event (dict): Unused.
        context (dict): Unused Lambda context.

    Returns:
        dict: The tick's outcome (write or skip, and why).
    """
    return {"statusCode": 200, **refresh_live_games(get_nhl_client())}
