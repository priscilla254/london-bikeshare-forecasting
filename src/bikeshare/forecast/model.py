"""Models that predict P(area empty / full in 1 hour), simplest first.

Step 1 (this file): regularised logistic regression. Step 2: LightGBM.
Both need the `model` extra (`pip install -e ".[model]"`).

How the logistic regression works
---------------------------------
For each row (one area at one 15-minute time) it adds up the features, each
multiplied by a learned weight, and squashes the total into a probability:

    P(empty in 1h) = 1 / (1 + exp(-(w1*x1 + w2*x2 + ... + b)))

A positive weight means "more of this makes a shortage more likely". The model is
linear in those weights, so every weight can be read off and explained
(`coefficients`). It can't learn interactions on its own (e.g. "rising emptiness
matters more at 8am"), which is what LightGBM adds later.

The pipeline (`fit`) runs four steps, learned on training rows only:
1. `prepare_features`: pick the model's columns as plain floats. Target columns
   can never get in (a guard raises if one is listed).
2. Missing values (e.g. no 1-week history yet) are filled with the training
   median, and a 0/1 "was missing" column is added, so the model can tell
   "unknown" from "typical".
3. Numbers are standardised (mean 0, std 1), so the penalty in step 4 treats
   every feature fairly and the weights are comparable.
4. Area and weekday become one-hot columns: each area gets its own baseline
   risk (Holborn runs out far more often than Notting Hill).
Then an L2-regularised logistic regression is fitted. The penalty (strength set by
`config.MODEL_LOGISTIC_C`, smaller = stronger) shrinks weights towards 0, which
stops the model leaning on noise when events are rare.

No class re-weighting: we want honest probabilities ("30% means 30%"), and
re-weighting the rare class would inflate them. Rarity is handled in scoring.
"""

import numpy as np
import pandas as pd

from bikeshare import config

TARGETS = ("empty", "full")

# Numeric inputs: the area's state now, its recent and weekly history, demand
# proxy, time of day and weather. All known at prediction time (features.py).
NUMERIC_FEATURES = [
    # state now
    "share_empty",
    "share_full",
    "fill",
    "n_in_service",
    # recent history and change
    "share_empty_lag_15m",
    "share_empty_lag_1h",
    "share_full_lag_15m",
    "share_full_lag_1h",
    "fill_lag_15m",
    "fill_lag_1h",
    "bikes_change_15m",
    "bikes_change_1h",
    # daily / weekly rhythm
    "share_empty_lag_1d",
    "share_full_lag_1d",
    "fill_lag_1d",
    "share_empty_lag_7d",
    "share_full_lag_7d",
    "fill_lag_7d",
    "last_week_empty_1h_ahead",
    "last_week_full_1h_ahead",
    # time of day (on a circle, so 23:00 and 00:00 are neighbours)
    "hour_sin",
    "hour_cos",
    # weather now and forecast for the next hour
    "temperature_c",
    "precipitation_mm",
    "wind_speed_kmh",
    "temperature_c_next_hour",
    "precipitation_mm_next_hour",
    "wind_speed_kmh_next_hour",
]
# Yes/no inputs, used as 0/1.
BOOLEAN_FEATURES = ["is_empty", "is_full", "is_weekend", "is_bank_holiday", "is_holiday_season"]
# Labels, one-hot encoded: each value gets its own weight.
CATEGORICAL_FEATURES = ["area_id", "day_of_week"]

FEATURE_COLUMNS = NUMERIC_FEATURES + BOOLEAN_FEATURES + CATEGORICAL_FEATURES


def _check_target(target: str) -> None:
    if target not in TARGETS:
        raise ValueError(f"target must be one of {TARGETS}, got {target!r}")


def _is_target_column(name: str) -> bool:
    """Columns that describe the future: never allowed as model inputs."""
    return name.startswith("target_") or name.endswith("_changes")


