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

## The stats it used

This is the explanation that used to sit in the main README.

- **Goals per game (GPG):** the most telling stat for whether a player will score. It implicitly covers time on ice, shots per game, shooting percentage and so on.
- **Goals per game in the last 5 games (5GPG):** captures hot and cold streaks.
- **Historic goals per game (HGPG):** GPG over the last three seasons. Useful early in a season, when current GPG can be skewed.
- **Team goals per game (TGPG):** useful when a player has been traded.
- **Other team's goals against (OTGA):** the opponent's defensive strength, including its goalie. It varies by game, unlike the player's own GPG.
- **Home or away (Home):** picks up home/road scoring patterns.
- **Historic power play goals per game (HPPG):** over the last three seasons, since one season of PP goals is too few to trust. Combined with OTSHGA.
- **Other team's shorthanded goals against per game (OTSHGA):** how many PP goals the opponent allows. It implicitly covers penalty minutes and penalty kill percentage.

Left out because GPG already covers them: time on ice, shots per game, shooting percentage. Other team's penalty minutes is covered by OTSHGA.
