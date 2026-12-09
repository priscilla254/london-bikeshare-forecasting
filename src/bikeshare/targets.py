"""Area states and forecast targets: is an area "empty" or "full", now and in 1 hour?

Definitions (provisional, 9 Dec 2026, see docs/decisions.md):
- A station is *in service* when it is installed, not locked and has at least one
  usable dock (bikes + free docks > 0). TfL keeps closed stations in the feed with
  `installed=true` and 0 docks; counting them as "empty" would invent shortages.
- A station is *empty* when it has 0 bikes, *full* when it has 0 free docks.
  "Full" uses free docks, not `n_docks`: ~8% of docks are broken at any time, so
  a station can be full with fewer bikes than its nominal size.
- An area is *empty* when at least `config.AREA_EMPTY_SHARE` (30%) of its
  in-service stations are empty, and *full* likewise with `AREA_FULL_SHARE`.

The forecast target is the area's state `config.TARGET_HORIZON_MINUTES` (60)
after each snapshot. Snapshots don't land exactly on the quarter-hour, so we take
the snapshot nearest to t + 60 min, within `TARGET_TOLERANCE_MINUTES`; if none is
close enough the target is left missing rather than guessed.
"""

import pandas as pd

from bikeshare import config
from bikeshare.areas import assign_areas

# Shares like 3/10 can come out a hair below 0.3 in floating point. Subtracting
# this before comparing makes "at least 30%" behave as written.
_EPS = 1e-9


def station_status(tfl: pd.DataFrame) -> pd.DataFrame:
    """Add `in_service`, `is_empty` and `is_full` to raw TfL rows.

    Missing values count against the station: if we can't tell whether it's
    usable, it is left out of the area's shares rather than guessed.
    `is_empty` / `is_full` are only meaningful where `in_service` is True.
    """
    out = tfl.copy()
    bikes = out["n_bikes"].astype("Int64")
    free = out["n_empty_docks"].astype("Int64")
    usable = (bikes + free).fillna(0) > 0
    installed = out["installed"].astype("boolean").fillna(False)
    locked = out["locked"].astype("boolean").fillna(True)
    out["in_service"] = (installed & ~locked & usable).astype(bool)
    out["is_empty"] = (bikes == 0).fillna(False).astype(bool) & out["in_service"]
    out["is_full"] = (free == 0).fillna(False).astype(bool) & out["in_service"]
    return out


def area_states(
    tfl: pd.DataFrame,
    station_map: pd.DataFrame,
    empty_share: float = config.AREA_EMPTY_SHARE,
    full_share: float = config.AREA_FULL_SHARE,
) -> pd.DataFrame:
    """One row per (fetched_at, area_id) with counts, shares and the current state.

    `tfl` is any number of stored TfL snapshots; `station_map` is the saved area
    map (`areas.load_area_map()`). Stations missing from the map are placed in the
    nearest area. An area with no station in service gets missing shares and a
    missing state (we can't say it is empty or full).
    """
    status = station_status(tfl)
    mapping = assign_areas(status, station_map)[["station_id", "area_id", "area_name"]]
    status = status.merge(mapping, on="station_id", how="left")
    status = status[status["area_id"].notna()]
    # Only in-service stations contribute bikes and docks.
    ok = status["in_service"]
    status["bikes_in_service"] = status["n_bikes"].where(ok, 0).fillna(0)
    status["free_in_service"] = status["n_empty_docks"].where(ok, 0).fillna(0)

    states = (
        status.groupby(["fetched_at", "area_id", "area_name"])
        .agg(
            n_stations=("station_id", "size"),
            n_in_service=("in_service", "sum"),
            n_empty=("is_empty", "sum"),
            n_full=("is_full", "sum"),
            bikes=("bikes_in_service", "sum"),
            free_docks=("free_in_service", "sum"),
        )
        .reset_index()
    )
    for col in ["n_stations", "n_in_service", "n_empty", "n_full", "bikes", "free_docks"]:
        states[col] = states[col].astype("Int64")
    states["area_id"] = states["area_id"].astype("Int64")

    in_service = states["n_in_service"].astype("Float64").replace(0, pd.NA)
    states["share_empty"] = states["n_empty"].astype("Float64") / in_service
    states["share_full"] = states["n_full"].astype("Float64") / in_service
    states["is_empty"] = (states["share_empty"] >= empty_share - _EPS).astype("boolean")
    states["is_full"] = (states["share_full"] >= full_share - _EPS).astype("boolean")
    return states.sort_values(["area_id", "fetched_at"]).reset_index(drop=True)


def add_targets(
    states: pd.DataFrame,
    horizon_minutes: int = config.TARGET_HORIZON_MINUTES,
    tolerance_minutes: int = config.TARGET_TOLERANCE_MINUTES,
) -> pd.DataFrame:
    """Add each area's state `horizon_minutes` later, and whether it changed.

    New columns:
    - `target_time`: the snapshot used as "1 hour later" (missing if none was
      within `tolerance_minutes` of t + horizon).
    - `target_empty`, `target_full`: the area's state at `target_time`.
    - `empty_changes`, `full_changes`: True where the state at `target_time`
      differs from now. An area keeps its state ~97% of the time, so these rows
      are where a model can beat "same as now" (see docs/decisions.md).
    """
    horizon = pd.Timedelta(minutes=horizon_minutes)
    future = states[["area_id", "fetched_at", "is_empty", "is_full"]].rename(
        columns={
            "fetched_at": "target_time",
            "is_empty": "target_empty",
            "is_full": "target_full",
        }
    )
    lookup = states.assign(_want=states["fetched_at"] + horizon)
    # merge_asof needs both sides sorted by the time key.
    merged = pd.merge_asof(
        lookup.sort_values("_want"),
        future.sort_values("target_time"),
        left_on="_want",
        right_on="target_time",
        by="area_id",
        direction="nearest",
        tolerance=pd.Timedelta(minutes=tolerance_minutes),
    )
    merged = merged.drop(columns="_want")
    for now, later, changed in [
        ("is_empty", "target_empty", "empty_changes"),
        ("is_full", "target_full", "full_changes"),
    ]:
        merged[later] = merged[later].astype("boolean")
        merged[changed] = (merged[now] != merged[later]).astype("boolean")
    return merged.sort_values(["area_id", "fetched_at"]).reset_index(drop=True)
