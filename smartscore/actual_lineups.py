"""Record what actually happened in each completed game: lines, pairs, PP
units, starting goalies and each player's box score line.

The morning pipeline stores the PROJECTED lineup on every skater row
(``lineup_unit``/``pp_unit`` from NHL.com and RotoWire, ``opp_goalie_*`` from
the starter feeds). This module stores the answer key next to it, in
``Lineups-Actual-{ENV}``, one row per player per completed game:

* skaters: F1-F4 / D1-D3 and PP1/PP2 rebuilt from the NHL shift chart by
  :func:`shift_lineups.reconstruct_game` (``lineup_status`` ACTUAL). The
  shift chart comes from the stats API's JSON feed; when that is empty (the
  feed returned nothing for Oct 22 - Dec 7 2026 and for 57 games in
  2024-25) it is read from the NHL's HTML TOI shift reports instead;
* goalies: the box score's ``starter`` flag (the goalie with the most ice
  time stands in when a payload carries no flag for a team);
* everyone: the box score line (goals, assists, points, shots, power play
  goals, PIM for skaters; shots against, saves, goals against for goalies).
  This is the per-game history SmartScoreML copies into its training
  ledger, so SmartScore is the only place that reads game results from the
  NHL.

It runs from the morning Backfill step and looks back
:data:`LOOKBACK_DAYS` days, skipping games already stored with their lines,
so a game whose shift chart is missing from both sources is tried again
every morning for two weeks. Every failure is
logged and swallowed: lineups must never block the scored backfill.
"""

import datetime
from typing import Dict, Iterable, List, Optional, Set

import requests
from aws_lambda_powertools import Logger
from bs4 import BeautifulSoup
from smartscore_info_client.utility import exponential_backoff_request

from config import ENV, SUPABASE_ADMIN_CLIENT
from shift_lineups import reconstruct_game

logger = Logger()

ACTUAL_LINEUPS_TABLE = f"Lineups-Actual-{ENV}"

BOXSCORE_URL = "https://api-web.nhle.com/v1/gamecenter/{game_id}/boxscore"
SHIFTCHARTS_URL = "https://api.nhle.com/stats/rest/en/shiftcharts?cayenneExp=gameId={game_id}"
#: The TOI shift report: TH = home team, TV = visitors.
HTML_SHIFTS_URL = "https://www.nhl.com/scores/htmlreports/{season}/T{side}{number}.HTM"
HTML_TIMEOUT = 20
#: Shift # / Per / Start / End / Duration / Event.
HTML_SHIFT_CELLS = 6

#: Completed-game states (the score feed's gameState).
TERMINAL_GAME_STATES = {"FINAL", "OFF"}
#: Regular season and playoffs only.
GAME_TYPES = {2, 3}
#: How many days back each run re-checks for games still missing a lineup.
#: Each day costs one score feed request; complete games are skipped.
LOOKBACK_DAYS = 14

UPSERT_BATCH = 500
PAGE_SIZE = 1000


def _toi_minutes(toi) -> Optional[float]:
    if isinstance(toi, str) and ":" in toi:
        minutes, seconds = toi.split(":")[:2]
        return int(minutes) + int(seconds) / 60
    return None if toi in (None, "") else float(toi)


def fetch_boxscore(game_id) -> Dict:
    return exponential_backoff_request(BOXSCORE_URL.format(game_id=game_id)) or {}


def fetch_shiftcharts(game_id) -> List[Dict]:
    payload = exponential_backoff_request(SHIFTCHARTS_URL.format(game_id=game_id)) or {}
    return payload.get("data") or []


def _html_period(text: str) -> Optional[int]:
    text = text.strip().upper()
    if text.isdigit():
        return int(text)
    return 4 if text == "OT" else None


