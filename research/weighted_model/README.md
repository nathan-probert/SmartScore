# Weighted-average baseline

The original SmartScore predictor: a weighted average of normalised features
(gpg, five_gpg, hgpg, tgpg, otga, hppg x otshga, home), written in Rust, plus
the tools that searched for its weights. It ran in production as the
`MakePredictions` Lambda and, after the ML model took over `stat`, wrote only
`legacy_stat`. It was taken out of the pipeline in Dec 2026 and kept here as a
baseline in case weighted averages come back.

This folder is self-contained: it imports nothing from `smartscore/`, has its
own `pyproject.toml`, and is not built, tested or deployed by the main CI.

## Layout

| Path | What it is |
| --- | --- |
| `rust/` | The `make_predictions_rust` PyO3 crate: `predict`, `test_weights`, `generate_weight_permutations`, `WeightGenerator` |
| `baseline.py` | The normalisation bounds and the last weights that ran in prod |
| `shared.py` | Downloads `Player-Snapshots-{ENV}` from Supabase to `data/data.csv` and loads it |
| `find_weights_gpu.py` | Exhaustive weight search on the GPU (NVIDIA Warp) |
| `find_weights_rust.py` | The same search on the CPU through the Rust crate |
| `test_weights.py`, `calculate_accuracy.py`, `plots.py` | Score one weight set, compute pick accuracy, plot results |
| `test_rust.py` | Unit test for the compiled crate |

## Running

```bash
cd research/weighted_model
uv sync
uv run maturin develop -r --manifest-path rust/Cargo.toml   # builds make_predictions_rust into .venv
uv run pytest                                                # sanity-check the crate
ENV=prod uv run python find_weights_gpu.py                   # needs SUPABASE_URL + SUPABASE_SERVICE_ROLE_KEY
```

The scripts ask whether to re-download the data on each run. `data/` is
git-ignored.
