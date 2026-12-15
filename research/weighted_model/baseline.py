"""The weighted-average baseline: the normalisation bounds and the last weights
the production pipeline ran with before the Rust predictor was retired from
prod (Dec 2026). Copied out of smartscore/service.py (get_min_max) and
smartscore/constants.py (WEIGHTS) so this folder has no import into the app.
"""

# Normalisation bounds for each feature (hard-coded, as in production).
MIN_MAX = {
    "gpg": {"min": 0.0, "max": 2.0},
    "hgpg": {"min": 0.0, "max": 2.0},
    "five_gpg": {"min": 0.0, "max": 2.0},
    "tgpg": {"min": 0.0, "max": 4.0},
    "otga": {"min": 0.0, "max": 4.0},
    "otshga": {"min": 0.0, "max": 1.12},
    "hppg": {"min": 0.0, "max": 0.314},
}

# Last weights deployed to the MakePredictions Lambda (wrote `legacy_stat`).
WEIGHTS = {
    "gpg": 0.190,
    "five_gpg": 0.060,
    "hgpg": 0.600,
    "tgpg": 0.110,
    "otga": 0.040,
    "hppg_otshga": 0.000,
    "is_home": 0.000,
}


def get_min_max():
    """Return a copy of the normalisation bounds (same shape as the old service.get_min_max)."""
    return {feature: dict(bounds) for feature, bounds in MIN_MAX.items()}
