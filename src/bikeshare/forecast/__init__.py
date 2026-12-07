"""STUB: forecast which areas will be empty or full 1 hour ahead.

Plan
----
- `baselines`: persistence ("same as now") and same-hour-last-week.
  A model only counts if it beats both.
- `model`: a simple regularised model first (e.g. logistic regression), then
  LightGBM. Both come from the optional `model` extra.
- `backtest`: walk-forward (rolling-origin) evaluation. Never random splits:
  shuffling time series leaks the future into training.

Results go in the README only after the backtest has actually been run.
"""
