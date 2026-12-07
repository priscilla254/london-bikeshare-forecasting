"""STUB: models, simplest first.

Plan: a regularised logistic regression, then LightGBM. Both need the `model`
extra (`pip install -e ".[model]"`). Probabilities should be calibrated,
because the operator cares about "how likely is this area to run out".
"""

import pandas as pd


def fit(features: pd.DataFrame, target: pd.Series, kind: str = "logistic"):
    """Fit a model of the given kind ("logistic" or "lightgbm") and return it."""
    raise NotImplementedError("Models are not built yet.")
