"""Backfill Lineups-Actual-{ENV} for past seasons.

The morning Backfill step (actual_lineups.record_actual_lineups) only looks
back a few days, so the table starts on the day it shipped. The model trains
on these rows, so this script fills every completed regular season and
playoff game before that, in exactly the format the daily step writes: rows
come out of the same :func:`actual_lineups.build_rows`, fed an NHL-shaped box
score and shift chart.

Two sources:

* ``--seasons`` (dumps): the raw NHL store dumps, <dump dir>/<season>.sql.gz.
  They live in Supabase Storage (ml-artifacts/nhl/dumps/); fetch them with
  SmartScoreML's ``uv run python ml/dump_store.py --pull`` and pass that
  checkout's data/dumps as ``--dump-dir`` (default: data/dumps here).
  Its ``boxscores_raw`` holds each game's normalised box score, ``shifts`` the
  shift chart, and ``player_games`` the goalie game logs (shots against,
  saves, goals against, decision, games started) the normalised box score
  lacks. A game
  the dump has no shift chart for is fetched from the NHL (JSON feed, then
  the HTML TOI reports, as the daily step does).
* ``--from/--to`` (api): dates past the dumps (the current season up to the
  day the daily step started) are read from the NHL like the daily step does.

Every NHL request waits ``--throttle`` seconds first. Games already fully
stored are skipped, so the script can be stopped and rerun.

Usage (from the repo root)::

    ENV=prod uv run python smartscore/scripts/backfill_actual_lineups.py --seasons 20242025 --dates 2024-10-04 --dry
    ENV=prod uv run python smartscore/scripts/backfill_actual_lineups.py            # every default season
    ENV=prod uv run python smartscore/scripts/backfill_actual_lineups.py --from 2026-10-07 --to 2026-12-14
"""

import argparse
import datetime
import gzip
import json
import re
import sqlite3
import sys
import time
from pathlib import Path
from typing import Dict, Iterator, List, Optional, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import actual_lineups  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[2]
DUMP_DIR = REPO_ROOT / "data" / "dumps"
DUMP_TABLES = ("boxscores_raw", "shifts", "player_games")
DEFAULT_SEASONS = ("20212022", "20222023", "20232024", "20242025", "20252026")
DEFAULT_THROTTLE = 0.5

_INSERT = re.compile(r"INSERT INTO (\w+) \(([^)]*)\) VALUES")


class Throttled:
    """Sleep before each NHL request so a long backfill stays polite."""

    def __init__(self, seconds: float):
        self.seconds = seconds
        self.requests = 0

    def __call__(self, fn, *args):
        time.sleep(self.seconds)
        self.requests += 1
        return fn(*args)


def load_dump(path: Path) -> sqlite3.Connection:
    """The dump's box score, shift and game log rows in an in-memory db.

    Only the INSERTs for :data:`DUMP_TABLES` are run; each table is created
    from the column list of its first INSERT, so this needs nothing from the
    ml/ tooling."""
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    created = set()
    with gzip.open(path, "rt", encoding="utf-8") as dump:
        for line in dump:
            match = _INSERT.match(line)
            if not match or match.group(1) not in DUMP_TABLES:
                continue
            table = match.group(1)
            if table not in created:
                conn.execute(f"CREATE TABLE {table} ({match.group(2)})")
                created.add(table)
            conn.execute(line)
    for table in DUMP_TABLES:
        if table not in created:
            raise ValueError(f"{path.name} has no {table} rows")
    conn.execute("CREATE INDEX shifts_game ON shifts (game_id)")
    conn.execute("CREATE INDEX player_games_game ON player_games (game_id)")
    return conn