def parse_html_shifts(html: str, team_id, sweaters: Dict[int, int]) -> List[Dict]:
    """One team's TOI shift report -> shift chart records.

    Each player block opens with a ``playerHeading`` cell (``"19 MACEWEN,
    ZACK"``) and lists shifts as Shift # / Per / Start / End / Duration /
    Event, with times as ``"elapsed / remaining"``. Players are matched to
    ids by sweater number; an unknown number is dropped."""
    shifts = []
    player_id = None
    for row in BeautifulSoup(html, "html.parser").find_all("tr"):
        cells = row.find_all("td", recursive=False)
        if len(cells) == 1 and "playerHeading" in (cells[0].get("class") or []):
            number = cells[0].get_text(" ", strip=True).split(" ", 1)[0]
            player_id = sweaters.get(int(number)) if number.isdigit() else None
            continue
        if player_id is None or len(cells) != HTML_SHIFT_CELLS:
            continue
        texts = [cell.get_text(" ", strip=True) for cell in cells]
        period = _html_period(texts[1])
        if not texts[0].isdigit() or period is None:
            continue
        shifts.append(
            {
                "playerId": player_id,
                "teamId": team_id,
                "period": period,
                "startTime": texts[2].split("/")[0].strip(),
                "endTime": texts[3].split("/")[0].strip(),
            }
        )
    return shifts


def fetch_html_shifts(game_id, boxscore: Dict) -> List[Dict]:
    """Both teams' shifts from the HTML TOI reports. Empty on any failure."""
    game = str(game_id)
    season = f"{game[:4]}{int(game[:4]) + 1}"
    stats = boxscore.get("playerByGameStats") or {}
    shifts = []
    for side, code in (("homeTeam", "H"), ("awayTeam", "V")):
        team = boxscore.get(side) or {}
        sweaters = {
            int(p["sweaterNumber"]): int(p["playerId"])
            for group in ("forwards", "defense", "goalies")
            for p in (stats.get(side) or {}).get(group) or []
            if p.get("sweaterNumber") is not None and p.get("playerId")
        }
        url = HTML_SHIFTS_URL.format(season=season, side=code, number=game[4:])
        try:
            response = requests.get(url, timeout=HTML_TIMEOUT)
            response.raise_for_status()
        except requests.RequestException as exc:
            logger.warning(f"Actual lineups: HTML shift report {url} failed: {exc}")
            return []
        shifts.extend(parse_html_shifts(response.text, team.get("id") or side, sweaters))
    return shifts


def fetch_shifts(game_id, boxscore: Dict) -> List[Dict]:
    """The JSON shift chart, or the HTML reports when the feed is empty.

    The feed has served another game's shifts mixed in (2025020565 carried
    four teams), which breaks the line clustering, so shifts of clubs not
    in the box score are dropped first. If either club is left with no
    shifts, the HTML reports are used instead."""
    teams = {(boxscore.get(side) or {}).get("id") for side in ("homeTeam", "awayTeam")} - {None}
    shifts = fetch_shiftcharts(game_id)
    if len(teams) == 2:  # noqa: PLR2004 - home and away
        shifts = [shift for shift in shifts if shift.get("teamId") in teams]
        if {shift.get("teamId") for shift in shifts} != teams:
            # a club with no shifts left means the feed is wrong for this
            # game; the HTML reports are matched by sweater number instead
            shifts = []
    return shifts or fetch_html_shifts(game_id, boxscore)


def _boxscore_players(boxscore: Dict) -> List[Dict]:
    """Flatten the box score into one record per player who dressed."""
    players = []
    stats = boxscore.get("playerByGameStats") or {}
    for side in ("homeTeam", "awayTeam"):
        team = boxscore.get(side) or {}
        other = boxscore.get("awayTeam" if side == "homeTeam" else "homeTeam") or {}
        for group in ("forwards", "defense", "goalies"):
            for player in (stats.get(side) or {}).get(group) or []:
                if not player.get("playerId"):
                    continue
                players.append(
                    {
                        "player_id": int(player["playerId"]),
                        "name": (player.get("name") or {}).get("default"),
                        "team_abbrev": team.get("abbrev"),
                        "opponent_abbrev": other.get("abbrev"),
                        "position": player.get("position"),
                        "toi_min": _toi_minutes(player.get("toi")),
                        "starter": player.get("starter") if group == "goalies" else None,
                        **_stat_line(player, group == "goalies"),
                    }
                )
    return players


