"""Later-stage modules are stubs: they must import cleanly and refuse to run."""

import pandas as pd
import pytest

from bikeshare import areas, features
from bikeshare.experiment import analysis, power, simulate, switchback
from bikeshare.forecast import backtest, baselines, model

EMPTY = pd.DataFrame()

STUB_CALLS = [
    lambda: areas.assign_areas(EMPTY),
    lambda: features.build_features(EMPTY, EMPTY, EMPTY),
    lambda: baselines.persistence(EMPTY),
    lambda: baselines.same_hour_last_week(EMPTY),
    lambda: model.fit(EMPTY, pd.Series(dtype=float)),
    lambda: backtest.walk_forward(EMPTY),
    lambda: power.required_area_hours(0.1, 0.02, 0.05),
    lambda: simulate.inject_effect(EMPTY, pd.Series(dtype=int), 0.1),
    lambda: analysis.estimate_effect(EMPTY),
    lambda: switchback.assign_blocks(pd.Timestamp("2026-01-01"), pd.Timestamp("2026-01-02")),
]


@pytest.mark.parametrize("call", STUB_CALLS)
def test_stub_raises_not_implemented(call):
    with pytest.raises(NotImplementedError):
        call()