def _goalie_line(record: Dict, log: Optional[sqlite3.Row]) -> Dict:
    """Goalie fields the live box score carries. A goalie with a game log
    gets its counts and ``starter``; a dressed backup who never played reads
    0/0 and not started, as the live feed shows it; otherwise unknown."""
    played = (actual_lineups._toi_minutes(record.get("toi")) or 0.0) > 0
    if log is not None and log["shots_against"] is not None:
        return {
            "shotsAgainst": log["shots_against"],
            "saves": log["saves"],
            "goalsAgainst": log["goals_against"],
            "decision": log["decision"] if "decision" in log.keys() else None,
            "starter": bool(log["games_started"]),
        }
    if not played:
        return {"shotsAgainst": 0, "saves": 0, "goalsAgainst": 0, "starter": False}
    return {"starter": None}


def nhl_boxscore(records: List[Dict], goalie_logs: Dict[int, sqlite3.Row]) -> Dict:
    """Rebuild the NHL box score shape build_rows reads from the dump's
    normalised appearance records."""
    home = next((r["team_abbrev"] for r in records if r.get("home")), None)
    away = next((r["team_abbrev"] for r in records if not r.get("home")), None)
    stats = {side: {"forwards": [], "defense": [], "goalies": []} for side in ("homeTeam", "awayTeam")}
    for record in records:
        side = "homeTeam" if record.get("home") else "awayTeam"
        player = {
            "playerId": record["player_id"],
            "name": {"default": record.get("name")},
            "sweaterNumber": record.get("sweater_number"),
            "position": record.get("position"),
            "toi": record.get("toi"),
            "pim": record.get("pim"),
        }
        if record.get("position") == "G":
            player.update(_goalie_line(record, goalie_logs.get(int(record["player_id"]))))
            group = "goalies"
        else:
            player.update(
                {
                    "goals": record.get("goals"),
                    "assists": record.get("assists"),
                    "points": record.get("points"),
                    "sog": record.get("shots"),
                    "powerPlayGoals": record.get("power_play_goals"),
                }
            )
            group = "defense" if record.get("position") == "D" else "forwards"
        stats[side][group].append(player)
    return {"homeTeam": {"abbrev": home}, "awayTeam": {"abbrev": away}, "playerByGameStats": stats}


def nhl_shifts(conn: sqlite3.Connection, game_id: int) -> List[Dict]:
    return [
        {
            "playerId": row["player_id"],
            "teamId": row["team_id"],
            "period": row["period"],
            "startTime": row["start_time"],
            "endTime": row["end_time"],
        }
        for row in conn.execute("SELECT * FROM shifts WHERE game_id = ?", (game_id,))
    ]


def dump_games(conn: sqlite3.Connection) -> Iterator[Tuple[str, int, Dict, List[Dict]]]:
    """(date, game_id, box score, shift chart) for each game in the dump;
    the shift chart is empty when the dump has none."""
    for row in conn.execute("SELECT game_id, payload FROM boxscores_raw ORDER BY game_id"):
        game_id = int(row["game_id"])
        if str(game_id)[4:6] not in ("02", "03"):
            continue
        records = json.loads(row["payload"])
        if not records:
            continue
        logs = {
            int(log["player_id"]): log
            for log in conn.execute(
                "SELECT * FROM player_games WHERE game_id = ? AND position = 'G'",
                (game_id,),
            )
        }
        yield records[0]["game_date"], game_id, nhl_boxscore(records, logs), nhl_shifts(conn, game_id)


def store(rows: List[Dict], dry: bool) -> int:
    return len(rows) if dry else actual_lineups.upsert_rows(rows)


