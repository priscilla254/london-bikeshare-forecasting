"""STUB (SIMULATED experiment): inject a known treatment effect into real data.

The injected effect is chosen by us, so any "result" only shows whether the
analysis recovers an effect we planted. It says nothing about real riders.
"""

import pandas as pd


def inject_effect(area_hours: pd.DataFrame, assignment: pd.Series, effect: float) -> pd.DataFrame:
    """Return a copy where treated area-hours are less likely to have no bikes."""
    raise NotImplementedError("Simulation is not built yet.")
