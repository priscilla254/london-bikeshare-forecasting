"""Tests for area states (empty / full now) and the 1-hour-ahead targets."""

import pandas as pd
import pytest

from bikeshare import targets

T0 = pd.Timestamp("2026-12-09 08:00", tz="UTC")

# Two areas: area 0 has 10 stations (A0..A9) in the west, area 1 has 4 in the east.
STATION_MAP = pd.DataFrame(
    {
        "station_id": [f"A{i}" for i in range(10)] + [f"B{i}" for i in range(4)],
        "name": ["x , West"] * 10 + ["x , East"] * 4,
        "lat": [51.51] * 10 + [51.50] * 4,
        "lon": [-0.20] * 10 + [-0.02] * 4,
        "area_id": [0] * 10 + [1] * 4,
        "area_name": ["West"] * 10 + ["East"] * 4,
    }
)


def snapshot(at, bikes, free=None, **overrides) -> pd.DataFrame:
    """A TfL snapshot: `bikes` and `free` map station_id -> count (default 5 each)."""
    rows = []
    for _, st in STATION_MAP.iterrows():
        sid = st["station_id"]
        row = {
            "fetched_at": at,
            "station_id": sid,
            "lat": st["lat"],
            "lon": st["lon"],
            "n_bikes": bikes.get(sid, 5),
            "n_empty_docks": (free or {}).get(sid, 5),
            "installed": True,
            "locked": False,
        }
        row.update(overrides.get(sid, {}))
        rows.append(row)
    df = pd.DataFrame(rows)
    df["n_bikes"] = df["n_bikes"].astype("Int64")
    df["n_empty_docks"] = df["n_empty_docks"].astype("Int64")
    return df


def area(states, area_id, at=T0):
    row = states[(states["area_id"] == area_id) & (states["fetched_at"] == at)]
    assert len(row) == 1
    return row.iloc[0]


# --- station_status ------------------------------------------------------------


def test_station_status_flags():
    snap = snapshot(
        T0,
        bikes={"A0": 0, "A1": 3, "A2": 0, "A3": 0},
        free={"A1": 0, "A2": 0},
        A3={"installed": False},
        A4={"locked": True},
        A5={"n_bikes": pd.NA},
    )
    s = targets.station_status(snap).set_index("station_id")
    assert s.loc["A0", "is_empty"] and not s.loc["A0", "is_full"]
    assert s.loc["A1", "is_full"] and not s.loc["A1", "is_empty"]
    # 0 bikes and 0 free docks: every dock broken -> not usable, not "empty".
    assert not s.loc["A2", "in_service"] and not s.loc["A2", "is_empty"]
    assert not s.loc["A3", "in_service"]  # not installed
    assert not s.loc["A4", "in_service"]  # locked
    # Unknown bike count: we can't tell if it's empty, so it is left out.
    assert not s.loc["A5", "in_service"] and not s.loc["A5", "is_empty"]


# --- area_states ---------------------------------------------------------------


def test_area_counts_and_shares():
    snap = snapshot(T0, bikes={"A0": 0, "A1": 0, "A2": 0}, free={"A9": 0})
    s = targets.area_states(snap, STATION_MAP)
    west = area(s, 0)
    assert west["n_stations"] == 10 and west["n_in_service"] == 10
    assert west["n_empty"] == 3 and west["n_full"] == 1
    assert west["share_empty"] == pytest.approx(0.3)
    assert west["bikes"] == 7 * 5  # A3..A9 have 5 bikes each (A9 is full: 0 free)
    assert west["free_docks"] == 9 * 5  # all but A9 have 5 free docks
    assert west["area_name"] == "West"


def test_exactly_30_percent_counts_as_empty():
    # 3/10 is 0.30000000000000004 or 0.29999999999999999 depending on arithmetic.
    snap = snapshot(T0, bikes={"A0": 0, "A1": 0, "A2": 0})
    assert area(targets.area_states(snap, STATION_MAP), 0)["is_empty"]


def test_just_below_threshold_is_not_empty():
    snap = snapshot(T0, bikes={"A0": 0, "A1": 0})  # 20%
    assert not area(targets.area_states(snap, STATION_MAP), 0)["is_empty"]


