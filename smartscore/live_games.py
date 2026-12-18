"""Publish live game state and goal scorers for the UI's locked picks.

The site lets a visitor lock in three picks (kept in their browser) and then
shows, close to live, whether each one has scored, is still alive, or is out
of chances. The browser can't read the NHL API itself (no CORS) and a per-
visitor proxy is what the Schedule table replaced, so this job is the single
reader: every 10 minutes while games can be on it pulls the NHL score feed
once and writes one row per game to ``Live-Games-{ENV}``, which the UI reads
with the anon key like every other table.

The slate is whatever ``Schedule-{ENV}`` holds (the pipeline rewrites it each
morning), not the Toronto calendar date, so games that run past midnight
Eastern keep updating under their own date.

Each tick costs no NHL call unless a game on the slate has started and not
every game is already final in the table.
"""

import datetime
from typing import Dict, List, Optional

from aws_lambda_powertools import Logger

from config import ENV
from utility import exponential_backoff_supabase_request

logger = Logger()

FINAL_STATES = {"FINAL", "OFF"}


def _parse_utc(value: str) -> Optional[datetime.datetime]:
    try:
        return datetime.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (AttributeError, ValueError):
        return None


def needs_refresh(schedule: List[Dict], live_rows: List[Dict], now: datetime.datetime) -> bool:
    """Whether the NHL feed is worth calling on this tick.

    No: nothing on the slate has started yet, or every game already has a
    final row. Yes otherwise.
    """
    started = [
        game for game in schedule if (start := _parse_utc(game.get("start_time_utc", ""))) is not None and start <= now
    ]
    if not started:
        return False
    final_ids = {row.get("game_id") for row in live_rows if row.get("game_state") in FINAL_STATES}
    return any(game.get("game_id") not in final_ids for game in schedule)


def build_live_rows(score_data: Dict, date: str, game_ids: set, updated_at: str) -> List[Dict]:
    """One Live-Games row per slate game in the NHL ``/v1/score`` payload.

    ``scorer_ids`` lists the scorer's player id once per goal, in order, so a
    two-goal night shows up twice. Shootout goals are left out: they don't
    count as goals for a player.
    """
    rows = []
    for game in (score_data or {}).get("games") or []:
        if not isinstance(game, dict) or game.get("id") not in game_ids:
            continue
        home = game.get("homeTeam") or {}
        away = game.get("awayTeam") or {}
        clock = game.get("clock") or {}
        period = (game.get("periodDescriptor") or {}).get("number") or game.get("period")
        scorer_ids = [
            goal["playerId"]
            for goal in game.get("goals") or []
            if isinstance(goal, dict)
            and goal.get("playerId") is not None
            and (goal.get("periodDescriptor") or {}).get("periodType") != "SO"
        ]
        rows.append(
            {
                "date": date,
                "game_id": game["id"],
                "game_state": game.get("gameState") or "FUT",
                "period": period,
                "clock": clock.get("timeRemaining"),
                "in_intermission": bool(clock.get("inIntermission")),
                "home_abbr": home.get("abbrev"),
                "away_abbr": away.get("abbrev"),
                "home_score": home.get("score"),
                "away_score": away.get("score"),
                "scorer_ids": scorer_ids,
                "updated_at": updated_at,
            }
        )
    return rows


def refresh_live_games(nhl_client, now: Optional[datetime.datetime] = None) -> Dict:
    """One tick: read the slate, call the NHL feed if needed, rewrite the table."""
    now = now or datetime.datetime.now(datetime.timezone.utc)
    schedule = exponential_backoff_supabase_request(f"Schedule-{ENV}") or []
    if not schedule:
        return {"action": "skip", "reason": "no slate"}
    date = schedule[0]["date"]

    live_rows = exponential_backoff_supabase_request(f"Live-Games-{ENV}", eq=("date", date)) or []
    if not needs_refresh(schedule, live_rows, now):
        return {"action": "skip", "reason": "no game in progress", "date": date}

    score = nhl_client.get_score(date)
    rows = build_live_rows(score, date, {g["game_id"] for g in schedule}, now.isoformat())
    if not rows:
        logger.warning(f"NHL score feed for {date} matched none of the {len(schedule)} slate games")
        return {"action": "skip", "reason": "no matching games", "date": date}

    # Unscoped POST: full wipe then insert, so the table only ever holds the
    # current slate (same as Schedule).
    exponential_backoff_supabase_request(f"Live-Games-{ENV}", method="post", json_data=rows)
    states = sorted({row["game_state"] for row in rows})
    logger.info(f"Live-Games {date}: wrote {len(rows)} games, states {states}")
    return {"action": "write", "date": date, "games": len(rows), "states": states}
