"""Turn stored snapshots into a model-ready table: one row per area per 15 minutes.

The golden rule: every feature at time `t` uses only data that existed at `t`.
The walk-forward backtest is only honest if this holds, so each step says how.

Steps (see `build_features`):
1. Area states per snapshot, from `targets.area_states` (in-service stations only).
2. A regular 15-minute grid per area. Each grid time `t` takes the latest snapshot
   at or before `t` (never after), if it is at most `FEATURE_MAX_SNAPSHOT_AGE_MINUTES`
   old; otherwise the row has no data. Runs land a minute or so off the
   quarter-hour, and two triggers can fire close together, so this also removes
   duplicate snapshots.
3. Lags: the area's state 15 min, 1 h, 1 day and 1 week before `t`, read off the
   same grid, the state at t + 1h - 7d (for the same-hour-last-week baseline),
   plus net bike change (our "demand" proxy: the feed shows availability,
   not trips, so rentals, returns and rebalancing vans are mixed together).
4. Calendar, in London local time (riding follows the clock, not UTC).
5. Weather for the current and next hour, from the most recent fetch made at or
   before `t`. Past hours get revised between fetches, so a later fetch would leak.
6. Targets from `targets.add_targets` on the grid: the area's state at `t + 60 min`.
"""

import numpy as np
import pandas as pd

from bikeshare import config, targets

GRID = pd.Timedelta(minutes=config.FEATURE_GRID_MINUTES)
STEPS_PER_HOUR = 60 // config.FEATURE_GRID_MINUTES

# Lags as (suffix, number of grid steps back).
LAGS = {
    "15m": 1,
    "1h": STEPS_PER_HOUR,
    "1d": 24 * STEPS_PER_HOUR,
    "7d": 7 * 24 * STEPS_PER_HOUR,
}
LAGGED_COLUMNS = ["share_empty", "share_full", "fill"]
WEATHER_COLUMNS = ["temperature_c", "precipitation_mm", "wind_speed_kmh"]
STATE_COLUMNS = [
    "n_in_service",
    "bikes",
    "free_docks",
    "share_empty",
    "share_full",
    "fill",
    "is_empty",
    "is_full",
]


def _utc(series: pd.Series) -> pd.Series:
    """Column to UTC. DuckDB returns timestamps in the machine's local timezone."""
    return pd.to_datetime(series, utc=True)


# --- 1-2. Area states on a regular grid ------------------------------------------


def area_grid(
    states: pd.DataFrame,
    max_age_minutes: int = config.FEATURE_MAX_SNAPSHOT_AGE_MINUTES,
) -> pd.DataFrame:
    """Put per-snapshot area states onto a complete 15-minute grid.

    Every area gets every grid time between the first and last snapshot, so a
    shift of n rows within an area is exactly n x 15 minutes (used for lags).
    Times with no recent enough snapshot keep their row, with missing state.
    """
    states = states.assign(fetched_at=_utc(states["fetched_at"]))
    states["fill"] = states["bikes"] / (states["bikes"] + states["free_docks"]).replace(0, pd.NA)
    times = pd.date_range(
        states["fetched_at"].min().ceil(GRID),
        states["fetched_at"].max().floor(GRID),
        freq=GRID,
        name="time",
    )
    areas = states[["area_id", "area_name"]].drop_duplicates("area_id")
    grid = areas.merge(pd.DataFrame({"time": times}), how="cross")

    snaps = states[["area_id", "fetched_at", *STATE_COLUMNS]].rename(
        columns={"fetched_at": "snapshot_time"}
    )
    # direction="backward": the latest snapshot AT OR BEFORE t. Never a later one.
    grid = pd.merge_asof(
        grid.sort_values("time"),
        snaps.sort_values("snapshot_time"),
        left_on="time",
        right_on="snapshot_time",
        by="area_id",
        direction="backward",
        tolerance=pd.Timedelta(minutes=max_age_minutes),
    )
    grid["snapshot_age_minutes"] = (grid["time"] - grid["snapshot_time"]).dt.total_seconds() / 60
    return grid.sort_values(["area_id", "time"]).reset_index(drop=True)


# --- 3. Lags ---------------------------------------------------------------------


def add_lags(grid: pd.DataFrame) -> pd.DataFrame:
    """Add each area's past state. Needs the complete grid from `area_grid`."""
    out = grid.copy()
    by_area = out.groupby("area_id", sort=False)
    for col in LAGGED_COLUMNS:
        for suffix, steps in LAGS.items():
            out[f"{col}_lag_{suffix}"] = by_area[col].shift(steps)
    # Demand proxy: net bikes gained (+) or lost (-) over the last 15 min / hour.
    out["bikes_change_15m"] = out["bikes"] - by_area["bikes"].shift(LAGS["15m"])
    out["bikes_change_1h"] = out["bikes"] - by_area["bikes"].shift(LAGS["1h"])
    return out


def add_last_week(grid: pd.DataFrame) -> pd.DataFrame:
    """Add the state 1 hour ahead, one week ago: input to `same_hour_last_week`.

    We predict the state at t + 1h, so the matching moment last week is
    t + 1h - 7d. That is exactly the *target* of the row 7 days earlier, and it
    was observed long before t (at t - 7d + 1h), so using it is not a leak.
    Needs the target columns from `targets.add_targets`.
    """
    out = grid.copy()
    by_area = out.groupby("area_id", sort=False)
    for state in ("empty", "full"):
        out[f"last_week_{state}_1h_ahead"] = by_area[f"target_{state}"].shift(LAGS["7d"])
    return out