def test_out_of_service_stations_leave_the_denominator():
    # 2 empty out of 10 is 20%; with 4 others closed it's 2 of 6 = 33% -> empty.
    closed = {f"A{i}": {"n_bikes": 0, "n_empty_docks": 0} for i in range(6, 10)}
    snap = snapshot(T0, bikes={"A0": 0, "A1": 0}, **closed)
    west = area(targets.area_states(snap, STATION_MAP), 0)
    assert west["n_in_service"] == 6
    assert west["n_empty"] == 2  # closed stations are never counted as empty
    assert west["is_empty"]


def test_area_with_nothing_in_service_has_unknown_state():
    closed = {f"B{i}": {"locked": True} for i in range(4)}
    east = area(targets.area_states(snapshot(T0, bikes={}, **closed), STATION_MAP), 1)
    assert east["n_in_service"] == 0
    assert pd.isna(east["share_empty"]) and pd.isna(east["is_empty"])


def test_custom_thresholds():
    snap = snapshot(T0, bikes={"A0": 0, "A1": 0})  # 20% empty
    s = targets.area_states(snap, STATION_MAP, empty_share=0.2)
    assert area(s, 0)["is_empty"]


def test_station_missing_from_map_joins_nearest_area():
    snap = snapshot(T0, bikes={})
    new = snap.iloc[[0]].assign(station_id="NEW", lat=51.50, lon=-0.03, n_bikes=0)
    new["n_bikes"] = new["n_bikes"].astype("Int64")
    s = targets.area_states(pd.concat([snap, new]), STATION_MAP)
    assert area(s, 1)["n_stations"] == 5 and area(s, 1)["n_empty"] == 1


def test_one_row_per_area_per_snapshot():
    snaps = pd.concat([snapshot(T0 + pd.Timedelta(minutes=15 * i), bikes={}) for i in range(3)])
    s = targets.area_states(snaps, STATION_MAP)
    assert len(s) == 6
    assert not s.duplicated(["fetched_at", "area_id"]).any()


# --- add_targets ---------------------------------------------------------------


def series(offsets_minutes, empty_from=None):
    """Snapshots at the given minute offsets; area 0 is empty from `empty_from` on."""
    snaps = []
    for m in offsets_minutes:
        empty = empty_from is not None and m >= empty_from
        bikes = {"A0": 0, "A1": 0, "A2": 0} if empty else {}
        snaps.append(snapshot(T0 + pd.Timedelta(minutes=m), bikes=bikes))
    return targets.add_targets(targets.area_states(pd.concat(snaps), STATION_MAP))


def test_target_is_state_one_hour_later():
    out = series([0, 15, 30, 45, 60, 75], empty_from=60)
    west = out[out["area_id"] == 0].set_index("fetched_at")
    first = west.loc[T0]
    assert not first["is_empty"] and first["target_empty"]
    assert first["target_time"] == T0 + pd.Timedelta(minutes=60)
    assert first["empty_changes"]
    # 15 min in: 1h later is 75 -> still empty; the last rows have no future yet.
    assert west.loc[T0 + pd.Timedelta(minutes=15), "target_empty"]
    assert pd.isna(west.loc[T0 + pd.Timedelta(minutes=30), "target_empty"])


def test_target_uses_nearest_snapshot_within_tolerance():
    # Irregular, like real runs: nothing at exactly +60, but +61 is within 10 min.
    out = series([0, 16, 31, 46, 61])
    first = out[(out["area_id"] == 0) & (out["fetched_at"] == T0)].iloc[0]
    assert first["target_time"] == T0 + pd.Timedelta(minutes=61)
    assert not first["empty_changes"]


def test_no_target_when_the_gap_is_too_big():
    out = series([0, 15, 90])  # nothing within 10 min of +60
    first = out[(out["area_id"] == 0) & (out["fetched_at"] == T0)].iloc[0]
    assert pd.isna(first["target_time"]) and pd.isna(first["target_empty"])
    assert pd.isna(first["empty_changes"])


def test_targets_never_cross_areas():
    out = series([0, 60], empty_from=60)
    east_first = out[(out["area_id"] == 1) & (out["fetched_at"] == T0)].iloc[0]
    assert not east_first["target_empty"]  # only the west area empties