#: Box score field -> column, per player type. Fields a player type does
#: not have stay NULL.
SKATER_STATS = {
    "goals": "goals",
    "assists": "assists",
    "points": "points",
    "sog": "shots",
    "powerPlayGoals": "power_play_goals",
    "pim": "pim",
}
GOALIE_STATS = {"shotsAgainst": "shots_against", "saves": "saves", "goalsAgainst": "goals_against"}
#: The goalie of record's decision: W, L or O (an overtime or shootout loss),
#: NULL for a goalie without one. SmartScoreML rebuilds the actual starter's
#: season record (W-L-OTL) from it.
DECISIONS = ("W", "L", "O")
STAT_COLUMNS = tuple(SKATER_STATS.values()) + tuple(GOALIE_STATS.values()) + ("decision",)


def _int_or_none(value) -> Optional[int]:
    try:
        return None if value in (None, "") else int(value)
    except (TypeError, ValueError):
        return None


def _stat_line(player: Dict, is_goalie: bool) -> Dict[str, Optional[int]]:
    """The player's box score counts. A skater's missing count is 0 (the
    feed omits zeros on some payloads); a goalie's skater columns stay NULL
    and the other way round."""
    line = dict.fromkeys(STAT_COLUMNS)
    if is_goalie:
        for field, column in GOALIE_STATS.items():
            line[column] = _int_or_none(player.get(field))
        line["goals"] = _int_or_none(player.get("goals"))
        line["assists"] = _int_or_none(player.get("assists"))
        line["pim"] = _int_or_none(player.get("pim"))
        decision = player.get("decision")
        line["decision"] = decision if decision in DECISIONS else None
    else:
        for field, column in SKATER_STATS.items():
            line[column] = _int_or_none(player.get(field)) or 0
    return line


def _goalie_starts(goalies: List[Dict]) -> Dict[int, bool]:
    """player_id -> started, per team: the flag when present, else most TOI."""
    by_team: Dict[str, List[Dict]] = {}
    for goalie in goalies:
        by_team.setdefault(goalie["team_abbrev"], []).append(goalie)
    started = {}
    for team_goalies in by_team.values():
        if any(g.get("starter") is not None for g in team_goalies):
            started.update({g["player_id"]: bool(g.get("starter")) for g in team_goalies})
        else:
            top = max(team_goalies, key=lambda g: g.get("toi_min") or 0.0)
            started.update({g["player_id"]: g is top for g in team_goalies})
    return started


def build_rows(date: str, game_id: int, boxscore: Dict, shifts: List[Dict]) -> List[Dict]:
    """One row per player who dressed. Skaters get their reconstructed unit
    (NULLs when the shift chart is empty); goalies get ``started``."""
    players = _boxscore_players(boxscore)
    positions = {p["player_id"]: p["position"] for p in players}
    assignments = reconstruct_game(shifts, positions) if shifts else {}
    starts = _goalie_starts([p for p in players if p["position"] == "G"])
    rows = []
    for player in players:
        is_goalie = player["position"] == "G"
        unit = {} if is_goalie else assignments.get(player["player_id"], {})
        rows.append(
            {
                "date": date,
                "game_id": int(game_id),
                "player_id": player["player_id"],
                "name": player["name"],
                "team_abbrev": player["team_abbrev"],
                "opponent_abbrev": player["opponent_abbrev"],
                "position": player["position"],
                "lineup_unit": unit.get("lineup_unit"),
                "lineup_position_group": "G" if is_goalie else unit.get("lineup_position_group"),
                "pp_unit": unit.get("pp_unit"),
                "lineup_status": "ACTUAL" if (is_goalie or unit) else None,
                "started": starts.get(player["player_id"]) if is_goalie else None,
                "toi_min": player["toi_min"],
                **{column: player[column] for column in STAT_COLUMNS},
            }
        )
    return rows


