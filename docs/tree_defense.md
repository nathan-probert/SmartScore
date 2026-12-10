# TREE_DEFENSE.md — file-by-file defense audit, PR #146

**Audited tree:** `feat/final-clean` @ **`76c54bc`** ("ci: fix lint gate … and template-loader test collection"), read via `git ls-tree` / `git show` / `git grep <pat> 76c54bc` from the `SmartScore-consolidated` worktree (that worktree's checked-out HEAD is `f3394c6`, one commit ahead — all evidence here is pinned to `76c54bc`).
**Scope:** every tracked file under `smartscore/`, `docs/`, `templates/`, `build_scripts/`, `tests/`, `data/`, plus `supabase/`, `.github/workflows/` and root config (156 tracked files total).
**Verdicts:** `CANONICAL` = runtime/needed (build, deploy, CI, tests, owner cron/make chain) · `REFERENCE` = experiment/decision/runbook doc or one-shot tool whose job is recorded · `DEAD` = no evidence found anywhere in live code, CI, Makefile, tests or docs → recommend DELETE in the next chore PR.

**Counts (of 156 tracked files):** **CANONICAL 138 · REFERENCE 12 · DEAD 6**

**DELETE list for the next chore PR (6):**
1. `.github/workflows/migrate-adhoc.yml`
2. `smartscore/scripts/find_weights_c.py`
3. `smartscore/scripts/find_weights_gpu.py`
4. `smartscore/scripts/find_weights_rust.py`
5. `smartscore/scripts/plots.py`
6. `smartscore/scripts/test_weights.py`

Cascading (owner decision, not counted above): `lib/data.csv` is consumed only by `scripts/shared.get_data`, whose consumers are exactly the research chain above (`calculate_accuracy.py` + the five DEAD/REFERENCE scripts) — if the weight-research capability is retired, `lib/data.csv`, `shared.py`, `calculate_accuracy.py` and `preview_email.py` go with it (§B2, §I). Deleting `find_weights_rust.py` also strands `Rust/weight_testing.rs`'s `test_weights` export (lib.rs:14,25) as the only consumer, though it remains part of the compiled module surface.

**Clean-tree state check (commit chain since `4fbdbc7`):** `git ls-tree -r 76c54bc | grep -E 'exp_|verify'` → **no matches**. No `exp_*.py`, no `exp_v16_*` CSV/LOG residue, no `verify_shot_columns.py` anywhere in the tracked tree. `.gitignore:55-58` still blocks re-tracking `exp_v16_pick*.pkl` / `exp_v16_perfold*.csv`. The exp-deletion state of the clean PR **stands** at `76c54bc`.

---

## A. `smartscore/scripts/backtrack/*` (23 tracked files: 19 .py + 4 .md)

Import resolution for these modules comes from `pyproject.toml:115` — `pythonpath = ["smartscore", "smartscore/scripts/backtrack"]` — so tests and sibling scripts import them flat (`import local_store`).

| File | Purpose (one line) | Evidence of use | Verdict + rationale |
|---|---|---|---|
| `nhl_client.py` | NHL API client: schedules, game logs, shiftcharts, HTTP cache (`CACHE_DIR`, `_get_json`) | Imported by `local_store.py:69`, `reconstruct.py:95`, `goalie_client.py:21`, `tims_client.py:20`, `snapshot_projected.py:104`; `tests/unit/test_backtrack_nhl_client.py:7`; `.gitignore:39` (`nhl_client.CACHE_DIR`); `DAILY_DATA_RUNBOOK.md:11,55,302` | **CANONICAL** — the crawl substrate every feed client is built on; unit-tested |
| `tims_client.py` | Helper-API history fetch (cached) + season-wide group mapping | Imported by `local_store.py:81` (`fetch_history, parse_history`); `tests/unit/test_backtrack_tims_client.py:8,26-86` | **CANONICAL** — feed in the `backtrack-store`/`--build` pipeline |
| `goalie_client.py` | Projected-goalie fetch (cached) + mapping | Imported by `local_store.py:67` (`fetch_goalies, parse_goalies`); `tests/unit/test_backtrack_goalie_client.py:5-81` | **CANONICAL** — feeds `--publish-goalies` |
| `lineup_reconstruct.py` | Reconstruct actual deployed lineups (F1-F4/D1-D3) from shift charts | Imported by `local_store.py:68` (`reconstruct_game`); `fidelity_tracker.py:16,24`; `FEED_FIDELITY_RUNBOOK.md:19`; `nhl_client.py:453`; `tests/unit/test_backtrack_lineup_reconstruct.py:3-161` | **CANONICAL** — lineup data path, unit-tested |
| `reconstruct.py` | Season crawler: NHL API → derived snapshots (`--season --write`, `--feeds`) | `Makefile:73-75` (`backtrack-crawl`); launched by `run_background.py:35` (`RECONSTRUCT` path); `local_store.py:79` + `fidelity_tracker.py:184` reuse `reconstruct.config`; `tests/unit/test_backtrack_reconstruct.py:5-117`; `supabase/migrations/20261008_add_player_snapshots_backtrack.sql:18` | **CANONICAL** — `make backtrack-crawl` is a documented target |
| `local_store.py` | Core: raw SQLite store build/derive + Supabase publish (players, teams, goalies) | `Makefile:77-107` (`backtrack-store/-derive/-stats/-publish`, four targets); cron in `DAILY_DATA_RUNBOOK.md:147`; imports `deleted_env_tables:66`, `goalie_client:67`, `lineup_reconstruct:68`, `team_map:80`, `tims_client:81`, lazy `publish_shot_cols:2013`; `tests/unit/test_backtrack_local_store.py`; `docs/supabase_shot_columns.md:4,35,41`; `docs/backtrack_dev_deleted.md:28,66` | **CANONICAL** — the daily publish engine (cron 04:20 ET) |
| `team_map.py` | Team abbrev → place translation + NYI/NYR ambiguity guard | Imported by `local_store.py:80`, `reconstruct.py:103`, `fidelity_tracker.py:100`, `validate.py:192`; `tests/unit/test_backtrack_team_map.py:8`; `supabase/migrations/20261008_add_team_stats_backtrack.sql:51`, `20261015_add_goalie_snapshots_backtrack.sql:51` | **CANONICAL** — shared helper of the whole publish chain |
| `validate.py` | Compare local store vs `Player-Snapshots-{ENV}` archive | `Makefile:64,85-87` (`backtrack-validate`); named in `local_store.py:17` docstring | **CANONICAL** — verification leg of the make chain |
| `dump_store.py` | Load/export/list the gzipped per-season dumps (`data/dumps/`) | `Makefile:69-71` (`backtrack-load`), `89-91` (`backtrack-export`), `93-94` (`backtrack-stats`); `tests/unit/test_backtrack_dump_store.py:3-49`; `MODEL_NOTES.md:1587,1611` | **CANONICAL** — makes `data/dumps/*` reviewable & rebuildable |
| `run_background.py` | Background wrapper (pid/log state in `data/bg/`) for long crawls/builds/publishes | `DAILY_DATA_RUNBOOK.md:25,62,145,175,229-230,303` (cron + systemd unit lines); `.gitignore:33` ("PID files and logs from run_background.py"); wraps `reconstruct.py` (`run_background.py:35,224-226`) | **CANONICAL** — ops tool with committed runbook + gitignore contract |
| `model.py` | LightGBM training/eval harness; feature assembly incl. projected-lineup features | COPY'd into the ML Lambda image: `lambda/predict_picks/Dockerfile:31` (`frame/model.py`); imported by `handler.py:42` (`import model`), `train_export.py:84`, `publish_shot_cols.py:52`, `spot_check_shot_cols.py:33`; drives `make train-ml-export` (`Makefile:121-124`) | **CANONICAL** — the model both training and MLPicks inference import |
| `lineup_project.py` | Stage-1 pre-game lineup projection (`project()`) → a/b/c units for the model | Imported by `model.py:101` (`from lineup_project import project as project_lineups`; used at `model.py:478-511`); COPY'd into ML Lambda image: `Dockerfile:32`; lineage: `MODEL_NOTES.md:1210` records the deletion that `4fbdbc7` **overturned** ("keep lineup_project.py (model.py dep per shot-cols foundation)") | **CANONICAL** — has real runtime users: `model.py` import + Docker image COPY (see §Highlights) |
| `snapshot_projected.py` | Cron job: snapshot pre-game projected lineups into `Player-Snapshots-{ENV}` (`:759`) | `PROJECTED_LINEUP_RUNBOOK.md:3,82-84` (cron 10:30/13:00/16:00 ET), `:104` (systemd), `:152` (dry-run); `DAILY_DATA_RUNBOOK.md:43,131`; `daily_sanity.py:167` (warns if it didn't run); `MODEL_NOTES.md:117,1678,1714`; writes the columns `model.py:175` (`PROJECTED_LINEUP_CATEGORICAL`) consume | **CANONICAL** (ops-cron) — no make target/test/import, but a live scheduled owner job with its own runbook; see §Highlights |
| `fidelity_tracker.py` | Nightly feed-fidelity: published vs shift-chart-reconstructed lineups match rates | `FEED_FIDELITY_RUNBOOK.md:3,48-49`; `tests/unit/test_fidelity_tracker.py` (imports `fidelity_tracker as ft`); imports `team_map:100`, lazy `reconstruct.config:184` | **CANONICAL** — monitored quality gate, unit-tested |
| `daily_sanity.py` | Read-only daily sanity check of published tables (`--env prod/both`) | `DAILY_DATA_RUNBOOK.md:49,150` (cron 04:40 ET), `222,258,261` (example output); cross-warns on `snapshot_projected`/`run_background` (`:167,101`) | **CANONICAL** (ops-cron) — documented scheduled check |
| `train_export.py` | Owner-side: train + export versioned joblib artifact, `--upload` to S3 | `Makefile:112,121-124` (`train-ml-export`, `--with lightgbm==4.7.0`); `handler.py:6,97,116,125,209` (artifact contract wording); `docs/aws-predict-lambda-runbook.md:49`; `MODEL_NOTES.md:1784`; `train_export.py:29` cites the runbook | **CANONICAL** — sole producer of the Lambda's model artifact (see §Highlights) |
| `publish_shot_cols.py` | One-shot backfill of the 16 shot/club columns; `attach_shot_columns()` runs inside local_store publish | Imported (live publish path) by `local_store.py:2013` (`attach_shot_columns`); `tests/unit/test_shot_columns.py:10-11,111-143`; `docs/shot_cols_dev_backfill_status.md:14,56`; `supabase/migrations/20261024_add_shot_columns_player_snapshots_backtrack.sql:6` | **CANONICAL** — attach path is runtime code + tested |
| `spot_check_shot_cols.py` | Sample-verification of published shot columns vs recomputed values | `docs/shot_cols_dev_backfill_status.md:21` (Step 3 of the backfill procedure, `--env dev --sample 1000`); imports `publish_shot_cols:38`, `model:33` | **REFERENCE** — QA companion of the one-shot backfill; owner-run, no test/make/import; keep while `shot_cols_dev_backfill_status.md` procedure is open |
| `deleted_env_tables.py` | Guards refusing writes to the deleted dev backtrack tables | Imported by `local_store.py:66`, `reconstruct.py:126` (`guard_backtrack_table`); `tests/unit/test_backtrack_deleted_env_tables.py:10`; `docs/backtrack_dev_deleted.md:7` | **CANONICAL** — safety guard exercised on every publish/crawl |
| `DAILY_DATA_RUNBOOK.md` | Operating runbook: nightly cron chain, run_background, sanity, backfill | Inbound: `MODEL_NOTES.md:1795`; documents cron lines for `local_store`, `run_background`, `daily_sanity`, `fidelity_tracker` (`:145-152`) | **REFERENCE** — ops doc for live jobs (keep: it is the only record of the cron topology) |
| `FEED_FIDELITY_RUNBOOK.md` | Runbook for `fidelity_tracker.py` nightly unit-match audit | Inbound: `DAILY_DATA_RUNBOOK.md:46,152`; `MODEL_NOTES.md:1793` | **REFERENCE** — ops doc |
| `MODEL_NOTES.md` | Experiment decision log V1→V16 (seeds, blends, exposure; deploy chain §1784-1795) | Inbound: `.gitignore:54` ("the record lives in MODEL_NOTES.md"), `docs/aws-predict-lambda-runbook.md:7,59`, `FEED_FIDELITY_RUNBOOK.md:4,151` | **REFERENCE** — the canonical experiment record justifying every REFERENCE verdict here |
| `PROJECTED_LINEUP_RUNBOOK.md` | Runbook for `snapshot_projected.py` (cron/systemd, dry-run, columns) | Inbound: `DAILY_DATA_RUNBOOK.md:43`; `MODEL_NOTES.md:1720,1792`; `snapshot_projected.py:83` | **REFERENCE** — ops doc |

### A-class highlights — experiments flagged in earlier rounds, STILL ALIVE at `76c54bc`

- **`lineup_project.py` — ALIVE and CANONICAL.** It has hard runtime users: `model.py:101` imports `project` (used by `projected_lineup_features`, `model.py:475-511`) and the MLPicks Docker image COPYs it (`Dockerfile:32`). The deletion recorded at `MODEL_NOTES.md:1210` was explicitly overturned by commit `4fbdbc7` ("keep lineup_project.py (model.py dep per shot-cols foundation); drop exp-lineage verify_shot_columns.py"). Do not delete.
- **`snapshot_projected.py` — ALIVE, CANONICAL (ops-cron, no test/no make/no import).** Its "runtime user" is the owner's cron/systemd, 3 slots daily `--env prod` (`PROJECTED_LINEUP_RUNBOOK.md:82-84,104`), writing `Player-Snapshots-{env}` rows (`snapshot_projected.py:759`) whose `proj_lineup_unit_*` columns are features in `model.py:175` and whose absence `daily_sanity.py:167` alarms on. If the owner ever retires the projection feed, this file + its runbook go together.
- **`train_export.py` — ALIVE and CANONICAL.** `make train-ml-export` (`Makefile:121-124`) is the only producer of the S3 artifact the MLPicks Lambda loads (`handler.py:6,97,125`). Training never happens on AWS (Makefile:111-113 comment); this file is that contract.

---

## B. `smartscore/**` top-level modules, C/Rust sources, ML Lambda

Evidence for zip shipping: `build_scripts/deploy.sh` `cp -r $SOURCE_DIR/* $OUTPUT_DIR` (deploy.sh:~336) then strips `C/`, `Rust/`, `scripts/` (`rm -rf $OUTPUT_DIR/scripts` — "Dev/research tooling in smartscore/scripts is not imported at Lambda runtime"). So top-level modules ship; `scripts/` does not.

| File | Purpose | Evidence | Verdict + rationale |
|---|---|---|---|
| `smartscore/event_handler.py` | Lambda handler dispatch for all 15 functions | Ships in zip; `tests/unit/test_event_handler.py`, `test_handle_get_players_from_team.py`, `test_handle_get_teams.py`, `test_handle_save_historic_db.py`, `test_lineups_merge.py`, `test_pipeline_schedule.py` all import it; imports `decorators:6`, `nhl_lineups:7`, `player_archive:8` | **CANONICAL** |
| `smartscore/service.py` | Core business logic (predictions, picks, metrics, historic DB) | Ships in zip; imported by `test_service*.py`, `test_goalies.py`, `test_write_historic_gap_recovery.py`, `test_rust.py:2`; imports `constants:16`, `email_utility:17`, `feature_flags:18`, `mock_nhl_client:19`, `nhl_lineups:20`, `player_archive:21`, `utility:22` | **CANONICAL** |
| `smartscore/utility.py` | Shared utils: `save_to_db` (Picks writer), `schedule_run`, email prefs, name adjust | COPY'd into ML Lambda image (`Dockerfile:30`); `handler.py:45` (`from utility import save_to_db`); `get_odds.py:28`; `test_utility.py`, `test_utility_schedule_run.py`, `test_email_preferences.py`, `test_service_season_metrics.py` | **CANONICAL** |
| `smartscore/config.py` | Env config + Supabase admin client | COPY'd into ML Lambda image (`Dockerfile:28`); `handler.py:44`, `feature_flags.py:21`, `player_archive.py:38`, `email_utility.py:8`, `utility.py:13`, `test_utility.py:8` | **CANONICAL** |
| `smartscore/constants.py` | Weights, retention, DraftKings ids, `OPP_GOALIE_COLUMNS` | COPY'd into ML Lambda image (`Dockerfile:29`); `service.py:16`, `utility.py:13`, `player_archive.py:39`, `get_odds.py:27` | **CANONICAL** |
| `smartscore/decorators.py` | `lambda_handler_error_responder` decorator | `event_handler.py:6`; `tests/unit/test_decorators.py:5` | **CANONICAL** |
| `smartscore/email_utility.py` | Brevo SMTP send + `get_html_and_text` | `service.py:17`; `scripts/preview_email.py:5`; `tests/unit/test_email_utility.py:6` | **CANONICAL** |
| `smartscore/feature_flags.py` | PostHog flags incl. `NHL_MOCK_FLAG` | `service.py:18`, `email_utility.py:9`; `tests/unit/test_feature_flags.py:3`; CI wires `POSTHOG_FEATURE_FLAG_KEY` (deploy.yml Set-environment steps) | **CANONICAL** |
| `smartscore/mock_nhl_client.py` | Frozen-fixture NHL client for dev (`fixtures/nhl`, `NHL_FIXTURES_DIR`, `:24`) | `service.py:19`; dev zip staging `deploy.sh:325-332` + `tests/fixtures/nhl/*`; `tests/unit/test_mock_nhl_client.py:7`; `make integration` (`Makefile:28-30`) + deploy.yml `dev-integration` job (`:337`) | **CANONICAL** (dev-runtime) |
| `smartscore/nhl_lineups.py` | NHL.com + Rotowire lineup scrapers, name normalization | `event_handler.py:7`, `service.py:20`, `snapshot_projected.py:106,356,398`; `tests/unit/test_nhl_lineups.py:14`, `test_lineups_merge.py` | **CANONICAL** |
| `smartscore/player_archive.py` | Supabase player-snapshot archive CRUD (`save_player_snapshots`, backfill, gap recovery) | `event_handler.py:8`, `service.py:21`, `scripts/shared.py:11`, `scripts/port_mongo_snapshots.py:87`; `tests/unit/test_player_archive.py:16-17` | **CANONICAL** |
| `smartscore/C/main.c` | C predictor core → `compiled_code.so` | `Makefile:36-38` (`compile_c`, gcc); CI "Compile C code" `deploy.yml:61`; artifact cp `deploy.yml:76`; `build_scripts/compile.sh:20,30`; includes `header.h` (`main.c:1`) | **CANONICAL** |
| `smartscore/C/header.h` | Shared C structs (`TestingPlayerInfo`, `MinMax`) | Included by `main.c:1`; mirrored by `find_weights_c.py:16` ("C structures matching the header.h") | **CANONICAL** (build input of `compile_c`) |
| `smartscore/Rust/make_predictions/Cargo.toml` | maturin crate manifest (`make_predictions_rust`) | `Makefile:40-42` (`compile_rust` → `maturin develop --manifest-path`); `deploy.yml:64` (cargo build, Lambda target); `pyproject.toml:121-123` (maturin build-backend) | **CANONICAL** |
| `.../Cargo.lock` | Locked dependency graph | `deploy.yml` uv/rust cache key `hashFiles('smartscore/Rust/make_predictions/Cargo.lock')` | **CANONICAL** |
| `.../src/lib.rs` | PyO3 module surface: declares + exports all four modules | `lib.rs:4-27`: `mod data_types/predictions/weight_testing/weight_generation`; exports `predict`, `test_weights`, `generate_weight_permutations`, classes | **CANONICAL** |
| `.../src/data_types.rs` | `PlayerInfo`, `MinMax`, `Weights` structs | Re-exported `lib.rs:11`; used by `service.py` predictions (`make_predictions_rust.PlayerInfo`, README:143-144); `tests/unit/test_rust.py:7-98` | **CANONICAL** |
| `.../src/predictions.rs` | `predict()` — the runtime scorer | Wrapped `lib.rs:20`; exercised by `tests/unit/test_rust.py:114-115` (`test_predict`) | **CANONICAL** |
| `.../src/weight_generation.rs` | `generate_weight_permutations` + `WeightGenerator` | Wrapped `lib.rs:21,24` | **CANONICAL** (module surface; used by the weight-research chain) |
| `.../src/weight_testing.rs` | `test_weights` — brute-force weight scorer | Wrapped `lib.rs:14,25`; consumer `scripts/find_weights_rust.py:14`; name-twin `scripts/test_weights.py` | **CANONICAL** (exposed via the compiled module; becomes stranded only if the find_weights chain is deleted — owner decision) |
| `smartscore/lambda/predict_picks/handler.py` | `MLPicks-{ENV}` Lambda handler: S3 artifact → predict → Picks write | `Dockerfile:26` (COPY as `ml_picks_handler.py`) + `:39` (CMD); `make build-ml-image` (`Makefile:127`); `tests/unit/test_predict_picks.py:45-49` loads it by path; implements the 16-col contract `docs/supabase_shot_columns.md` (`:12,56,251`) | **CANONICAL** |
| `smartscore/lambda/predict_picks/__init__.py` | Package marker for the image's `ml_picks/` package | `Dockerfile:27` (`COPY … ml_picks/__init__.py`) | **CANONICAL** |
| `smartscore/lambda/predict_picks/Dockerfile` | Predict-picks image definition (python:3.12-slim, lightgbm 4.7.0 pin) | `Makefile:127-129` (`build-ml-image`); docs `aws-predict-lambda-runbook.md:4` | **CANONICAL** |

### B2. `smartscore/scripts/*` (non-backtrack, 12 files) — dev/research tooling; excluded from the Lambda zip (`deploy.sh` `rm -rf $OUTPUT_DIR/scripts`)

| File | Purpose | Evidence | Verdict + rationale |
|---|---|---|---|
| `get_odds.py` | DraftKings odds fetcher | `Makefile:44-46` (`make get_odds`, `ENV=prod`) | **CANONICAL** (make target) |
| `live_updates.py` | Live game watcher | `Makefile:48-50` (`make watch_live`) | **CANONICAL** (make target) |
| `port_mongo_snapshots.py` | One-off MongoDB → Supabase historic port | `README.md:159,173-174,240`; `pyproject.toml:39,42` (pymongo dep "only used by" it); `tests/unit/test_port_mongo_snapshots.py:22` | **CANONICAL** (tested one-off tool, README-documented; keeps the Mongo re-port possible) |
| `record_nhl_fixtures.py` | Records frozen NHL fixtures for the mock client | `tests/fixtures/nhl/README.md:25` (`uv run python -m smartscore.scripts.record_nhl_fixtures 2025-06-11`); fixtures staged into dev zip (`deploy.sh:330`) | **CANONICAL** (fixture generator behind the dev mock pipeline) |
| `shared.py` | `FEATURES` + `get_data`/`create_csv` over `lib/data.csv` / archive | `README.md:85` ("training features (`FEATURES` in `scripts/shared.py`)"); imported by `calculate_accuracy:16`, `find_weights_c:7`, `find_weights_gpu:10`, `find_weights_rust:8`, `plots:13`, `test_weights:9` | **REFERENCE** — research-chain data helper (no runtime user; README-cited) |
| `calculate_accuracy.py` | Scorer pipeline over live archive (accuracy of deployed weights) | `MODEL_NOTES.md:208`; `model.py:56` ("live — the deployed hand-tuned weights (calculate_accuracy.py)") | **REFERENCE** (doc/comment-cited scorer; part of the research chain) |
| `preview_email.py` | Local email-template preview (writes `preview_email.html`) | `.gitignore:17` (`preview_email.html`); imports `email_utility:5` | **REFERENCE** — owner dev utility; only trace is the gitignore entry (weak keep; fold into the same cleanup decision as the research chain) |
| `find_weights_c.py` | Weight search against the compiled C lib | **No inbound references** anywhere in code/CI/Makefile/docs (only self + `shared` import; C symbol `test_weights` at `main.c:136`) | **DEAD** — recommend DELETE; record lives in MODEL_NOTES/git history |
| `find_weights_gpu.py` | GPU weight search | No inbound references | **DEAD** — recommend DELETE |
| `find_weights_rust.py` | Rust weight search (`make_predictions_rust.test_weights`) | No inbound references (it *is* the only consumer of the Rust `test_weights` export) | **DEAD** — recommend DELETE (note: strands `weight_testing.rs` export — see cascade note) |
| `plots.py` | Plots from `lib/data.csv` | No inbound references | **DEAD** — recommend DELETE |
| `test_weights.py` | Standalone weight-combo evaluator | No inbound references | **DEAD** — recommend DELETE (name-collides with Rust/C `test_weights` — post-delete this removes a confusion source) |

**Confusion note (per §B spec):** `smartscore/scripts/test_weights.py` vs Rust/C `test_weights` functions vs `find_weights_*.py` are four artifacts of the same retired weight-search experiment, only one of which is part of the compiled module surface. Deleting the three `find_weights_*` + `plots` + `test_weights.py` files removes the whole duplicate-name cluster; `weight_testing.rs` can be dropped from `lib.rs` in a follow-up if the owner confirms the search is never returning.

---

## C. `templates/` + `supabase/`

| File | Purpose | Evidence | Verdict |
|---|---|---|---|
| `templates/template.yaml` | CloudFormation stack: 15 Lambda functions + EventBridge schedules + `MLPicks-{ENV}` AWS::Lambda::Function | `deploy.sh:14` (`TEMPLATE_FILE`, `cloudformation create/update-stack`); `deploy_ml_lambda.sh:20` (`--template-file`); `tests/unit/test_template_env_vars.py` (guards env wiring); `docs/lineup_schedule_plan.md:29,146`; MLPicks artifact comment `template.yaml:83` | **CANONICAL** |
| `templates/player_processing_pipeline.asl.json` | Main Step Function definition (pipeline run order) | `deploy.sh:346` (`deploy_state_machine … envsubst → create/update-state-machine`); `tests/unit/test_pipeline_schedule.py:138`; `tests/unit/test_notify_users_state_size.py:85` | **CANONICAL** |
| `templates/get_players.asl.json` | GetPlayers sub-state-machine | `deploy.sh:347` | **CANONICAL** |
| `templates/notify_users.asl.json` | NotifyUsers sub-state-machine | `deploy.sh:348`; `tests/unit/test_notify_users_state_size.py:45` | **CANONICAL** |
| `supabase/migrations/20260930_add_starting_goalie_columns.sql` | Idempotent schema migration (`__ENV__` placeholder) | Applied by `deploy.yml` migrate job (`deploy.yml:176,214` — every `supabase/migrations/*.sql`, sed `__ENV__` + psql, guarded by the placeholder/hardcode checks `:167-186`) on every main-push/deploy-label run | **CANONICAL** (CI contract requires the files to stay) |
| `supabase/migrations/20261001_add_lineup_columns.sql` | Lineup columns migration | Same migrate job | **CANONICAL** |
| `supabase/migrations/20261002_add_player_snapshots_table.sql` | Player snapshots table | Same | **CANONICAL** |
| `supabase/migrations/20261008_add_player_snapshots_backtrack.sql` | Backtrack player-snapshot columns | Same; doc-commented against `reconstruct.py` (`:18`) | **CANONICAL** |
| `supabase/migrations/20261008_add_team_stats_backtrack.sql` | Team-stats backtrack table | Same; cites `team_map.py` (`:51`) | **CANONICAL** |
| `supabase/migrations/20261009_add_ppg_player_snapshots_backtrack.sql` | PPG columns | Same | **CANONICAL** |
| `supabase/migrations/20261011_add_working_tables.sql` | Working tables | Same | **CANONICAL** |
| `supabase/migrations/20261015_add_goalie_snapshots_backtrack.sql` | Goalie-snapshot backtrack table | Same; cites `team_map.py` (`:51`) | **CANONICAL** |
| `supabase/migrations/20261024_add_shot_columns_player_snapshots_backtrack.sql` | 16 shot/club columns | Same; cites the `publish_shot_cols.py` one-shot job (`:6`); contract doc `docs/supabase_shot_columns.md` | **CANONICAL** |

### `migrate-adhoc.yml` make-or-break analysis (positional)

`migrate-adhoc.yml` triggers **only** on `push` to branch `feat/supabase-shot-cols` (workflow `on.push.branches`, migrate-adhoc.yml:15-18) — a branch that is not part of PR #146 and does not exist in this tree's triggers; on `feat/final-clean` or `main` it can never fire. Its own header says: *"TEMPORARY: one-shot applier … Remove once the standing pipeline carries the migration."* The standing pipeline **does** now carry it: `deploy.yml`'s `migrate` job (needs lint+test, fires on main push or `deploy`-labelled PR, `deploy.yml:157-217`) applies every `supabase/migrations/*.sql` with the same sed `__ENV__` + psql idempotent pattern, plus the placeholder/hardcoded-suffix guards the ad-hoc workflow lacks. Its job is DONE — the shot-columns migration and all earlier ones are applied to dev and prod (recorded in `docs/shot_cols_dev_backfill_status.md`, `docs/backtrack_dev_deleted.md`). **Verdict: RECOMMENDED DELETE.** No retention rationale survives scrutiny: the marker file `.github/migrate-env-prod` is not even tracked in this tree, so a stray push to `feat/supabase-shot-cols` would silently default to dev. Deleting it removes a dead trigger, an unguarded duplicate of the migrate logic, and env-selection foot-gun in one move.

---

## D. `.github/workflows/*` (2)

| Workflow | Trigger behavior | Overlap with Makefile | Verdict |
|---|---|---|---|
| `deploy.yml` | `push` → `main` (deploy.yml:4-6) and `pull_request` types `opened/synchronize/reopened/labeled` (`:8`). Jobs: `setup` (make compile_c `:61`, cargo build Lambda target `:64`, Rust .so installed into venv + import smoke test `:69`, artifact upload `:76-78`), `lint` (`uv run make lint` `:114`), `test` (artifacts + `make test` `:153`), `migrate` (guarded psql apply of `supabase/migrations/*.sql`, main-push or `deploy` label `:157-217`), `deploy` (`build_scripts/deploy.sh` with `DEPLOY_SKIP_BUILD=1`, `:289-290`), `dev-integration` (`make integration` `:337`, dev stack only). Concurrency-serialized per ref. | Mirrors `make check-ci` = compile+lint+test (Makefile:10-14); the migrate job is the standing pipeline §C defers to | **KEEP** — the only deploy path; prompt's exemplar "deploy.yml = KEEP" holds |
| `migrate-adhoc.yml` | `push` → `feat/supabase-shot-cols` only (its `on.push.branches`); inert on this branch/main; env picked by marker file, no guard step | Duplicates the `deploy.yml` migrate logic minus the placeholder guards | **DELETE** — job done, superseded by the standing migrate job (full analysis §C) |

---

## E. `tests/unit/*` (37 files) — no test without a source

All import targets resolved via file-level greps at `76c54bc`; module importability comes from `pyproject.toml:115` (`pythonpath = ["smartscore", "smartscore/scripts/backtrack"]`). **Verified: every test file maps to a live source; no orphans, no test-only sources.**

| Test file | Source it covers | Verdict |
|---|---|---|
| `conftest.py` | Global isolation: mocks `supabase.create_client`, dummy AWS creds; loads `tests/data/players_input.json` (`:46`) + `old_entries.json` (`:55`) | **CANONICAL** |
| `test_backtrack_deleted_env_tables.py` | `scripts/backtrack/deleted_env_tables.py` (`:10`) | **CANONICAL** |
| `test_backtrack_dump_store.py` | `dump_store` + `local_store` tables | **CANONICAL** |
| `test_backtrack_goalie_client.py` | `scripts/backtrack/goalie_client.py` | **CANONICAL** |
| `test_backtrack_lineup_reconstruct.py` | `scripts/backtrack/lineup_reconstruct.py` | **CANONICAL** |
| `test_backtrack_local_store.py` | `scripts/backtrack/local_store.py` | **CANONICAL** |
| `test_backtrack_nhl_client.py` | `scripts/backtrack/nhl_client.py` | **CANONICAL** |
| `test_backtrack_reconstruct.py` | `scripts/backtrack/reconstruct.py` | **CANONICAL** |
| `test_backtrack_team_map.py` | `scripts/backtrack/team_map.py` | **CANONICAL** |
| `test_backtrack_tims_client.py` | `scripts/backtrack/tims_client.py` | **CANONICAL** |
| `test_decorators.py` | `smartscore/decorators.py` | **CANONICAL** |
| `test_email_preferences.py` | `utility.get_emails` | **CANONICAL** |
| `test_email_utility.py` | `smartscore/email_utility.py` | **CANONICAL** |
| `test_event_handler.py` | `smartscore/event_handler.py` | **CANONICAL** |
| `test_feature_flags.py` | `smartscore/feature_flags.py` | **CANONICAL** |
| `test_fidelity_tracker.py` | `scripts/backtrack/fidelity_tracker.py` | **CANONICAL** |
| `test_goalies.py` | `service.py` (goalie logic) | **CANONICAL** |
| `test_handle_get_players_from_team.py` | `event_handler.handle_get_players_from_team` | **CANONICAL** |
| `test_handle_get_teams.py` | `event_handler.handle_get_teams` | **CANONICAL** |
| `test_handle_save_historic_db.py` | `event_handler` + `service.choose_picks/get_date` | **CANONICAL** |
| `test_lineups_merge.py` | `event_handler.handle_get_lineups` + `service.merge_lineup_data` | **CANONICAL** |
| `test_mock_nhl_client.py` | `smartscore/mock_nhl_client.py` | **CANONICAL** |
| `test_nhl_lineups.py` | `smartscore/nhl_lineups.py` | **CANONICAL** |
| `test_notify_users_state_size.py` | `templates/notify_users.asl.json` (+ pipeline ASL, `:85`) — guards state size | **CANONICAL** |
| `test_pipeline_schedule.py` | `event_handler`/`service` + `templates/player_processing_pipeline.asl.json` (`:138`) | **CANONICAL** |
| `test_player_archive.py` | `smartscore/player_archive.py` | **CANONICAL** |
| `test_port_mongo_snapshots.py` | `scripts/port_mongo_snapshots.py` + `player_archive.SNAPSHOT_COLUMNS` | **CANONICAL** |
| `test_predict_picks.py` | `smartscore/lambda/predict_picks/handler.py` (loaded via importlib `:45-49`) | **CANONICAL** |
| `test_rust.py` | `make_predictions_rust` (predict `:114-115`, data types) + `service.get_min_max` | **CANONICAL** |
| `test_service.py` | `service.py` (+ `mock_nhl_client`) | **CANONICAL** |
| `test_service_predictions.py` | `service.calculate_metrics/get_tims/make_predictions_teams` | **CANONICAL** |
| `test_service_season_metrics.py` | `service.calculate_season_metrics` + `utility` | **CANONICAL** |
| `test_shot_columns.py` | `scripts/backtrack/publish_shot_cols.py` (`attach_shot_columns`, `payload_records`) | **CANONICAL** |
| `test_template_env_vars.py` | `templates/template.yaml` env wiring | **CANONICAL** |
| `test_utility.py` | `utility.py` + `config.ENV` | **CANONICAL** |
| `test_utility_schedule_run.py` | `utility.schedule_run` | **CANONICAL** |
| `test_write_historic_gap_recovery.py` | `service.write_historic_db` gap recovery | **CANONICAL** |

Supporting test assets (all **CANONICAL**): `tests/conftest.py` (docstring: unit-vs-integration mocking split), `tests/integration/test_mock_nhl_integration.py` (`make integration`, Makefile:30; deploy.yml `dev-integration` job), `tests/data/old_entries.json`, `tests/data/players_input.json` (unit conftest fixtures), `tests/fixtures/nhl/README.md` + 10 fixture JSONs (player/100,101,200,201; roster/EDM,TOR; schedule & score/2025-06-11; team/penalty_kill & summary_20242025) — staged into the **dev** Lambda zip by `deploy.sh:325-332` and served by `mock_nhl_client.py:24` (`fixtures/nhl`).

---

## F. `build_scripts/` (4)

| File | Purpose | Evidence | Verdict |
|---|---|---|---|
| `compile.sh` | Dockerized C compile → `compiled_code.so` | `deploy.sh:301` (`sh build_scripts/compile.sh`, non-CI path) | **CANONICAL** — local/full-deploy build path when `DEPLOY_SKIP_BUILD` unset |
| `rust_compile.sh` | Dockerized Rust cross-compile → Lambda-target `.so` | `deploy.sh:309` | **CANONICAL** — same |
| `deploy.sh` | Full deploy: CFN stack upsert (`template.yaml`), zip build (deps via `uv export --no-dev`, strip `C/`,`Rust/`,`scripts/`), parallel `update-function-code` ×15, 3 state machines via envsubst | `deploy.yml:289-290`; `README.md:214-222`; reuses CI artifacts via `DEPLOY_SKIP_BUILD` (`:292-299`) | **CANONICAL** |
| `deploy_ml_lambda.sh` | CFN deploy of `MLPicks-{ENV}` (image-based function) | `Makefile:134-136` (`deploy-ml-lambda`); `docs/aws-predict-lambda-runbook.md:26`; uses `templates/template.yaml:20` | **CANONICAL** |

---

## G. `docs/` (5)

| File | Purpose | Evidence | Verdict |
|---|---|---|---|
| `supabase_shot_columns.md` | Spec of the 16 shot/club columns + publish payload contract | Cited by runtime code: `lambda/predict_picks/handler.py:12,56,251` (hard-fail message points here); `docs/aws-predict-lambda-runbook.md:103,129`; `docs/shot_cols_dev_backfill_status.md:5`; anchored to `local_store.py` (`:4,35,41,212,243`) | **CANONICAL** — live contract doc for a runtime code path |
| `aws-predict-lambda-runbook.md` | Day-of deploy runbook for the MLPicks Lambda | Cited by `Makefile:113`, `Dockerfile:3`, `handler.py:3`, `deploy_ml_lambda.sh:32`, `train_export.py:29`, `MODEL_NOTES.md:1786` | **CANONICAL** — operating manual for the live `build-ml-image`/`deploy-ml-lambda` chain |
| `backtrack_dev_deleted.md` | Decision/record doc: deleted dev backtrack tables + provenance (published from local store) | Cited by `scripts/backtrack/deleted_env_tables.py:44`; documents `local_store --publish-team` runs (`:28,66`) | **REFERENCE** — decision record for the guard module |
| `lineup_schedule_plan.md` | Plan doc for the schedule/state-machine rework (run order, cron table, per-file change list) | No inbound references; documents run order of `player_processing_pipeline.asl.json` (`:42,57,109,146-147`) and the cron changes that are now in `template.yaml` | **REFERENCE** — decision doc; the plan is implemented, keep as the only prose walkthrough of the ASL run order |
| `shot_cols_dev_backfill_status.md` | Status doc: shot-columns dev backfill (Step 2/3 usage of `publish_shot_cols.py`/`spot_check_shot_cols.py`; prod status) | No inbound references; it is the only usage record of `spot_check_shot_cols.py` (`:21`) and prod backfill step (`:56`) | **REFERENCE** — status/decision doc; closes when prod backfill is confirmed |

**MODEL_NOTES lineage (not in docs/, tracked here for completeness):** `smartscore/scripts/backtrack/MODEL_NOTES.md` is the V1→V16 experiment decision log; inbound refs: `.gitignore:54` ("the record lives in MODEL_NOTES.md + git history"), `docs/aws-predict-lambda-runbook.md:7,59`, `FEED_FIDELITY_RUNBOOK.md:4,151`, and it in turn names the three runbooks (`:1792-1795`). It is the anchor that keeps the REFERENCE runbooks defensible.

**`docs/tree_walkthrough.md`:** not tracked at `76c54bc` (present only as an untracked file in other worktrees). BLACKLIST-DISCUSSION — owner hasn't decided; noted only, untouched, not deleted anywhere.

---

## H. `data/` (13 tracked files)

| File(s) | Evidence | Verdict |
|---|---|---|
| `data/dumps/20132014.sql.gz` … `data/dumps/20252026.sql.gz` (13 files, one per season) | **Intentionally committed by design:** `Makefile:55-58` ("The raw store is the source of truth. It is not committed — **data/dumps/\*.sql.gz is** (1.9 MB per season, reviewable as a diff) — so `backtrack-load` rebuilds the working database from those dumps. A fresh clone therefore needs no crawl"); `Makefile:89-91` (`backtrack-export`: "these are what gets committed"); `.gitattributes:1-12` ("Gzipped SQL dumps under data/dumps/ are committed (they are the versioned source of truth for the raw store)" + `*.sql.gz diff=gzip` textconv) | **CANONICAL (by design, NOT gitignored)** — see flag below |
| *(untracked at this commit, by contract)* `data/raw_nhl.sqlite`, `data/*.sqlite-journal/-wal/-shm`, `data/bg/`, `data/cache/`, `data/ml/`, `data/*.log`, `data/*.err`, `data/moneypuck/`, `exp_v16_pick*.pkl`, `exp_v16_perfold*.csv` | `.gitignore:45-81`: `data/raw_nhl.sqlite` + sqlite sidecars (`:46-50`), `data/bg/` ("PID files and logs from run_background.py", `:52-53`), `data/cache/` (`:55-56`, `:70`), `data/*.log`/`data/*.err` (`:65-67`), `data/ml/` ("Model training caches … see model.py", `:72-73`), exp residue (`:53-58`), `data/moneypuck/` (`:76-81`) | **GITIGNORED-RUNTIME-ONLY — confirmed for everything except the dumps** |

**⚠ Flag for the owner:** the task framing expected "no committed data should remain" under `data/`. That is **not** the state at `76c54bc`, and not by accident: the dumps are the deliberate committed seed of the raw store — deleting them would break `make backtrack-load` on any fresh clone (the crawl fallback is ~15 min/season per `Makefile:73-74`) and contradict `.gitattributes` + the `backtrack-export` contract. Everything else under `data/` *is* correctly gitignored runtime state. If the owner still wants the dumps out of git, that is a design change (move to S3/artifact storage + adjust `backtrack-load`), not a chore-PR deletion. Recommendation: keep as-is.

---

## I. Root tracked files (outside the lettered scope, listed so nothing survives without a reason — 9)

| File | Evidence | Verdict |
|---|---|---|
| `Makefile` | The owner's entry point for every chain above (targets cited throughout §A-F) | **CANONICAL** |
| `README.md` | Documents deploy.sh usage (`:214-222`), Mongo port (`:159-174`), `shared.py` FEATURES (`:85`), Rust predictor (`:143-144`), CD config (`:227`) | **CANONICAL** |
| `pyproject.toml` | ruff/pytest/maturin/bson/pymongo deps; `[tool.pytest.ini_options] pythonpath` (`:115`) enables the backtrack test imports; `deploy.sh` runs `uv export --no-dev` from it (`pyproject.toml:41` comment) | **CANONICAL** |
| `uv.lock` | CI cache key `hashFiles('uv.lock')` (deploy.yml setup/lint/test/deploy); `make local-setup` `uv sync` | **CANONICAL** |
| `.pre-commit-config.yaml` | `make lint` (`Makefile:16-18`) runs it (`pre-commit run -a`); hooks: ruff check/format + `asl-lint` (statelint) over `^templates/.*\.asl\.json$` | **CANONICAL** |
| `.gitattributes` | gzip diff textconv for `data/dumps/*.sql.gz` (cited §H) | **CANONICAL** |
| `.gitignore` | Contracts cited in §A (`data/bg/`), §H, and the exp-residue blocks (`:53-58`) | **CANONICAL** |
| `LICENSE.md` | License | **CANONICAL** |
| `lib/data.csv` | Consumed only by `scripts/shared.get_data` (`shared.py:14` `DATA_PATH`); written by `shared.create_csv` from the archive; feeds the research chain (§B2) | **REFERENCE** — tied to the owner decision on the weight-research chain (see §B2 cascade note) |

---

## Summary

| Class | Count |
|---|---|
| CANONICAL | **138** |
| REFERENCE | **12** |
| DEAD | **6** |
| Total tracked @ `76c54bc` | 156 |

**DELETE list (next chore PR):** `.github/workflows/migrate-adhoc.yml` (job done; standing `deploy.yml` migrate job supersedes it — §C) · `smartscore/scripts/find_weights_c.py` · `smartscore/scripts/find_weights_gpu.py` · `smartscore/scripts/find_weights_rust.py` · `smartscore/scripts/plots.py` · `smartscore/scripts/test_weights.py` (§B2; zero inbound evidence anywhere). Owner-decision cascade: `lib/data.csv`, `scripts/shared.py`, `scripts/calculate_accuracy.py`, `scripts/preview_email.py` (+ Rust `weight_testing.rs` export) only if the weight-research capability is formally retired.

**Method note:** all citations are `git grep`/`git show` hits against commit `76c54bc` in the `SmartScore-consolidated` worktree (read-only; no checkout switched, no commits made). This file was written untracked into the `SmartScore-backtrack` worktree (`feat/feed-fidelity`) at `smartscore/scripts/backtrack/TREE_DEFENSE.md` so it disturbs no checked-out runbook; `docs/tree_walkthrough.md` was not touched anywhere.
