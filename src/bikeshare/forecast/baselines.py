"""STUB: the two baselines every model has to beat."""

import pandas as pd


def persistence(features: pd.DataFrame) -> pd.Series:
    """Predict that each area's state in 1 hour equals its state now."""
    raise NotImplementedError("Baselines are not built yet.")


def same_hour_last_week(features: pd.DataFrame) -> pd.Series:
    """Predict each area's state from the same time one week earlier."""
    raise NotImplementedError("Baselines are not built yet.")
