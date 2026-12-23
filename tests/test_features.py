"""Tests for the feature table: grid, lags, calendar, weather and no look-ahead."""

import pandas as pd
import pytest

from bikeshare import features, targets
from tests.test_targets import STATION_MAP, snapshot

T0 = pd.Timestamp("2026-12-09 08:00", tz="UTC")


def at(minutes: float) -> pd.Timestamp:
    return T0 + pd.Timedelta(minutes=minutes)


def tfl_series(offsets, empty_from=None):
    """Snapshots at minute offsets; area 0 empty (3 of 10 stations) from `empty_from`."""
    snaps = []
    for m in offsets:
        empty = empty_from is not None and m >= empty_from
        snaps.append(snapshot(at(m), bikes={"A0": 0, "A1": 0, "A2": 0} if empty else {}))
    return pd.concat(snaps, ignore_index=True)


def weather_fetch(fetched_minutes, temps_by_hour):
    """One weather fetch: {hour offset from T0: temperature}."""
    return pd.DataFrame(
        {
            "fetched_at": at(fetched_minutes),
            "time": [T0 + pd.Timedelta(hours=h) for h in temps_by_hour],
            "temperature_c": list(temps_by_hour.values()),
            "precipitation_mm": 0.0,
            "wind_speed_kmh": 10.0,
        }
    )


def grid_for(tfl):
    return features.area_grid(targets.area_states(tfl, STATION_MAP))


def row(df, area_id, time):
    match = df[(df["area_id"] == area_id) & (df["time"] == time)]
    assert len(match) == 1
    return match.iloc[0]


# --- grid ------------------------------------------------------------------------


def test_grid_uses_latest_snapshot_at_or_before_each_time():
    grid = grid_for(tfl_series([1, 16, 31], empty_from=16))
    assert grid["time"].tolist()[:2] == [at(15), at(30)]  # grid spans 08:15-08:30
    first = row(grid, 0, at(15))
    assert first["snapshot_time"] == at(1)  # not the 08:16 one, which is in the future
    assert first["snapshot_age_minutes"] == 14
    assert not first["is_empty"]
    assert row(grid, 0, at(30))["is_empty"]  # from 08:16


def test_grid_leaves_a_gap_rather_than_using_old_data():
    grid = grid_for(tfl_series([1, 61]))  # a missed run between
    assert pd.isna(row(grid, 0, at(30))["snapshot_time"])  # 29 min old: too stale
    assert pd.isna(row(grid, 0, at(30))["is_empty"])


def test_duplicate_snapshots_collapse_to_one_grid_row():
    grid = grid_for(tfl_series([1, 15, 15.5, 31]))  # two triggers 30 s apart
    assert not grid.duplicated(["area_id", "time"]).any()
    assert row(grid, 0, at(30))["snapshot_time"] == at(15.5)


def test_grid_is_complete_for_every_area():
    grid = grid_for(tfl_series([1, 61]))
    assert len(grid) == 2 * 4  # 2 areas x (08:15, 08:30, 08:45, 09:00)


# --- lags ------------------------------------------------------------------------


def test_lags_are_exact_grid_steps():
    grid = features.add_lags(grid_for(tfl_series(range(0, 121, 15), empty_from=60)))
    r = row(grid, 0, at(120))
    assert r["share_empty"] == pytest.approx(0.3)
    assert r["share_empty_lag_1h"] == pytest.approx(0.3)  # 09:00 was already empty
    assert row(grid, 0, at(75))["share_empty_lag_1h"] == 0  # 08:15 wasn't
    assert row(grid, 0, at(60))["bikes_change_15m"] == -15  # 3 stations lost 5 bikes
    assert pd.isna(r["share_empty_lag_1d"])  # not a day of history yet


def test_lags_never_cross_areas():
    grid = features.add_lags(grid_for(tfl_series([0, 15])))
    # The first grid row of area 1 must not take area 0's last value as its lag.
    assert pd.isna(row(grid, 1, at(0))["share_empty_lag_15m"])


# --- calendar --------------------------------------------------------------------


def test_calendar_uses_london_time():
    df = pd.DataFrame({"time": pd.to_datetime(["2026-12-25 12:00", "2026-07-01 12:00"], utc=True)})
    cal = features.add_calendar(df)
    assert cal["hour"].tolist() == [12, 13]  # GMT in winter, BST in summer
    assert cal["is_bank_holiday"].tolist() == [True, False]
    assert cal["day_of_week"].tolist() == [4, 2]  # Friday, Wednesday


