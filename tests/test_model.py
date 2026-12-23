"""Tests for the logistic regression model on synthetic feature tables."""

import numpy as np
import pandas as pd
import pytest

from bikeshare.forecast import model

pytest.importorskip("sklearn")


def fake_features(n: int = 2000, seed: int = 0) -> pd.DataFrame:
    """A feature table with every model column, in the real nullable dtypes.

    The outcome is driven by `share_empty` (strongly) and rain (negatively), so
    a working model must rank those features first. Everything else is noise.
    """
    rng = np.random.default_rng(seed)
    df = pd.DataFrame({c: rng.normal(size=n) for c in model.NUMERIC_FEATURES})
    df["share_empty"] = rng.uniform(0, 0.6, n)
    df["precipitation_mm"] = rng.exponential(1.0, n)
    for c in model.BOOLEAN_FEATURES:
        df[c] = pd.array(rng.random(n) < 0.2, dtype="boolean")
    df["area_id"] = pd.array(rng.integers(0, 5, n), dtype="Int64")
    df["day_of_week"] = rng.integers(0, 7, n)
    # No weekly history yet: the 7-day lags are entirely missing, as in week 1.
    for c in ["share_empty_lag_7d", "share_full_lag_7d", "fill_lag_7d"]:
        df[c] = pd.array([pd.NA] * n, dtype="Float64")
    logit = 12 * (df["share_empty"] - 0.3) - 1.0 * df["precipitation_mm"]
    y = rng.random(n) < 1 / (1 + np.exp(-logit))
    df["target_empty"] = pd.array(y, dtype="boolean")
    df["target_full"] = pd.array(rng.random(n) < 0.1, dtype="boolean")
    df["empty_changes"] = pd.array(rng.random(n) < 0.05, dtype="boolean")
    return df


@pytest.fixture(scope="module")
def fitted():
    df = fake_features()
    X, y = model.training_rows(df, "empty")
    return model.fit(X, y), df


def test_feature_list_has_no_target_columns():
    assert not [c for c in model.FEATURE_COLUMNS if model._is_target_column(c)]


def test_prepare_features_gives_plain_floats():
    X = model.prepare_features(fake_features(50))
    assert list(X.columns) == model.FEATURE_COLUMNS
    assert (X.dtypes == "float64").all()
    assert X["share_empty_lag_7d"].isna().all()  # missing stays missing (NaN)


def test_prepare_features_names_missing_columns():
    with pytest.raises(KeyError, match="hour_sin"):
        model.prepare_features(fake_features(10).drop(columns="hour_sin"))


def test_training_rows_drop_unknown_targets():
    df = fake_features(100)
    df.loc[:9, "target_empty"] = pd.NA
    X, y = model.training_rows(df, "empty")
    assert len(X) == 90 and len(y) == 90
    assert set(y.unique()) <= {0, 1}


def test_unknown_target_or_kind_is_rejected():
    df = fake_features(50)
    with pytest.raises(ValueError, match="target"):
        model.training_rows(df, "busy")
    with pytest.raises(ValueError, match="kind"):
        model.fit(*model.training_rows(df), kind="forest")
    with pytest.raises(NotImplementedError):
        model.fit(*model.training_rows(df), kind="lightgbm")


def test_fit_needs_both_outcomes():
    df = fake_features(50)
    df["target_empty"] = pd.array([False] * 50, dtype="boolean")
    with pytest.raises(ValueError, match="both outcomes"):
        model.fit(*model.training_rows(df))


def test_probabilities_are_valid_and_follow_the_signal(fitted):
    m, _ = fitted
    test = fake_features(1000, seed=1)  # fresh rows, never seen in training
    p = model.predict_proba(m, test)
    assert p.between(0, 1).all()
    assert p.index.equals(test.index)
    y = test["target_empty"].astype(bool)
    assert p[y].mean() > p[~y].mean() + 0.3  # clearly separates the outcomes


def test_model_finds_the_features_that_matter(fitted):
    m, _ = fitted
    coefs = model.coefficients(m)
    top2 = coefs["feature"].head(2).tolist()
    assert "share_empty" in top2 and "precipitation_mm" in top2
    w = coefs.set_index("feature")["weight"]
    assert w["share_empty"] > 0 and w["precipitation_mm"] < 0
    assert np.allclose(coefs["odds_ratio"], np.exp(coefs["weight"]))


def test_feature_missing_from_all_training_rows_is_kept_not_dropped(fitted):
    m, _ = fitted
    names = set(model.coefficients(m)["feature"])
    assert "share_empty_lag_7d" in names  # all-NaN in training, still an input


def test_unseen_area_and_missing_values_at_prediction_time(fitted):
    m, _ = fitted
    test = fake_features(20, seed=2)
    test["area_id"] = pd.array([99] * 20, dtype="Int64")  # area not in training
    test["temperature_c"] = pd.array([pd.NA] * 20, dtype="Float64")
    p = model.predict_proba(m, test)
    assert p.notna().all()