# --- 4. Calendar -----------------------------------------------------------------


def bank_holidays(times: pd.Series) -> pd.Series:
    """True on England & Wales bank holidays (London local date).

    The dates are a hard-coded list in config (no extra dependency), so fail
    loudly on a year the list doesn't cover instead of silently saying "no".
    """
    local_dates = times.dt.tz_convert(config.LONDON_TZ).dt.date
    holidays = {pd.Timestamp(d).date() for d in config.UK_BANK_HOLIDAYS}
    covered = {d.year for d in holidays}
    missing = {d.year for d in local_dates.unique()} - covered
    if missing:
        raise ValueError(f"add bank holidays for {sorted(missing)} to config.UK_BANK_HOLIDAYS")
    return local_dates.isin(holidays)


def holiday_season(times: pd.Series) -> pd.Series:
    """True inside a `config.HOLIDAY_SEASONS` range (London local date, inclusive)."""
    local_dates = times.dt.tz_convert(config.LONDON_TZ).dt.normalize().dt.tz_localize(None)
    inside = pd.Series(False, index=times.index)
    for start, end in config.HOLIDAY_SEASONS:
        inside |= local_dates.between(pd.Timestamp(start), pd.Timestamp(end))
    return inside


def add_calendar(df: pd.DataFrame) -> pd.DataFrame:
    """Hour, weekday, weekend, holidays and reporting period, in London local time.

    `period` is "holiday" (bank holiday or Christmas season), "weekend" or
    "working_day". Shortages are almost all on working days, so the backtest
    reports each period separately.
    """
    out = df.copy()
    local = out["time"].dt.tz_convert(config.LONDON_TZ)
    out["hour"] = local.dt.hour
    out["day_of_week"] = local.dt.day_of_week  # Monday = 0
    out["is_weekend"] = out["day_of_week"] >= 5
    out["is_bank_holiday"] = bank_holidays(out["time"])
    out["is_holiday_season"] = holiday_season(out["time"])
    out["period"] = np.select(
        [out["is_bank_holiday"] | out["is_holiday_season"], out["is_weekend"]],
        ["holiday", "weekend"],
        default="working_day",
    )
    # 23:00 and 00:00 are neighbours; sin/cos puts the hour on a circle so linear
    # models see that (tree models like LightGBM can use `hour` directly).
    angle = 2 * np.pi * (local.dt.hour + local.dt.minute / 60) / 24
    out["hour_sin"] = np.sin(angle)
    out["hour_cos"] = np.cos(angle)
    return out


# --- 5. Weather ------------------------------------------------------------------


def weather_as_of(weather: pd.DataFrame, times: pd.Series, hours_ahead: int) -> pd.DataFrame:
    """Weather for the hour `hours_ahead` after each time, as known at that time.

    Each fetch stores ~72 hourly rows (a "vintage"). For prediction time t we want
    the row for hour floor(t) + hours_ahead from the most recent fetch made at or
    before t: an observation for past hours, a forecast for future ones.
    """
    w = weather.assign(fetched_at=_utc(weather["fetched_at"]), hour=_utc(weather["time"]))
    want = pd.DataFrame({"time": times.drop_duplicates().sort_values()})
    want["hour"] = want["time"].dt.floor("h") + pd.Timedelta(hours=hours_ahead)
    # by="hour": only rows describing the wanted hour; backward: fetched at or before t.
    found = pd.merge_asof(
        want,
        w[["hour", "fetched_at", *WEATHER_COLUMNS]].sort_values("fetched_at"),
        left_on="time",
        right_on="fetched_at",
        by="hour",
        direction="backward",
    )
    return found.set_index("time")[WEATHER_COLUMNS]


def add_weather(df: pd.DataFrame, weather: pd.DataFrame) -> pd.DataFrame:
    """Current-hour weather plus next-hour forecast, both as known at `time`."""
    now = weather_as_of(weather, df["time"], hours_ahead=0)
    nxt = weather_as_of(weather, df["time"], hours_ahead=1).add_suffix("_next_hour")
    return df.join(now, on="time").join(nxt, on="time")


# --- 6. Everything together --------------------------------------------------------


def build_features(
    tfl: pd.DataFrame, weather: pd.DataFrame, station_map: pd.DataFrame
) -> pd.DataFrame:
    """Return one row per (area_id, time) with features and targets.

    `tfl` and `weather` are stored snapshots (e.g. `select * from tfl` via
    `storage.connect`), `station_map` is `areas.load_area_map()`.
    Rows with no recent snapshot are dropped. Rows whose target is missing (the
    last hour, or around gaps) are kept, so the newest rows can be forecast;
    training and scoring must filter on `target_empty.notna()`.
    """
    states = targets.area_states(tfl, station_map)
    grid = area_grid(states)
    # Reuse the one target definition: on the grid, "nearest to t + 60 min within
    # 10 min" is exactly the grid point t + 60 min.
    grid = targets.add_targets(grid.rename(columns={"time": "fetched_at"}))
    grid = grid.rename(columns={"fetched_at": "time"})
    features = add_weather(add_calendar(add_last_week(add_lags(grid))), weather)
    features = features[features["snapshot_time"].notna()]
    return features.sort_values(["time", "area_id"]).reset_index(drop=True)
