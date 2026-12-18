"""
Lineup watcher: refresh the picks when NHL.com posts its lines, then lock them.

NHL.com posts one projected-lineups article for the whole slate, usually
between 2 and 4 PM ET, long after the 4 AM run. ``LineupWatch-{ENV}`` runs
every 15 minutes through the afternoon and evening (EventBridge, UTC) and on
each tick:

1. Reads today's slate (team pairs and the first puck drop) from the NHL
   schedule, and the article's coverage of it (games on today's slate that
   the article lists).
2. Locks the day's picks when every game is covered, or when the first puck
   drop is less than ``LOCK_LEAD_MINUTES`` away (the fallback deadline; the
   picks then use whatever lines exist plus the ML last-game fallback).
   Locking starts a pipeline run, records ``locked_at`` and schedules the
   picks email ``EMAIL_DELAY_MINUTES`` later, once the ML run has finished.
3. Otherwise, when the article covers more games than at the last tick (or
   was republished), starts a pipeline run so the site's picks pick up the
   new lines.

After the lock, every ML kick from a pipeline run that STARTED at or after
``locked_at`` is marked ``final``. SmartScoreML writes Historic-Picks only on
a final run, and only once per date, so the saved picks are the first run
made with the lineups in. The per-game runs after that keep refreshing the
site without touching history.

State lives in one SSM parameter per environment (``STATE_PARAMETER``),
holding today's date, the coverage seen, the article's dateModified and
``locked_at``. A new date resets it. Each tick also publishes a one-row
summary to ``Lineup-Status-{ENV}`` (``STATUS_TABLE``) for the site's small
lineup indicator, since the site cannot read SSM.
"""

import datetime
import json
from typing import Dict, Optional, Set, Tuple

from aws_lambda_powertools import Logger
from dateutil import parser as date_parser

from config import ENV
from nhl_lineups import get_nhl_com_article
from utility import EMAIL_RULE_PREFIX as UTILITY_EMAIL_RULE_PREFIX
from utility import (
    create_cron_schedule,
    exponential_backoff_supabase_request,
    get_events_client,
    get_ssm_client,
    get_sts_client,
)

logger = Logger()

STATE_PARAMETER = f"/smartscore/{ENV}/lineup_watch"

#: One row for the current day, read by the site's lineup indicator.
STATUS_TABLE = f"Lineup-Status-{ENV}"

#: Lock this long before the first puck drop at the latest. The watcher ticks
#: every 15 minutes, so the lock lands 30 to 45 minutes before the first game.
LOCK_LEAD_MINUTES = 45

#: The email waits this long after the lock: the lock's pipeline run plus the
#: ML picks run on Actions take about 10 minutes together.
EMAIL_DELAY_MINUTES = 20

#: One-off rules for the day's email; delete_expired_rules clears old ones.
EMAIL_RULE_PREFIX = UTILITY_EMAIL_RULE_PREFIX

ACTION_NONE = "none"
ACTION_REFRESH = "refresh"
ACTION_LOCK = "lock"


def _utc_now() -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone.utc)


def _as_utc(value) -> Optional[datetime.datetime]:
    """Parse an ISO time (or pass a datetime) into an aware UTC datetime."""
    if value is None or value == "":
        return None
    parsed = value if isinstance(value, datetime.datetime) else date_parser.isoparse(str(value))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=datetime.timezone.utc)
    return parsed.astimezone(datetime.timezone.utc)


# --- State -----------------------------------------------------------------


def load_state(date: str) -> Dict:
    """Today's watcher state, or a fresh one when the parameter is missing or from another date."""
    try:
        raw = get_ssm_client().get_parameter(Name=STATE_PARAMETER)["Parameter"]["Value"]
        state = json.loads(raw)
    except Exception as e:  # noqa: BLE001 - a missing parameter is the normal first tick
        logger.info(f"Lineup watch: no stored state ({type(e).__name__}); starting fresh for {date}")
        state = {}
    if not isinstance(state, dict) or state.get("date") != date:
        return {"date": date, "covered": 0, "modified": None, "locked_at": None}
    return state


def save_state(state: Dict) -> None:
    get_ssm_client().put_parameter(
        Name=STATE_PARAMETER,
        Value=json.dumps(state, sort_keys=True),
        Type="String",
        Overwrite=True,
    )


def is_final_kick(date: str, started) -> bool:
    """Whether a pipeline run for ``date`` that started at ``started`` ran after the lock.

    Used by the ML kick: only those runs may write Historic-Picks. Any read
    failure answers False, so history is never written early.
    """
    try:
        state = load_state(date)
        locked_at = _as_utc(state.get("locked_at"))
        started_at = _as_utc(started)
    except Exception as e:  # noqa: BLE001
        logger.error(f"Lineup watch: could not tell whether this kick is final: {e}")
        return False
    return bool(locked_at and started_at and started_at >= locked_at)


def publish_status(
    date: str,
    slate_count: int,
    covered_pairs: Set[frozenset],
    locked_at: Optional[str],
    now: datetime.datetime,
) -> None:
    """Rewrite ``STATUS_TABLE`` with today's coverage for the site.

    Best effort: the indicator is cosmetic, so a failed write is logged and
    never stops the watcher from refreshing or locking the picks.
    """
    row = {
        "date": date,
        "slate_games": slate_count,
        "covered_games": len(covered_pairs),
        "covered_teams": sorted(team for pair in covered_pairs for team in pair),
        "locked_at": locked_at,
        "updated_at": now.isoformat(),
    }
    try:
        # Unscoped POST: full wipe then insert, so the table holds one row.
        exponential_backoff_supabase_request(STATUS_TABLE, method="post", json_data=[row], max_retries=2)
    except Exception as e:  # noqa: BLE001
        logger.warning(f"Lineup watch: could not publish {STATUS_TABLE}: {e}")


