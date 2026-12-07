"""STUB: turn stored snapshots into a model-ready table, one row per area per time step.

Plan
----
- Resample to a regular 15-minute grid per area. Snapshots arrive irregularly
  (GitHub cron is best-effort), so each grid point takes the latest snapshot at
  or before it, with a limit on how stale that snapshot may be.
- Aggregate stations to areas: total bikes, empty docks, docks, share of
  stations empty / full.
- "Demand" proxy: net change in bikes per area per interval. The feed is an
  availability snapshot, not trip data, so true demand is not observed.
- Lags: bikes available now, 15 min, 1 h ago; same time yesterday and last week.
- Calendar: hour of day, day of week, weekend, UK bank holidays.
- Weather: join hourly weather by hour. Each weather fetch is a stored
  "vintage", so use the latest `fetched_at` per hour that was available *at
  prediction time* (no peeking at later forecasts or observations).
- Target: whether the area is empty or full 1 hour ahead (3 hours as a second
  horizon if time allows).
- Every feature must be computable using only data available at prediction
  time; the walk-forward backtest relies on this.
"""

import pandas as pd


def build_features(tfl: pd.DataFrame, weather: pd.DataFrame, areas: pd.DataFrame) -> pd.DataFrame:
    """Return one row per (area_id, timestamp) with features and targets."""
    raise NotImplementedError("Feature building is not built yet (see module docstring).")
