"""STUB: walk-forward (rolling-origin) backtest.

Plan: train on everything up to day D, predict day D+1, move forward a day,
repeat. Report metrics per fold and overall (e.g. Brier score, log loss,
precision/recall for "area will be empty"), always next to both baselines.

TODO: fill after backtest. No metrics are reported anywhere until this runs.
"""

import pandas as pd


def walk_forward(features: pd.DataFrame, min_train_days: int = 14) -> pd.DataFrame:
    """Return one row of metrics per fold, for each model and baseline."""
    raise NotImplementedError("Backtest is not built yet.")