# --- Slate and coverage ----------------------------------------------------


def slate_for(schedule: Dict, date: str) -> Tuple[Set[frozenset], Optional[datetime.datetime]]:
    """Team pairs (by abbreviation) and the first puck drop for ``date`` from an NHL schedule payload."""
    pairs: Set[frozenset] = set()
    starts = []
    for day in (schedule or {}).get("gameWeek") or []:
        if day.get("date") != date:
            continue
        for game in day.get("games") or []:
            away = ((game.get("awayTeam") or {}).get("abbrev") or "").upper()
            home = ((game.get("homeTeam") or {}).get("abbrev") or "").upper()
            if away and home:
                pairs.add(frozenset((away, home)))
            start = _as_utc(game.get("startTimeUTC"))
            if start:
                starts.append(start)
    return pairs, (min(starts) if starts else None)


def decide(
    state: Dict,
    slate_count: int,
    covered: int,
    modified: Optional[str],
    now: datetime.datetime,
    first_start: Optional[datetime.datetime],
) -> str:
    """What this tick should do: ``none``, ``refresh`` or ``lock``.

    Pure, so the schedule logic is testable without AWS or the network.
    """
    if state.get("locked_at") or slate_count == 0:
        return ACTION_NONE
    if covered >= slate_count:
        return ACTION_LOCK
    if first_start and now >= first_start - datetime.timedelta(minutes=LOCK_LEAD_MINUTES):
        # Also catches a watcher that was down past the deadline: a late lock
        # still beats a day with no saved picks.
        return ACTION_LOCK
    if covered > int(state.get("covered") or 0) or (covered and modified and modified != state.get("modified")):
        return ACTION_REFRESH
    return ACTION_NONE


# --- Actions ---------------------------------------------------------------


def _state_machine_arn(name: str) -> str:
    region = get_events_client().meta.region_name
    account_id = get_sts_client().get_caller_identity()["Account"]
    return f"arn:aws:states:{region}:{account_id}:stateMachine:{name}-{ENV}"


def start_pipeline(reason: str) -> None:
    import boto3  # noqa: PLC0415 - only the watcher starts executions

    arn = _state_machine_arn("PlayerProcessingPipeline")
    response = boto3.client("stepfunctions").start_execution(
        stateMachineArn=arn,
        input=json.dumps({"source": "lineupWatch", "reason": reason}),
    )
    logger.info(f"Lineup watch: started {response.get('executionArn')} ({reason})")


def schedule_email(at: datetime.datetime) -> str:
    """Put a one-off rule that starts NotifyUsers at ``at`` (UTC)."""
    rule_name = f"{EMAIL_RULE_PREFIX}{at.strftime('%Y%m%d%H%M')}-{ENV}"
    events = get_events_client()
    events.put_rule(Name=rule_name, ScheduleExpression=create_cron_schedule(at), State="ENABLED")
    role_arn = get_ssm_client().get_parameter(Name=f"/event_bridge_role/arn/{ENV}")["Parameter"]["Value"]
    events.put_targets(
        Rule=rule_name,
        Targets=[
            {
                "Id": "NotifyUsersTarget",
                "Arn": _state_machine_arn("NotifyUsers"),
                "RoleArn": role_arn,
                "Input": json.dumps({"source": "lineupWatch"}),
            }
        ],
    )
    logger.info(f"Lineup watch: picks email scheduled by {rule_name}")
    return rule_name


def run_watch(date: str, schedule: Dict, now: Optional[datetime.datetime] = None) -> Dict:
    """One watcher tick for ``date`` given the NHL schedule payload."""
    now = now or _utc_now()
    state = load_state(date)
    if state.get("locked_at"):
        logger.info(f"Lineup watch: {date} already locked at {state['locked_at']}")
        return {"action": ACTION_NONE, "date": date, "locked_at": state["locked_at"]}

    slate, first_start = slate_for(schedule, date)
    if not slate:
        logger.info(f"Lineup watch: no games on {date}")
        return {"action": ACTION_NONE, "date": date, "slate": 0}

    covered_pairs, modified = get_nhl_com_article(slate_pairs=slate)
    covered_pairs = covered_pairs & slate
    covered = len(covered_pairs)
    action = decide(state, len(slate), covered, modified, now, first_start)
    logger.info(
        f"Lineup watch {date}: article covers {covered}/{len(slate)} games "
        f"(modified {modified}, first puck {first_start}); action={action}"
    )

    if action == ACTION_LOCK:
        reason = "all games covered" if covered >= len(slate) else "first puck drop is near"
        # Saved before the run starts, so that run's kick already counts as
        # final. If the run cannot start, the lock is undone and the next
        # tick tries again.
        save_state({**state, "covered": covered, "modified": modified, "locked_at": now.isoformat()})
        try:
            start_pipeline(f"lock: {reason}")
        except Exception:
            save_state({**state, "covered": covered, "modified": modified, "locked_at": None})
            raise
        state["locked_at"] = now.isoformat()
        schedule_email(now + datetime.timedelta(minutes=EMAIL_DELAY_MINUTES))
    elif action == ACTION_REFRESH:
        start_pipeline(f"lineups: {covered}/{len(slate)} games")

    if action != ACTION_LOCK:
        save_state({**state, "covered": max(covered, int(state.get("covered") or 0)), "modified": modified})

    publish_status(date, len(slate), covered_pairs, state.get("locked_at"), now)

    return {
        "action": action,
        "date": date,
        "slate": len(slate),
        "covered": covered,
        "modified": modified,
        "locked_at": state.get("locked_at"),
    }