def backfill_season(
    season: str, nhl: Throttled, dates=None, dry=False, dump_dir: Optional[Path] = None
) -> Dict[str, int]:
    summary = {"games": 0, "rows": 0, "skipped": 0, "api_shifts": 0, "no_shifts": 0, "failed": 0}
    conn = load_dump(Path(dump_dir or DUMP_DIR) / f"{season}.sql.gz")
    games = [g for g in dump_games(conn) if not dates or g[0] in dates]
    done = actual_lineups.stored_game_ids(sorted({g[0] for g in games}))
    for date, game_id, boxscore, dump_shifts in games:
        if game_id in done:
            summary["skipped"] += 1
            continue
        try:
            shifts = dump_shifts
            if not shifts:
                shifts = nhl(actual_lineups.fetch_shifts, game_id, boxscore)
                summary["api_shifts"] += 1
            rows = actual_lineups.build_rows(date, game_id, boxscore, shifts)
            if not any(row["lineup_unit"] for row in rows):
                summary["no_shifts"] += 1
            summary["rows"] += store(rows, dry)
            summary["games"] += 1
        except Exception as exc:  # noqa: BLE001 - one bad game must not stop a season
            print(f"  {season} game {game_id} on {date} failed: {exc}", flush=True)
            summary["failed"] += 1
    conn.close()
    return summary


def backfill_dates(nhl_client, nhl: Throttled, start: str, end: str, dry=False) -> Dict[str, int]:
    """The daily step's own path for dates the dumps do not cover."""
    summary = {"games": 0, "rows": 0, "skipped": 0, "no_shifts": 0, "failed": 0}
    day, last = datetime.date.fromisoformat(start), datetime.date.fromisoformat(end)
    dates = []
    while day <= last:
        dates.append(day.isoformat())
        day += datetime.timedelta(days=1)
    done = set()
    for offset in range(0, len(dates), 30):
        done |= actual_lineups.stored_game_ids(dates[offset : offset + 30])
    for date in dates:
        try:
            game_ids = nhl(actual_lineups.completed_games, nhl_client, date)
        except Exception as exc:  # noqa: BLE001
            print(f"  score feed failed for {date}: {exc}", flush=True)
            summary["failed"] += 1
            continue
        for game_id in game_ids:
            if game_id in done:
                summary["skipped"] += 1
                continue
            try:
                boxscore = nhl(actual_lineups.fetch_boxscore, game_id)
                shifts = nhl(actual_lineups.fetch_shifts, game_id, boxscore)
                rows = actual_lineups.build_rows(date, game_id, boxscore, shifts)
                if not rows:
                    continue
                if not any(row["lineup_unit"] for row in rows):
                    summary["no_shifts"] += 1
                summary["rows"] += store(rows, dry)
                summary["games"] += 1
            except Exception as exc:  # noqa: BLE001
                print(f"  game {game_id} on {date} failed: {exc}", flush=True)
                summary["failed"] += 1
    return summary


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument(
        "--seasons", nargs="*", default=None, help=f"dump seasons (default {' '.join(DEFAULT_SEASONS)})"
    )
    parser.add_argument("--dates", nargs="*", default=None, help="only these game dates (dump mode)")
    parser.add_argument("--dump-dir", type=Path, default=None, help=f"where the season dumps are (default {DUMP_DIR})")
    parser.add_argument("--from", dest="start", default=None, help="first date to read from the NHL (api mode)")
    parser.add_argument("--to", dest="end", default=None, help="last date to read from the NHL (api mode)")
    parser.add_argument("--throttle", type=float, default=DEFAULT_THROTTLE, help="seconds before each NHL request")
    parser.add_argument("--dry", action="store_true", help="build the rows but write nothing")
    args = parser.parse_args(argv)

    nhl = Throttled(args.throttle)
    print(f"Backfilling {actual_lineups.ACTUAL_LINEUPS_TABLE} (dry={args.dry})", flush=True)
    if args.start:
        from smartscore_info_client.api.nhle import NHLClient  # noqa: PLC0415

        summary = backfill_dates(NHLClient(), nhl, args.start, args.end or args.start, args.dry)
        print(f"{args.start}..{args.end or args.start}: {summary}", flush=True)
    else:
        for season in args.seasons or DEFAULT_SEASONS:
            summary = backfill_season(season, nhl, set(args.dates or []), args.dry, args.dump_dir)
            print(f"{season}: {summary}", flush=True)
    print(f"NHL requests: {nhl.requests}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
