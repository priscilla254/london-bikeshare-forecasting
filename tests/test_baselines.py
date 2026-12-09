"""Tests for the persistence and same-hour-last-week baselines."""

import numpy as np
import pandas as pd
import pytest

from bikeshare import features
from bikeshare.forecast import baselines

STATES = pd.array([True, False, pd.NA], dtype="boolean")


def table(**cols) -> pd.DataFrame:
    return pd.DataFrame({name: pd.array(v, dtype="boolean") for name, v in cols.items()})


def test_persistence_predicts_current_state():
    df = table(is_empty=STATES, is_full=[False, True, False])
    empty = baselines.persistence(df, "empty")
    assert empty.iloc[:2].tolist() == [1.0, 0.0]
    assert np.isnan(empty.iloc[2])  # unknown now -> no prediction
    assert baselines.persistence(df, "full").tolist() == [0.0, 1.0, 0.0]
    assert empty.name == "persistence_empty"
    assert empty.dtype == float


def test_same_hour_last_week_reads_last_weeks_matching_moment():
    df = table(last_week_empty_1h_ahead=STATES, last_week_full_1h_ahead=[True, True, True])
    empty = baselines.same_hour_last_week(df, "empty")
    assert empty.iloc[:2].tolist() == [1.0, 0.0] and np.isnan(empty.iloc[2])
    assert baselines.same_hour_last_week(df, "full").tolist() == [1.0, 1.0, 1.0]


def test_unknown_target_is_rejected():
    with pytest.raises(ValueError, match="target"):
        baselines.persistence(table(is_empty=STATES), "busy")


def test_registry_lists_both_baselines():
    assert set(baselines.BASELINES) == {"persistence", "same_hour_last_week"}


def test_last_week_feature_is_state_at_t_plus_1h_minus_7d():
    """The baseline must use t + 1h - 7d (what we predict, a week ago), not t - 7d."""
    times = pd.date_range("2026-12-01", periods=8 * 96, freq="15min", tz="UTC")
    grid = pd.DataFrame({"area_id": 0, "time": times})
    # The area is empty at exactly one moment: Tue 1 Dec 09:00.
    empty_at = pd.Timestamp("2026-12-01 09:00", tz="UTC")
    state = pd.array(grid["time"] == empty_at, dtype="boolean")
    grid["target_empty"] = pd.Series(state).shift(-4)  # state 1 hour later
    grid["target_full"] = grid["target_empty"]
    out = features.add_last_week(grid).set_index("time")["last_week_empty_1h_ahead"]
    # Predicting Tue 8 Dec 09:00 from 08:00: last week's 09:00 was empty.
    assert out.loc[pd.Timestamp("2026-12-08 08:00", tz="UTC")]
    assert not out.loc[pd.Timestamp("2026-12-08 09:00", tz="UTC")]
    assert out.loc[: pd.Timestamp("2026-12-07 23:45", tz="UTC")].isna().all()  # < 1 week
