"""Static configuration: platforms, thresholds, paths."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("QDEALS_DATA", ROOT / "data"))
DB_PATH = Path(os.environ.get("QDEALS_DB", DATA_DIR / "qdeals.sqlite3"))


@dataclass(frozen=True)
class Platform:
    id: str
    name: str
    color: str  # chart series colour (fixed categorical slot, follows the platform)


PLATFORMS: dict[str, Platform] = {
    p.id: p
    for p in [
        Platform("blinkit", "Blinkit", "#257de0"),
        Platform("zepto", "Zepto", "#f47230"),
        Platform("instamart", "Swiggy Instamart", "#00b894"),
        Platform("bigbasket", "BigBasket (BB Now)", "#f2a600"),
        Platform("flipkart_minutes", "Flipkart Minutes", "#ee7fac"),
        Platform("amazon_now", "Amazon Now", "#008a17"),
        Platform("jiomart", "JioMart", "#6a4ce2"),
    ]
}


# ---------------------------------------------------------------- analytics
# Minimum history before we trust "all-time low" / anomaly verdicts.
MIN_HISTORY_POINTS = 6
MIN_HISTORY_DAYS = 3

# A listing is "at all-time low" if current <= historic min * (1 + ATL_TOLERANCE).
ATL_TOLERANCE = 0.0

# Mispricing (glitch) detection.
GLITCH_MAX_RATIO = 0.55        # current unit price <= 55% of reference => candidate
GLITCH_ROBUST_Z = -4.0         # and robust z-score of log-price below this
GLITCH_MIN_REFERENCES = 1      # need own history or at least one other platform

# Prediction horizon (days) for "chance of a lower price soon".
PREDICT_HORIZON_DAYS = 7
PREDICT_MIN_DROP = 0.03        # a "lower price" must be at least 3% lower