def prepare_features(features: pd.DataFrame) -> pd.DataFrame:
    """The model's input columns as plain floats (missing -> NaN).

    The feature table uses pandas nullable types (Int64, boolean, Float64);
    scikit-learn wants plain floats with NaN for missing.
    """
    leaked = [c for c in FEATURE_COLUMNS if _is_target_column(c)]
    if leaked:  # a guard against someone adding a future column to the list
        raise ValueError(f"target columns can't be features: {leaked}")
    missing = [c for c in FEATURE_COLUMNS if c not in features.columns]
    if missing:
        raise KeyError(f"feature table is missing columns: {missing}")
    return features[FEATURE_COLUMNS].astype("Float64").astype(float)


def training_rows(features: pd.DataFrame, target: str = "empty") -> tuple[pd.DataFrame, pd.Series]:
    """Rows usable for training or scoring: the target (1 hour later) is known.

    Returns (feature rows, y) with y as 0/1 ints. Rows near gaps or at the very
    end have no target and are dropped here, not imputed.
    """
    _check_target(target)
    known = features[f"target_{target}"].notna()
    rows = features[known]
    return rows, rows[f"target_{target}"].astype(int)


def _logistic_pipeline():
    from sklearn.compose import ColumnTransformer
    from sklearn.impute import SimpleImputer
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import Pipeline
    from sklearn.preprocessing import OneHotEncoder, StandardScaler

    numeric = Pipeline(
        [
            # Fill gaps with the training median, and add a 0/1 "was missing"
            # column for every feature that had gaps in training. A feature with
            # no values at all in training (e.g. 7-day lags in week 1) is kept as
            # a constant rather than silently dropped, so the inputs never change.
            (
                "impute",
                SimpleImputer(strategy="median", add_indicator=True, keep_empty_features=True),
            ),
            ("scale", StandardScaler()),
        ]
    )
    categorical = Pipeline(
        [
            ("impute", SimpleImputer(strategy="most_frequent")),
            # An area or weekday unseen in training gets all zeros, not an error.
            ("onehot", OneHotEncoder(handle_unknown="ignore")),
        ]
    )
    prep = ColumnTransformer(
        [
            ("num", numeric, NUMERIC_FEATURES + BOOLEAN_FEATURES),
            ("cat", categorical, CATEGORICAL_FEATURES),
        ]
    )
    clf = LogisticRegression(C=config.MODEL_LOGISTIC_C, max_iter=2000)
    return Pipeline([("prep", prep), ("clf", clf)])


def fit(features: pd.DataFrame, y: pd.Series, kind: str = "logistic"):
    """Fit a model on feature rows and 0/1 targets; returns a fitted pipeline.

    Use `training_rows` first, and only ever pass rows from *before* the period
    you will predict (the walk-forward backtest does this).
    """
    if kind == "lightgbm":
        raise NotImplementedError("LightGBM comes after the logistic regression.")
    if kind != "logistic":
        raise ValueError(f"unknown model kind {kind!r}")
    if pd.Series(y).nunique() < 2:
        raise ValueError("training data needs both outcomes (some 0s and some 1s)")
    return _logistic_pipeline().fit(prepare_features(features), np.asarray(y))


def predict_proba(model, features: pd.DataFrame) -> pd.Series:
    """P(target = 1) for each row, indexed like `features`."""
    p = model.predict_proba(prepare_features(features))[:, 1]
    return pd.Series(p, index=features.index, name="p")


def coefficients(model) -> pd.DataFrame:
    """The fitted weights, largest effect first: the model explained.

    Weights are on standardised inputs, so their sizes are comparable: +1.0 means
    one standard deviation more of that feature multiplies the odds by e^1 = 2.7.
    """
    names = model.named_steps["prep"].get_feature_names_out()
    weights = model.named_steps["clf"].coef_[0]
    table = pd.DataFrame({"feature": names, "weight": weights})
    table["feature"] = table["feature"].str.replace(r"^(num|cat)__", "", regex=True)
    table["odds_ratio"] = np.exp(table["weight"])
    order = table["weight"].abs().sort_values(ascending=False).index
    return table.loc[order].reset_index(drop=True)