def _game_ids(dates: List[str], first_line_stats: bool) -> Set[int]:
    """Game ids with a matching row on ``dates``, paged: PostgREST returns at
    most 1,000 rows a request, and a two-week window holds more than that."""
    games, offset = set(), 0
    while True:
        query = SUPABASE_ADMIN_CLIENT.table(ACTUAL_LINEUPS_TABLE).select("game_id").in_("date", dates)
        if first_line_stats:
            query = query.eq("lineup_unit", "F1").not_.is_("goals", "null")
        else:
            query = query.eq("position", "G").not_.is_("decision", "null")
        page = query.order("game_id").order("player_id").range(offset, offset + PAGE_SIZE - 1).execute().data or []
        games.update(int(row["game_id"]) for row in page)
        if len(page) < PAGE_SIZE:
            return games
        offset += PAGE_SIZE


def stored_game_ids(dates: Iterable[str]) -> Set[int]:
    """Games that are fully stored: a first-line skater with a stat line and
    a goalie with a decision. A game stored before those columns existed is
    fetched once more."""
    dates = list(dates)
    if not dates:
        return set()
    return _game_ids(dates, first_line_stats=True) & _game_ids(dates, first_line_stats=False)


def upsert_rows(rows: List[Dict]) -> int:
    for start in range(0, len(rows), UPSERT_BATCH):
        SUPABASE_ADMIN_CLIENT.table(ACTUAL_LINEUPS_TABLE).upsert(
            rows[start : start + UPSERT_BATCH], on_conflict="game_id,player_id"
        ).execute()
    return len(rows)


def completed_games(nhl_client, date: str) -> List[int]:
    data = nhl_client.get_score(date) or {}
    return [
        int(game["id"])
        for game in data.get("games") or []
        if game.get("id")
        and game.get("gameType") in GAME_TYPES
        and str(game.get("gameState", "")).upper() in TERMINAL_GAME_STATES
    ]


def record_actual_lineups(nhl_client, yesterday: str, lookback_days: int = LOOKBACK_DAYS) -> Dict[str, int]:
    """Store the actual lineups for every completed game in the lookback
    window that is not stored yet. Never raises."""
    summary = {"games": 0, "rows": 0, "no_shifts": 0, "failed": 0}
    try:
        end = datetime.date.fromisoformat(yesterday)
        dates = [(end - datetime.timedelta(days=offset)).isoformat() for offset in range(lookback_days)]
        done = stored_game_ids(dates)
    except Exception as exc:  # noqa: BLE001 - see module docstring
        logger.warning(f"Actual lineups: could not read {ACTUAL_LINEUPS_TABLE}: {exc}")
        return summary

    for date in sorted(dates):
        try:
            game_ids = [g for g in completed_games(nhl_client, date) if g not in done]
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"Actual lineups: score feed failed for {date}: {exc}")
            summary["failed"] += 1
            continue
        for game_id in game_ids:
            try:
                boxscore = fetch_boxscore(game_id)
                rows = build_rows(date, game_id, boxscore, fetch_shifts(game_id, boxscore))
                if not rows:
                    continue
                if not any(row["lineup_unit"] for row in rows):
                    # Neither shift source had the game. Goalie starters
                    # still land; the skater units are retried each
                    # morning while the date is in the window.
                    summary["no_shifts"] += 1
                summary["rows"] += upsert_rows(rows)
                summary["games"] += 1
            except Exception as exc:  # noqa: BLE001
                logger.warning(f"Actual lineups: game {game_id} on {date} failed: {exc}")
                summary["failed"] += 1

    logger.info(f"Actual lineups: {summary}")
    return summary