def test_bank_holiday_is_by_london_date():
    # 23:30 UTC on 30 Aug 2026 is 00:30 BST on 31 Aug, the summer bank holiday.
    times = pd.Series(pd.to_datetime(["2026-08-30 23:30"], utc=True))
    assert features.bank_holidays(times).tolist() == [True]


def test_period_labels():
    times = pd.to_datetime(
        [
            "2026-12-16 12:00",  # Wednesday
            "2026-12-12 12:00",  # Saturday
            "2026-12-18 12:00",  # Friday, last school day: still a working day
            "2026-12-19 12:00",  # Saturday before the break: an ordinary weekend
            "2026-12-21 12:00",  # Monday, first day of the Christmas season
            "2027-01-02 12:00",  # Saturday inside the break: holiday, not weekend
            "2027-01-04 12:00",  # Monday, back to work
            "2026-05-04 12:00",  # early May bank holiday (a Monday)
            "2026-12-17 23:30",  # 23:30 UTC = 23:30 GMT, still the 17th: working day
        ],
        utc=True,
    )
    cal = features.add_calendar(pd.DataFrame({"time": times}))
    assert cal["period"].tolist() == [
        "working_day",
        "weekend",
        "working_day",
        "weekend",
        "holiday",
        "holiday",
        "working_day",
        "holiday",
        "working_day",
    ]
    assert cal["is_holiday_season"].tolist() == [False] * 4 + [True, True, False, False, False]


def test_uncovered_year_fails_loudly():
    times = pd.Series(pd.to_datetime(["2031-06-01 12:00"], utc=True))
    with pytest.raises(ValueError, match="2031"):
        features.bank_holidays(times)


# --- weather ---------------------------------------------------------------------


def test_weather_uses_only_fetches_made_before_t():
    weather = pd.concat(
        [
            weather_fetch(-5, {0: 5.0, 1: 6.0}),  # 07:55 fetch: forecast for 08:00, 09:00
            weather_fetch(40, {0: 7.0, 1: 8.0}),  # 08:40 fetch revises both
        ]
    )
    times = pd.Series([at(15), at(45)])
    now = features.weather_as_of(weather, times, hours_ahead=0)["temperature_c"]
    nxt = features.weather_as_of(weather, times, hours_ahead=1)["temperature_c"]
    assert now.loc[at(15)] == 5.0  # the 08:40 revision didn't exist yet
    assert now.loc[at(45)] == 7.0
    assert nxt.loc[at(15)] == 6.0 and nxt.loc[at(45)] == 8.0


def test_weather_missing_when_no_earlier_fetch():
    weather = weather_fetch(40, {0: 7.0})
    now = features.weather_as_of(weather, pd.Series([at(15)]), hours_ahead=0)
    assert pd.isna(now.loc[at(15), "temperature_c"])


# --- the whole table ---------------------------------------------------------------


@pytest.fixture
def weather():
    return weather_fetch(-30, {h: 5.0 + h for h in range(-1, 6)})


def test_build_features_targets_one_hour_ahead(weather):
    tfl = tfl_series(range(1, 200, 15), empty_from=91)
    table = features.build_features(tfl, weather, STATION_MAP)
    r = row(table, 0, at(30))  # uses 08:16; 09:30 uses 09:16 -> not yet empty
    assert not r["is_empty"] and not r["target_empty"]
    r = row(table, 0, at(45))  # 09:45 uses 09:31 -> empty
    assert not r["is_empty"] and r["target_empty"] and r["empty_changes"]
    assert r["target_time"] == at(105)
    assert r["temperature_c"] == 5.0 and r["temperature_c_next_hour"] == 6.0
    assert pd.isna(table["target_empty"].iloc[-1])  # newest rows: future unknown


def test_build_features_has_no_look_ahead(weather):
    """Features at t must not change when data after t is removed."""
    tfl = tfl_series(range(1, 200, 15), empty_from=91)
    cutoff = at(105)
    full = features.build_features(tfl, weather, STATION_MAP)
    early = features.build_features(tfl[tfl["fetched_at"] <= cutoff], weather, STATION_MAP)
    target_cols = [c for c in full.columns if c.startswith("target_") or c.endswith("_changes")]
    # The truncated grid ends at its last snapshot, so compare the times both have.
    b = early.drop(columns=target_cols).reset_index(drop=True)
    a = full[full["time"].isin(b["time"])].drop(columns=target_cols).reset_index(drop=True)
    assert b["time"].max() == at(90)
    pd.testing.assert_frame_equal(a, b, check_dtype=False)


def test_build_features_drops_rows_without_data(weather):
    table = features.build_features(tfl_series([1, 61]), weather, STATION_MAP)
    assert table["snapshot_time"].notna().all()
    assert at(30) not in set(table["time"])
