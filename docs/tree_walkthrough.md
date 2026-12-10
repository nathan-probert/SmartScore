# Tree walkthrough: `data/ml/`, `docs/`, and the backtrack experiment scripts

Analysis prepared for the PR #138 review (2026-10-24). Read-only audit; no files
moved here. Inventoried against `feat/supabase-spec` (PR #138 head) and
`origin/main` via `git diff main...feat/supabase-spec --name-status` and
`git show <ref>:<path>` — no branch checked out or changed. Repo history value:
**experiment scripts are recorded, not deleted** (MODEL_NOTES.md is the committed
V-log of every tried experiment); the proposal below only *relocates* files.

## 1. "What is the ml directory?"

There is **no `smartscore/ml/` or `scripts/ml/`**. The only `ml` directory in
the PR tree is **`data/ml/`** — five committed CSV *dataset artifacts* from the
V16-PBP experiment (`d8b2ef5`, "V16-pbp: pass-context first-party xG proxy"):

| file | what it is | disposition |
|---|---|---|
| `data/ml/pbp_shots.csv` | one row per shot event (game_id, x/y, distance/angle, pass-context proxies) scraped from the NHL gamecenter PBP feed | ARCHIVE (experiment cache) |
| `data/ml/pbp_player_game.csv` | same feed aggregated one row per (game, player): attempts, SOG, goals, one-touch/rebound/HD/slot relatives | ARCHIVE (experiment cache) |
| `data/ml/oof_v16_base_seed1.csv` | pooled out-of-fold ensemble scores, seed 1, **baseline** arm (the 29.41% seed) | KEEP-ish: reproducibility record |
| `data/ml/oof_v16_pbp_seed1.csv` | OOF scores seed 1 with PBP features (the rejected arm) | ARCHIVE |
| `data/ml/oof_v16_pbp_seed3.csv` | OOF scores seed 3 with PBP features (rejected arm) | ARCHIVE |

One paragraph: `data/ml/` is the **training-data and OOF-score cache for the
backtrack model experiments**, not a code directory. `exp_pbp.py` consumes
`pbp_shots.csv`/`pbp_player_game.csv` (built by the sibling `fetch_pbp.py`);
`model.py --model ensemble --model-file` / `score_oof.py`-style scripts emit and
re-score the `oof_v16_*.csv` files. All of it belongs to experiment **V16-pbp
and the seed-bagged baseline**, both of which are *rejected/not adopted* per the
V-log (pass-context xG lost by −0.158/−0.127pp). It is not dead code (nothing
imports these CSVs at runtime), but it is experiment residue that supports the
recorded numbers. Proposed home: rename nothing, move to
`data/ml/archive/` (or `experiments/`) in the hygiene PR — the path `data/ml/`
itself is fine if labeled. If the owner wants a smaller tree: the two `oof_*pbp*`
scores and the `exp_v16_*` log/CSV files are the deletable-in-spirit ones
(archive-able; never delete per MODEL_NOTES policy).

## 2. `docs/` inventory (one line per file)

Origin/main has only `docs/lineup_schedule_plan.md`; all the crowding is on the
PR branch (`feat/supabase-spec`), which is identical to `feat/feed-fidelity`
here and to `0d98cda..edebc17` history for the lambda doc.

| file (branch) | type | what it does | added | verdict / proposed home |
|---|---|---|---|---|
| `docs/lineup_schedule_plan.md` (main) | doc | planning note for the mid-morning projections-phase schedule change (#134) | pre-existing | KEEP in docs/ |
| `docs/backtrack_audit.py` (feat/supabase-spec) | **script** | standalone pick-evaluation audit: reproduces the 30.36% LGBM claim and flags the same-game lineup leakage (superseded headline) | `0f51f75` | MOVE → `scripts/backtrack/` (it's executable, referenced by MODEL_NOTES "Audit:" line) |
| `docs/backtrack_ablation.py` (feat/supabase-spec) | **script** | LGBM ablation dropping lookahead `lineup_unit`/`pp_unit` (+ optional `--drop-goalie`) | `bbb3bf2` | MOVE → `scripts/backtrack/` |
| `docs/backtrack_model_audit.md` (feat/supabase-spec) | doc | audit write-up pairing the two scripts above; documents the V6 leakage correction | `bbb3bf2` | KEEP in docs/ (true documentation) |
| `docs/backtrack_pre2017_runbook.md` (feat/supabase-spec) | doc | runbook for ingesting the 2013-17 seasons as pointwise training rows (no Tims challenge groups) | `7b4325c` | KEEP in docs/ (or merge into MODEL_NOTES later; it's a doc) |
| `docs/supabase_shot_columns.md` (feat/supabase-spec) | doc | **the PR #138 spec itself**: 16 new columns on Player-Snapshots-backtrack, 42-feature ledger, backfill cost | `e2bfc03` | KEEP in docs/ |
| `docs/aws-predict-lambda-runbook.md` (feat/aws-relambda, `0d98cda`/`edebc17`) | doc | deploy/day-of runbook for the predict-only MLPicks-{ENV} Lambda | `0d98cda` | KEEP in docs/ — it IS the doc for that feature branch |

So the "many files in docs/" complaint is really **two Python scripts parked in
docs/** (`backtrack_audit.py`, `docs/backtrack_ablation.py`); the rest are
genuine docs and the count is five.

## 3. `scripts/backtrack/` inventory

### Tracked on origin/main (the steady-state, canonical 10)

Every one of these is load-bearing and referenced by the `backtrack-*` Makefile
targets — **KEEP all**, none overlap; they are the pipeline legs
(crawl → store → derive → reconstruct → publish → validate).

| file | purpose | status | disposition |
|---|---|---|---|
| `nhl_client.py` | game-log HTTP client with disk cache (~10k reqs/run — the crawl leg) | active | KEEP (canonical) |
| `tims_client.py` | fetches historical tims pick-groups (1-3) via `/api/history` — labels | active | KEEP |
| `goalie_client.py` | starting-goalie table scrape + opponent-starter denormalization back to 2023-10-10 | active | KEEP |
| `lineup_reconstruct.py` | rebuild projected lineups from shiftcharts (no archive exists upstream — V10) | active | KEEP |
| `local_store.py` | the derived-table engine / raw store; `publish()` writes snapshot rows (617,310 rows) | active | KEEP |
| `reconstruct.py` | reconstruct season-to-date stats from game logs into Supabase (the main entry point) | active | KEEP |
| `team_map.py` | place-name ("New York") → abbrev (NYR/NYI) mapping; the reason club abbrev cols are specced in PR #138 | active | KEEP |
| `validate.py` | compares reconstructed features against Player-Snapshots rows (three failed SQL-join attempts motivated this) | active | KEEP |
| `dump_store.py` | exports gzipped per-season SQL dumps committed to `data/dumps/` | active | KEEP |
| `run_background.py` | detached-process wrapper for the ~30-min season crawl (PID/log files) | active | KEEP |

### Experiment scripts (tracked on feat/supabase-spec; every one is in the V-log as **REJECTED** — all "record" value, no production value)

| file | purpose (one line) | V-log verdict | disposition |
|---|---|---|---|
| `model.py` | trains/ranks the goal-probability ensemble (ensemble default, 29.71%) and is the spec-basis of PR #138's 16 columns | ACTIVE — default model, canonical | KEEP (canonical) |
| `fetch_pbp.py` | pulls PBP per 2021-22+ game → `data/ml/pbp_shots.csv` + `pbp_player_game.csv` | V16-pbp rejected | ARCHIVE → `scripts/backtrack/archive/` (keep, feeds the committed `data/ml/` CSVs) |
| `exp_pbp.py` | pass-context per-shot xG proxy experiment | rejected (−0.158/−0.127pp) | ARCHIVE |
| `exp_calib.py` | diagnostics on saved OOF + confident-miss competitor swap | rejected (p=0.51/0.78) | ARCHIVE |
| `exp_embed.py` | ALS latent player factors | **INVALID — leakage**, UNTESTED idea, retry documented | ARCHIVE (keep: retry spec lives here) |
| `exp_exposure.py` | prior-xG/60 × projected-TOI product (the "one never-tried combo") | rejected (p=0.80/0.95) | ARCHIVE |
| `exp_group3.py` | group-3 weighting / dedicated g3 ranker | rejected (all below paired base) | ARCHIVE |
| `exp_interact.py` | interaction-feature columns (home×form, rest×role, opp-relative) | rejected (mixed, McNemar n.s.) | ARCHIVE |
| `lineup_project.py` | probabilistic prior-games lineup projector (V9 stage 3) | rejected (mixed) — but feeds V11 fidelity analysis | ARCHIVE |
| `snapshot_projected.py` | snapshots pre-game projected lineups WITH units into Player-Snapshots (V16 collect-fix) | ACTIVE — this is forward data collection, a stated data priority | KEEP (canonical) |
| `fidelity_tracker.py` | nightly unit-match tracker of daily-build projections vs backtrack actuals (c82b2e7) | ACTIVE — the feed-fidelity product | KEEP (canonical) |
| `train_export.py` (on feat/feed-fidelity & aws-relambda) | builds the MLPicks artifact for the AWS predict Lambda (0d98cda) | ACTIVE (feat/aws-relambda) | KEEP (canonical) |

Supporting record files (tracked): `MODEL_NOTES.md` (the V-log source of truth —
KEEP), `notes_v16_{audit,calib,embed,exposure,group3,interact,pbp}.md`,
`v16_group3_numbers.md`, `FEED_FIDELITY_RUNBOOK.md`, `PROJECTED_LINEUP_RUNBOOK.md`
(all KEEP — per-experiment notebooks, exactly what MODEL_NOTES cites),
`exp_v16_*{results,perfold,mcnemar}.csv` and `exp_v16_*seed{1,3}.log` (9 files —
run outputs backing the rejected table; ARCHIVE → `scripts/backtrack/archive/`
or better `data/ml/`).

### Untracked experiment files seen in the working tree (feat/feed-fidelity checkout)

| file | one line | disposition |
|---|---|---|
| `daily_sanity.py` | read-only morning sanity check of the day-of data pipeline (3 questions: crawl current? etc.) — newer than DAILY_DATA_RUNBOOK | KEEP — commit it alongside its runbook |
| `DAILY_DATA_RUNBOOK.md` | operational ordering doc for the daily capture; §6 schedule explicitly "proposed, not installed" | KEEP — needs owner sign-off per its own header, then commit |
| `score_oof.py` | re-scores saved V16-calib OOF CSVs via model.daily_picks import (no refit) | ARCHIVE (belongs with exp_calib's record) |
| `score_embed_oof.py` | re-scores the V16-embed OOF from disk | ARCHIVE |
| `exp_v16_perfold_*.csv` (6) + `exp_v16_picks_*.pkl` (~44) | per-fold breaks and per-pick dumps from rejected V16 runs; smoke-test outputs | These are run artifacts — gitignore them (`smartscore/scripts/backtrack/exp_v16_*` pattern) rather than commit or archive; the .pkl files especially are binary residue, and the record lives in the rejected table. Add picks/OOF canonical CSVs for seeds 0/1/3 under `data/ml/` only if the owner wants the numbers reproducible without reruns (they already are via MODEL_NOTES numbers + committed data/ml OOF files). |

## 4. PR #138 verbosity — proposed replacement body

Current body is ~450 words of dense bullets; the full detail has already been
extracted into `docs/supabase_shot_columns.md`, so the body can be three
sentences:

> Adds a decision-table spec for the 16 columns (`shot_features()` ports,
> club/opponent abbreviations) needed to train and predict entirely in-cloud on
> the AWS free tier, all on `Player-Snapshots-backtrack-{ENV}` keyed by the
> existing `(date, player_id)` PK — no key or schema changes elsewhere, and no
> code changes in this PR. Backfill is a one-shot 617,310-row upsert
> (500-row batches on `(date, player_id)`), with ~250 incremental rows/day
> riding the existing daily publish. Full column-by-column ledger, migration
> sketch, and gotchas are in `docs/supabase_shot_columns.md`.

## 5. Staged proposal — single follow-up "chore: repo hygiene" PR

Contains file moves/renames, doc rewrites, gitignore additions. **No content
deletions** — archive, never delete (reproducibility is a documented MODEL_NOTES
value).

1. `docs/backtrack_audit.py`, `docs/backtrack_ablation.py` →
   `smartscore/scripts/backtrack/` (git-tracked moves, reference fixes in
   MODEL_NOTES `Audit:` line and `docs/backtrack_model_audit.md`).
2. `exp_pbp, exp_calib, exp_embed, exp_exposure, exp_group3, exp_interact,
   fetch_pbp, lineup_project, exp_v16_*.csv, exp_v16_*.log` →
   `smartscore/scripts/backtrack/archive/` (subdir keeps `git log --follow`
   and MODEL_NOTES references intact). `score_oof.py`/`score_embed_oof.py`
   join them when committed; `daily_sanity.py` + `DAILY_DATA_RUNBOOK.md` get
   committed at top level (canonical tools).
3. `data/ml/`: mark as experiment cache in MODEL_NOTES (one line) or move the
   `oof_v16_*pbp*` arm to `data/ml/archive/`; leave `pbp_*.csv` in place (they
   are the committed PBP dataset).
4. Replace the PR #138 body with the 3-sentence version in §4 (owner can edit
   the PR body directly, separate from this PR).
5. Add `.gitignore` entries for `exp_v16_*.pkl` / `exp_v16_perfold_*.csv` /
   `exp_v16_*seed_*.csv` run residue, and commit the curated subset only if
   the owner wants them in the record.
6. Update the two MODEL_NOTES references to the moved scripts in the same PR so
   `git grep` stays truthful.

Sequencing: land PR #138 (or its spec doc) first, hygiene second, so the moved
`docs/supabase_shot_columns.md` reference in the spec doesn't churn. Open
question for the owner: keep `docs/backtrack_pre2017_runbook.md` as a doc (it's
a genuine runbook) vs folding it into MODEL_NOTES — recommend keep, separate
concern from the hygiene PR.
