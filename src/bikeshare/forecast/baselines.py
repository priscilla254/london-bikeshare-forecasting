"""The two baselines every model has to beat.

Both take the feature table from `features.build_features` and return, per row,
a probability that the area will be empty (or full) 1 hour later, so they are
scored exactly like the models.

- `persistence`: "in an hour it will be as it is now". Very hard to beat at a
  1-hour horizon: an area keeps its state ~97% of the time (docs/decisions.md).
  But it can never warn about a *new* shortage, which is what an operator needs.
- `same_hour_last_week`: "it will be as it was this time last week". Captures the
  weekly commute rhythm, but not today's weather or events.

Both predict exactly 0 or 1. That is honest for these rules, but log loss punishes
a confident miss without limit, so the backtest clips probabilities before scoring
(see `forecast/backtest.py`). Where the input is unknown (a gap, or less than a
week of history) the prediction is missing; the backtest scores every method on
the same rows, so a baseline can't look better by skipping hard ones.
"""

from collections.abc import Callable

import pandas as pd

TARGETS = ("empty", "full")


def _check(target: str) -> None:
    if target not in TARGETS:
        raise ValueError(f"target must be one of {TARGETS}, got {target!r}")


def _as_probability(state: pd.Series) -> pd.Series:
    """Nullable boolean -> float 0.0 / 1.0, keeping missing as NaN."""
    return state.astype("boolean").astype("Float64").astype(float)


def persistence(features: pd.DataFrame, target: str = "empty") -> pd.Series:
    """P(area empty/full in 1 hour) = 1 if it is now, else 0."""
    _check(target)
    return _as_probability(features[f"is_{target}"]).rename(f"persistence_{target}")


def same_hour_last_week(features: pd.DataFrame, target: str = "empty") -> pd.Series:
    """P(area empty/full in 1 hour) = its state at that moment last week.

    We predict t + 1h, so the matching moment is t + 1h - 7d, not t - 7d: the
    feature `last_week_<target>_1h_ahead` (see `features.add_last_week`).
    """
    _check(target)
    return _as_probability(features[f"last_week_{target}_1h_ahead"]).rename(
        f"same_hour_last_week_{target}"
    )


# Name -> function, so the backtest can loop over every baseline.
BASELINES: dict[str, Callable[[pd.DataFrame, str], pd.Series]] = {
    "persistence": persistence,
    "same_hour_last_week": same_hour_last_week,
}
