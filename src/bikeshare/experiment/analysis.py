"""STUB (SIMULATED experiment): estimate the effect and check the method.

Plan: difference in the share of empty area-hours with a cluster-robust
confidence interval; CUPED using pre-period behaviour as a covariate; A/A tests
to confirm the false-positive rate is about alpha; a peeking demo.
"""

import pandas as pd


def estimate_effect(area_hours: pd.DataFrame, use_cuped: bool = True) -> dict:
    """Return the effect estimate, its confidence interval and p-value."""
    raise NotImplementedError("Analysis is not built yet.")
