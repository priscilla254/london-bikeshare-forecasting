"""STUB: group docking stations into areas, the unit we forecast for.

Plan
----
- Forecast for ~20-40 *areas* of nearby stations, not individual docks.
  Single docks are noisy and sparse; areas are what an operator would act on.
  Dock-level forecasting is a stretch goal.
- Two candidate methods, to be compared before choosing:
  1. A regular lat/lon grid. Simple, needs no extra dependency, but cells
     cut through dense clusters and leave some cells nearly empty.
  2. K-means on station lat/lon (scikit-learn, in the `model` extra). Areas
     follow where stations actually are, but boundaries are less intuitive.
- The mapping must be stable over time: computed once from a reference
  snapshot and saved, so an area means the same stations in every backtest fold.
  Stations that appear later get assigned to the nearest existing area.

Chosen (provisional, 9 Dec 2026): k-means, `config.AREA_N_CLUSTERS = 30`. See the
"Areas" entry in docs/decisions.md and `scripts/explore.py` for the comparison.
"""

import pandas as pd


def assign_areas(stations: pd.DataFrame, n_areas: int = 30) -> pd.DataFrame:
    """Return `station_id -> area_id` for every station in `stations`."""
    raise NotImplementedError("Area grouping is not built yet (see module docstring).")
