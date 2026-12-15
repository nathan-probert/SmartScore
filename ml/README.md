# SmartScore ML

The ML side of SmartScore: the nightly feature ledger, the daily picks that
fill `stat` on `Picks-{ENV}`, model training, and the offline tools that built
the historical store. It runs from `.github/workflows/ml-picks.yml`, not from the
Lambda stack, and talks to the rest of SmartScore only through Supabase.

Nothing on the live path imports from `smartscore/`: `ml_config.py` holds its
own Supabase client and `name_keys.py` its own copy of the player-name join key.
The one remaining link is a lazy import of `smartscore/nhl_lineups.py` inside
the offline `snapshot_projected.py` (it reuses the lineup scrapers). It has to be
vendored or dropped before this folder moves into the SmartScoreML repo.

| Live path (run by `ml-picks.yml`) | Role |
| --- | --- |
| `backfill_missing_days.py` | Nightly: pull the ledger, backfill missed days |
| `publish_daily_features.py` | Nightly: publish `ML-Daily-Features-prod` |
| `run_daily_picks.py` | Per slate: score the slate, write `stat` |
| `ml_ledger.py`, `ml_history_store.py`, `model.py`, `lineup_project.py`, `nhl_client.py`, `team_map.py` | Imported by the three above |
| `train_export.py` | Owner-run training and artifact upload |

Everything else (`local_store.py`, `reconstruct.py`, `fidelity_tracker.py`,
`validate.py`, `publish_shot_cols.py`, `topup_raw_game_cols.py`,
`snapshot_projected.py`, `daily_sanity.py`, `run_background.py`, ...) is offline
tooling. Several of these still name the backtrack tables dropped in the Nov 2026
cutover (#159).

Tests live in `ml/tests/` and run with the main suite (`make test`).
Runbooks: `MODEL_NOTES.md`, `DAILY_DATA_RUNBOOK.md`, `FEED_FIDELITY_RUNBOOK.md`,
`PROJECTED_LINEUP_RUNBOOK.md` here, plus `docs/ml-picks-runbook.md` and
`docs/ml-ledger-runbook.md`.
