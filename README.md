# SmartScore

SmartScore picks the NHL players most likely to score each day, for the Tims Hockey Challenge. You can find more about it on the [website](https://smartscore.nathanprobert.ca/help).

**How it fits together.** AWS gathers each day's players and publishes them to Supabase. A GitHub Actions job in [SmartScoreML](https://github.com/nathan-probert/SmartScoreML) then adds the ML score. The website ([SmartScore-UI](https://github.com/nathan-probert/SmartScore-UI), on Netlify) reads straight from Supabase. All training history lives as files in one Supabase Storage bucket, `ml-artifacts`, and new models are trained locally.

- [System map](#system-map)
- [A day in the system](#a-day-in-the-system)
- [Supabase tables](#supabase-tables)
- [Storage and training data](#storage-and-training-data)
- [The ML switch](#the-ml-switch)
- [Repos and where they run](#repos-and-where-they-run)
- [Secrets and settings](#secrets-and-settings)
- [Pipeline details](#pipeline-details)
- [Running and deploying](#running-and-deploying)

## System map

```mermaid
flowchart LR
  subgraph SRC[Outside sources]
    NHL[NHL API<br/>rosters, stats, results]
    RW[RotoWire<br/>injuries, goalies, lines]
    TIMS[Tims helper site<br/>the 3 pick groups]
  end

  subgraph AWS[AWS - this repo]
    EB[EventBridge timers<br/>4 AM run, lineup watcher every 15 min,<br/>live games every 10 min,<br/>plus a run after each game start]
    WATCH[LineupWatch<br/>NHL.com lines posted?<br/>refresh, then lock picks]
    LIVE[LiveGames<br/>scores + goal scorers<br/>while games are on]
    PIPE["PlayerProcessingPipeline<br/>1 Backfill yesterday*<br/>2 Teams, players, schedule<br/>3 Injuries, goalies, lineups<br/>4 Tims groups<br/>5 Save snapshots<br/>6 Update history*<br/>7 Publish today's list<br/>8 Kick the ML job<br/>(* first run of the day)"]
    NOTIFY[NotifyUsers<br/>20 min after the lock]
  end

  subgraph SB[Supabase]
    PG[("Postgres tables<br/>Picks, Historic-Picks, Metrics,<br/>Pick-Results, Schedule, Live-Games, Lineup-Status, Player-Snapshots,<br/>Working-*, Lineups-Actual,<br/>ML-Daily-Features, user_preferences")]
    ST[("Storage: ml-artifacts<br/>ml/ledger/ training history<br/>predict/ml/ trained models<br/>ml/runs/ training run logs<br/>nhl/dumps/ raw NHL dumps")]
  end

  subgraph GHA[GitHub Actions]
    ML["SmartScoreML: ml-picks on every kick<br/>first kick of the day: ledger step,<br/>then features step, then picks"]
  end

  WEB[Website on Netlify<br/>SmartScore-UI]
  MAIL[Brevo email<br/>to opted-in users]
  DEV[Your computer<br/>train_export.py, then<br/>deploy_artifact.py]

  NHL --> PIPE
  RW --> PIPE
  TIMS --> PIPE
  EB -->|starts| PIPE
  EB -->|ticks| WATCH
  EB -->|ticks| LIVE
  NHL --> LIVE
  LIVE -->|writes Live-Games| PG
  WATCH -->|starts| PIPE
  WATCH -->|writes Lineup-Status| PG
  WATCH -->|"schedules at lock"| NOTIFY
  PIPE -->|writes| PG
  PIPE -->|"kick (repository_dispatch)"| ML
  PG -->|"Lineups-Actual: box scores + lineups"| ML
  ML <-->|"ledger"| ST
  ML <-->|"reads snapshots + features, writes ML score"| PG
  ST -->|"model"| ML
  PG -->|reads| WEB
  PG -->|"picks + opt-ins"| NOTIFY
  NOTIFY -->|sends| MAIL
  DEV -->|"deploy_artifact.py uploads model"| ST
  ST -->|"pulls ledger"| DEV
```

The pipeline runs at 4 AM ET, whenever the lineup watcher sees new NHL.com lines, and again a few minutes after each game start to refresh the Tims groups. Every run ends by kicking the ML job, so the ML score is refreshed after each update. The day's picks are locked (saved to Historic-Picks and emailed) once the lines are in.

## A day in the system

Times are Eastern in winter. The AWS timers are set in UTC, so each one lands an hour later on the clock in summer.

| Time (ET) | What happens |
|---|---|
| 4:00 AM | **First pipeline run.** Marks who scored yesterday, saves yesterday's box score lines, real lineups and starting goalies to `Lineups-Actual`, grades Historic-Picks and updates Metrics, then builds today's list and kicks the ML job. |
| Right after | **Ledger and features** (SmartScoreML). The 4 AM kick is the first of the day, so the picks job finds no features for today. It first copies the last 7 days of `Lineups-Actual` and the `Player-Snapshots` inputs into the training ledger, rebuilds each actual starting goalie's season-to-date line from the goalie box scores, and publishes today's ML-Daily-Features, then scores the picks. No NHL calls. `nightly.yml` runs the same two steps by hand, for backfills. |
| 10 AM to first puck drop, every 15 min | **Lineup watcher** (`LineupWatch`). Checks the NHL.com projections article, which usually goes up between 2 and 4 PM, against today's schedule. When it covers more games, it starts a pipeline run so the site's picks use the new lines. Each tick also rewrites `Lineup-Status`, which the site shows as a small "Lineups 6/8" note. |
| Lock | **Picks lock** once the article covers every game, or 30 to 45 min before the first puck drop at the latest (then the picks use whatever lines exist, plus the ML last-game fallback). The watcher starts one more pipeline run, whose ML kick is `final`, and schedules the email. Its state lives in the SSM parameter `/smartscore/{ENV}/lineup_watch`. |
| Lock + 20 min | **Email.** NotifyUsers sends the locked picks to everyone who opted in (a one-off `SendPicksEmailAt_*` rule). |
| 5 min after each game start | **Game-start run.** Refreshes the Tims groups as games lock (the last one clears them), kicks ML. These rules are created each morning by the first run. |
| After each run | **ML picks job.** Reads Player-Snapshots and features, loads the newest model and writes the ML score into Picks. Only a `final` run (one that started after the lock) writes today's top 3 into Historic-Picks, once per date. The same run records the model's, hgpg's and gpg's #1 per group in `Pick-Results`; every run then grades past days there and writes the live accuracy report to the run summary. If the slate has no features yet, it runs the ledger and features steps first. |
| Noon to 3 AM ET, every 10 min | **Live games** (`LiveGames`). While a game on the slate is in progress, reads the NHL score feed once and rewrites `Live-Games` with each game's score, clock and goal scorers. Ticks with nothing in progress skip the NHL call. |
| All day | **Website.** Reads Picks, Historic-Picks, Metrics, Schedule, Live-Games and Lineup-Status straight from Supabase. There's no API server in between. Visitors' locked picks live in their browser (localStorage) and are matched against Live-Games. |

## Supabase tables

Every live table has a `-prod` and a `-dev` copy, chosen by the `ENV` setting. The migrations that create them are in [`supabase/migrations`](supabase/migrations) and run on each deploy (see [Database migrations](#database-migrations)).

| Table | What it holds | Written by | Read by |
|---|---|---|---|
| `Picks` | Today's players with their Tims group and ML score (`stat`). `legacy_stat` is from the retired weighted model and is no longer filled. | Pipeline (Publish step); ML picks job fills `stat` | Website, email, ML job |
| `Historic-Picks` | The top 3 picks for each of the last ~8 days, and whether they scored | ML picks job (today's top 3); pipeline first run grades past days | Website |
| `Metrics` | Pick accuracy, overall and per season | Pipeline (first run) | Website |
| `Pick-Results` | Live accuracy record, kept forever: each day's locked #1 pick per Tims group for the model, plus what hgpg and gpg would have picked from the same slate, and whether each scored | ML picks job (the `final` run writes; the first kick of the day grades from `Player-Snapshots`) | `ml/live_accuracy.py` report in each ML picks run's summary |
| `Schedule` | Today's games and teams | Pipeline (Teams step) | Website, LiveGames |
| `Live-Games` | One row per game on the current slate: state, period/clock, score and every goal's scorer id | LiveGames (every 10 min while games are on) | Website (locked picks) |
| `Lineup-Status` | One row for today: how many slate games the NHL.com lineups article covers, which teams, and when the picks locked | LineupWatch (every 15 min) | Website (lineup indicator) |
| `Player-Snapshots` | One row per player per day: stats, injury, projected lineup, opposing goalie, scored or not | Pipeline (Save snapshots; Backfill marks `scored`) | ML picks job (today's rows) |
| `Working-Players` / `-Teams` / `-Goalies` | Scratch copy of the day's data so later runs don't refetch it | Pipeline | Pipeline |
| `Lineups-Actual` | One row per player per completed game: real forward line, D pair, PP unit and starting goalie (from NHL shift charts, or the HTML TOI shift reports when the JSON feed is empty), plus the box score line (goals, assists, points, shots, PP goals, PIM; shots against, saves, goals against and the W/L/O decision for goalies) | Pipeline (morning Backfill, re-checks the last 14 days for games still missing lines). Holds every game from 2021-22 on: past seasons were filled once by `smartscore/scripts/backfill_actual_lineups.py` from the season dumps | ML ledger job (copies into the training ledger) |
| `ML-Daily-Features` (prod only) | Model-ready features for each player on the slate | ML features job | ML picks job |
| `user_preferences` | Whether a signed-in user wants the email | Website (account page) | NotifyUsers, with Supabase Auth emails |

The backtrack tables (`Player-Snapshots-backtrack`, `Team-Stats-backtrack`, `Goalie-Snapshots-backtrack`, raw markers) were dropped in Nov 2026. That history now lives only in the Storage ledger. MongoDB and `smartscore-api` are retired.

## Storage and training data

**Training history is the ledger:** one gzipped SQLite file per season in `ml-artifacts/ml/ledger/`. It holds player snapshots with per-game box score columns, team stats, goalie snapshots, raw game markers and starting goalies (with each goalie's box score line) back to 2013. Training and backtests only use what really happened: the actual lineups and the goalie who actually started, whose season-to-date line the ledger step rebuilds each morning. The morning snapshot's inputs, including the projected lineup and goalie, are kept in the ledger as a record, and only the live model scores projections. The morning ledger step pulls it, copies the last week of `Lineups-Actual` in, and pushes back the season files that changed. SmartScore is the only place that reads game results from the NHL. To work with it locally, run `uv run python ml/ml_ledger.py pull` in SmartScoreML.

**Models.** Training never runs in the cloud, and it never uploads. Run `ml/train_export.py` locally in SmartScoreML. It trains on the ledger, saves the run under `data/runs/`, and flags whether the candidate passes the check against the live model (a date-ordered backtest with the site's pick rule). Deploying is a separate step you choose: `ml/deploy_artifact.py <artifact>` uploads `artifact_<date>_<seed>.joblib` to `ml-artifacts/predict/ml/` and the run log to `ml-artifacts/ml/runs/`, and refuses a candidate that failed or skipped the check unless you pass `--force`. Each picks run loads the newest model there and warns if it's more than 7 days old.

**Raw NHL dumps.** One `.sql.gz` per season from 2013, about 150 MB in total. They're the source for rebuilding history or adding a new stat without scraping the NHL again. All 13 seasons (2013-14 to 2025-26) are in `ml-artifacts/nhl/dumps/` (SmartScoreML's `ml/dump_store.py --pull`, then `--load`). Nothing is kept in git. To rerun `backfill_actual_lineups.py --seasons`, pull them first and pass `--dump-dir`.

**Lineups.** Projected lineups (forward line, D pair, PP unit) and the projected opposing goalie are saved on `Player-Snapshots` each run. Actual lineups come from NHL shift charts each morning into `Lineups-Actual`, and the morning ledger step copies them into the ledger for training. Seasons from 2021-22 on were backfilled once with `smartscore/scripts/backfill_actual_lineups.py` (dumps first, the NHL only for gaps) and copied in with `ledger_job.py --since`, so training and backtests use real lineups and real starting goalies, never projected ones. Starting goalies for 2013-14 to 2020-21 were filled once from the dumps' game logs (SmartScoreML's `ml/backfill_goalie_starts.py`), so nearly every training row has its actual starter. The live model doesn't use lineups yet. That needs a retrain that beats today's model.

## The ML switch

Each kick goes to SmartScoreML (`GITHUB_REPO: "SmartScoreML"` on the `MLPicksKick` Lambda). Its repo variable `ML_PICKS_ACTIVE` is the on/off switch: the kicked ML job only runs while it is `true`. A manual "Run workflow" always runs, whatever the variable says. The old ML copy in this repo was removed in Dec 2026 after the cutover; it is in git history if ever needed.

## Repos and where they run

| Repo | Runs on | What it does |
|---|---|---|
| SmartScore (this repo) | AWS Lambdas, Step Functions and EventBridge, deployed by GitHub Actions | The daily pipeline, emails, the ML kick and database migrations. Also keeps the Rust weighted model and its GPU weight search in [`research/weighted_model/`](research/weighted_model/README.md), not run in prod. |
| [SmartScoreML](https://github.com/nathan-probert/SmartScoreML) | GitHub Actions | All live ML: `ml-picks.yml` (on each kick; the first of the day also runs the ledger and features steps), `nightly.yml` (the same two steps, manual only, for backfills), ledger tools, the training script, tests. |
| [SmartScore-UI](https://github.com/nathan-probert/SmartScore-UI) | Netlify (Next.js) | The website and account page. Talks to Supabase directly. |
| [smartscore-info-client](https://github.com/nathan-probert/smartscore-info-client) | Python package | NHL API client used by this repo. |
| smartscore-api | Archived | Old Cloudflare Worker + MongoDB, replaced by Supabase. |

## Secrets and settings

**This repo (deploys to AWS).** The deploy workflow expects these repository secrets:

| Secret | What it is |
|---|---|
| `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `AWS_ACCOUNT_ID` | Lets the deploy workflow update AWS |
| `SUPABASE_URL` | The Supabase project URL |
| `SUPABASE_API_KEY` | The publishable (anon) key |
| `SUPABASE_SERVICE_ROLE_KEY` | The secret (service role) key, for server-side writes |
| `SUPABASE_DB_URL` | Postgres connection string, used to apply the migrations |
| `MLPICKS_DISPATCH_TOKEN` | GitHub token the ML kick uses. It must be able to dispatch to SmartScoreML. |
| `BREVO_SMTP_LOGIN`, `BREVO_SMTP_KEY`, `BREVO_FROM_EMAIL` | Sending the email through Brevo |
| `FEATURE_SEND_EMAILS` | Turns sending emails on or off (see [Feature flags](#feature-flags)) |
| `POSTHOG_FEATURE_FLAG_KEY`, `POSTHOG_PERSONAL_API_KEY`, `POSTHOG_PROJECT_ID` | PostHog feature flags |

The three `SUPABASE_*` keys are passed into every Lambda.

**SmartScoreML:** `SUPABASE_URL`, `SUPABASE_API_KEY`, `SUPABASE_SERVICE_ROLE_KEY`, optional `ML_STORAGE_BUCKET` (defaults to `ml-artifacts`), and the repo variable `ML_PICKS_ACTIVE`.

**Netlify:** `NEXT_PUBLIC_SUPABASE_URL`, `NEXT_PUBLIC_SUPABASE_API_KEY` (publishable key only), `NEXT_PUBLIC_POSTHOG_KEY`, `NEXT_PUBLIC_POSTHOG_HOST`. Never put the service role key in the website.

### Feature flags

Feature flags are environment variables read at runtime.

- `FEATURE_SEND_EMAILS` controls whether SmartScore sends user notification emails.
  - `true`, `1`, `yes`, `on` => enabled
  - `false`, `0`, `no`, `off` (or unset if changed in code defaults) => disabled

```bash
FEATURE_SEND_EMAILS=false
```

## Pipeline details

### Run types

The `first_run` at 4:00 AM ET and every later `normal_run` (each lineup-watcher run and each game-start run) re-fetch injuries, goalies and lineups, then archive to `Player-Snapshots` and publish to `Picks`. The game-start runs are created by `schedule_run` in `smartscore/utility.py` as `TriggerStateMachineAt_*` rules, 5 minutes after each distinct start time; the last one of the day is the `last_run`.

```
first_run  -> Backfill -> GetPlayers -> EnsureFirstRunStatus -> GetInjuries -> GetGoalies -> GetLineups -> GetTims -> SaveToDb -> UpdateHistory -> PublishToDb -> KickMLPicks
normal_run -> LoadWorkingSet -> GetInjuries -> GetGoalies -> GetLineups -> GetTims -> SaveToDb -> PublishToDb -> KickMLPicks   # skips UpdateHistory
last_run   -> LoadWorkingSet -> PublishToDb -> KickMLPicks   # every game has started; tims cleared, no enrichment reads
```

`EnsureFirstRunStatus` restores the `status` the `GetPlayers` sub-machine does not carry, so `CheckSaveHistory` can tell the three branches apart. `SaveToDb` upserts on `(date, player_id)`, so later runs refresh the same archive rows in place. A re-run for the same date is idempotent: `PublishToDb` rewrites the day's `Picks` rows (delete scoped to that date), and the history write is a no-op once the date exists. A failed lineup, injury or goalie fetch keeps the previous values in both `Picks` and `Player-Snapshots` instead of overwriting them with UNKNOWN/HEALTHY/nulls.

`last_run` goes straight to `PublishToDb` after `LoadWorkingSet`, skipping enrichment. Every game has started by then, the picks API is locked, and a `GetTims` read can only fail (the 30s Lambda timeout hits before its locked-picks fallback can run). So the publish clears the tims groups (all 0) itself, and the website shows its "All games have started today" state. Skipping GetGoalies is safe for the published `Picks` rows, because `save_to_db` carries the prior `opp_goalie_*` values forward when the payload has no goalie data.

### Data sources

- Injuries: `https://www.rotowire.com/hockey/tables/injury-report.php?team=ALL&pos=ALL` (JSON, no auth)
- Starting goalies: `https://www.rotowire.com/hockey/tables/projected-goalies.php?date=YYYY-MM-DD` (JSON, no auth, `Confirmed / Expected / Unknown`)
- Goalie + skater stats: official NHL API `api-web.nhle.com` (`goalie-stats-leaders/current`, `player/{id}/landing`, `player/{id}/game-log/now`, `club-stats/{team}/now`, `gamecenter/{gameId}/boxscore` with `starter=true` for backfill). `club-stats/{team}/now` is **current season only** and returns no goalies until the team plays a regular-season game, so `opp_goalie_*` stats are legitimately null in preseason. A goalie with no games this season has no current-season stats, and prior-season numbers are deliberately not backfilled.
- Opposing goalie: recorded per skater as `opp_goalie_*` fields (name, team, status, GAA, save %, record) by `handle_get_goalies`, between `GetInjuries` and `GetTims`.
- Actual lineups and per-game box score lines: NHL shift charts (the `api.nhle.com/stats/rest/en/shiftcharts` JSON feed, falling back to the `nhl.com/scores/htmlreports/<season>/TH|TV<game>.HTM` TOI shift reports when the feed is empty, as it was for Oct 22 to Dec 7, 2026) and box scores, read by `smartscore/actual_lineups.py` during the morning Backfill. This is the only place game results are read from the NHL; SmartScoreML copies them from `Lineups-Actual` into its ledger.
- Tims groups: `api.hockeychallengehelper.com`.

> If the RotoWire tables endpoints ever change or break (undocumented, embedded via `loadTableRW` in `starting-goalies.php` / `injury-report.php`), use [DailyFaceoff](https://www.dailyfaceoff.com/starting-goalies/) as the fallback for both starting goalies (`Confirmed / Likely` + timestamp + source, server-rendered HTML, scrapable with BeautifulSoup) and injuries ([line combos / injury list](https://www.dailyfaceoff.com/teams/)). RotoWire team codes differ from the NHL API (`MON` vs `MTL`, `LAS` vs `VGK`), so keep the map in sync. Its `/_next/data/.../line-combinations.json` endpoint referenced in older notes now returns 404.

### Projected lineups

`smartscore/nhl_lineups.py` retrieves line combinations from two sources, and `handle_get_lineups` merges them into the player list. Both sources are parsed deterministically, with no LLM extraction.

- **Forward lines, defence pairs, goalies, scratches, injuries:** the NHL.com daily projections article (`https://www.nhl.com/news/nhl-lineup-projections-2026-27-season`). The lineups ship inside a JSON-LD `NewsArticle` block, so this reads the `articleBody` JSON field rather than scraping HTML. Units are identified by group size and labelled positionally: `F1`-`F4` (trios), `D1`-`D3` (pairs), `G1`/`G2`. `articleBody` is one flat markdown blob where each game header is appended to the end of the preceding paragraph, so it must be segmented by regex match position. Splitting on newlines silently corrupts the result.
- **Power play units, goalie designation, injuries:** the lineup section of `https://www.rotowire.com/hockey/nhl-lineups.php` (BeautifulSoup over the stable `lineup__*` class names). RotoWire does not publish forward lines publicly, so this complements the NHL.com article, which omits PP units.

`handle_get_lineups` writes four columns on `Picks` and `Player-Snapshots`:

| Field | Meaning |
|---|---|
| `lineup_unit` | Projected forward line (`F1`-`F4`) or defence pair (`D1`-`D3`) |
| `lineup_position_group` | `F` / `D` / `G`, whichever unit the player sits in |
| `pp_unit` | `POWER PLAY #1` / `POWER PLAY #2`, or null |
| `lineup_status` | `PROJECTED` when a unit matched, else `UNKNOWN` |

`lineup_status` is deliberately `UNKNOWN` rather than absent on a miss, so an empty or failed fetch is distinguishable from a genuine non-match. Filter on `PROJECTED` rather than treating null as "not in the lineup". Goalie designations stay off skater rows; the projected opposing starter is on `opp_goalie_*`.

Notes on the parsers:

- `_log_structure` logs how many teams matched the expected 4F/6D/2G shape on every fetch and warns per team on deviations, so a partial parse is visible instead of silent. Expect occasional "0 goalies" warnings: the article genuinely omits goalies for some teams.
- `merge_lineup_data` logs the match rate and warns below full coverage. It also warns when the article lists one player on two lines at once (seen live with Elias Pettersson on both F1 and F2). The name-keyed lookup can only keep one, so this says so rather than looking like a clean parse.
- **The article double-encodes some characters.** `Ryan O’Reilly` arrives as UTF-8 bytes read back as latin-1, which transliterates to `OaReilly` and can never match. `_repair_mojibake` undoes this before transliteration; keep it ahead of `unidecode` in any name handling.
- These are **projected** lineups, published in the morning and not confirmed. `opp_goalie_*` continues to come from the RotoWire goalies table, which carries `Confirmed / Expected`.
- Joins use `normalize_player_name` (folds hyphens, apostrophes, accents and mojibake) because the existing joins match on name, not id.
- Neither source publishes an archive; only the current slate is available. That's why actual lineups are rebuilt from shift charts instead.

### The Player-Snapshots archive

`Player-Snapshots` is the per-player daily record, written by the `SaveToDb` step (`handle_save_players` → `save_player_snapshots` in `smartscore/player_archive.py`). It replaced MongoDB and the `smartscore-api` worker. Training reads the Storage ledger instead, which is built from `Lineups-Actual`.

| Field | Meaning |
|---|---|
| `date`, `player_id` | Composite **primary key**. `player_id` is the NHL id, deliberately *not* the positional `id` the Picks writers assign (`player["id"] = i + 1`), which is a per-request ordinal. |
| `scored` | Nullable `INTEGER`: null = game not graded yet, `0` = no goal, `1` = goal. This is the training label, and the same triple as `Historic-Picks."Scored"`. |
| `lineup_*`, `pp_unit` | As above |
| `home`, `hppg`, `otshga` | Dropped from `Picks` because the website does not show them, but they are training features, so this table keeps them. |

Every write is an upsert on `(date, player_id)`, so re-running the pipeline for a date refreshes that date's rows in place and `get_players_for_date` returns exactly one row per player. Some caveats:

- **`save_player_snapshots` deliberately omits `scored`.** PostgREST's merge-duplicates resolution builds `DO UPDATE SET` from the union of keys in the batch, so including it would reset the column to null on every re-upload and throw away the result of `backfill_scored`. A new row starts null, and `backfill_scored` fills it in once the game is final.
- **The postponed-game delete matches `team_name`, not the abbreviation.** `team_abbr` is stripped from the pipeline payload (`TEAM_MERGE_EXCLUDED_FIELDS`), and the NHL score feed reports only abbreviations, so `backfill_dates` translates them through that date's schedule (`resolve_team_names`) before deleting.
- **Access is service-role only.** `Player-Snapshots`, `Lineups-Actual` and `Pick-Results` have RLS enabled with no policies, and are written with `SUPABASE_ADMIN_CLIENT`. The publishable key the website holds reads nothing from them. The `Picks` and `Historic-Picks` tables predate this and still have no RLS.
- **The weighted-average (Rust) predictor no longer runs.** It was removed from the state machine in Dec 2026. `stat` comes only from the ML job, `choose_picks` skips rows with no `stat`, and new `Picks` rows leave `legacy_stat` null. The crate, its weight search, and the list of stats it used live in [`research/weighted_model/`](research/weighted_model/README.md).

## Running and deploying

Install everything:

```bash
make local-setup
```

Deploy to AWS (normally done by CI on merge to `main`):

- **Linux/macOS:** `bash build_scripts/deploy.sh` (or `chmod +x build_scripts/deploy.sh` and run `./build_scripts/deploy.sh`)
- **Windows (Git Bash or similar):** `sh build_scripts/deploy.sh`. Make sure Docker is running with the image `public.ecr.aws/amazonlinux/amazonlinux:2`.

CI only deploys when a change touches something that ships: `smartscore/`, `templates/`, `build_scripts/`, `supabase/`, `tests/fixtures/nhl/`, `pyproject.toml`, `uv.lock` or the deploy workflow itself. A change to anything else, such as this README, `docs/`, `research/`, `ml/` or other tests, still runs lint and tests but skips the migrations and the deploy. To force a prod deploy anyway, run the "Lint, Test, and Deploy" workflow on `main` from the Actions tab.

### Database migrations

Migrations in `supabase/migrations/*.sql` are applied automatically by CI before the Lambda deploy. Each file uses an `__ENV__` table-name placeholder that CI substitutes: PRs with the `deploy` label apply to the `dev` tables, and merges to `main` apply to the `prod` tables. psql keeps no migration history, so every file is re-applied on each run and must be idempotent.

---

*This program is intended for informational purposes only and does not facilitate actual betting. Users should use their own judgment when acting on its suggestions.*
