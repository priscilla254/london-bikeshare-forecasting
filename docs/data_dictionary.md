# Data dictionary

Every stored table, column by column. All timestamps are UTC. Stored data lives on the `data` branch (see the README).

## `tfl`: station availability snapshots

**Path:** `tfl/date=YYYY-MM-DD/part-<fetched_at>.parquet`, one file per snapshot.
**Grain:** one row per station per snapshot.
**Unique key:** `fetched_at` + `station_id`.
**Source:** TfL BikePoint API (`GET https://api.tfl.gov.uk/BikePoint`).

This is a snapshot of how many bikes and docks are free at each station. It is **not trip data**: no individual journeys are recorded.

| Column | Type | Description | Source field |
|---|---|---|---|
| `fetched_at` | timestamp (UTC) | When our collector called the API. Same value for every row in a snapshot. | collector clock |
| `station_id` | string | TfL station id, e.g. `BikePoints_1`. | `id` |
| `name` | string | Station name, usually street and area. | `commonName` |
| `lat` | float | Latitude (WGS84). | `lat` |
| `lon` | float | Longitude (WGS84). | `lon` |
| `n_bikes` | integer, nullable | Bikes available to hire, all types. | `NbBikes` |
| `n_ebikes` | integer, nullable | E-bikes available. | `NbEBikes` |
| `n_standard_bikes` | integer, nullable | Standard (pedal) bikes available. | `NbStandardBikes` |
| `n_empty_docks` | integer, nullable | Free docks a bike can be returned to. | `NbEmptyDocks` |
| `n_docks` | integer, nullable | Total docks at the station. `n_docks - n_bikes - n_empty_docks` is roughly the number of broken or out-of-service docks. | `NbDocks` |
| `installed` | boolean, nullable | Whether the station is installed. | `Installed` |
| `locked` | boolean, nullable | Whether the station is locked (out of service). | `Locked` |
| `source_modified` | timestamp (UTC), nullable | Most recent `modified` time across the station's properties: when TfL last updated this station. Used by the `feed_freshness` and `stale_stations` checks. It only changes when something happens at the station (a bike taken or returned), so it measures station activity, not feed health. | max of `additionalProperties[].modified` |

**Nulls:** TfL values arrive as strings and are cast by the parser. A missing or unreadable value becomes null rather than failing the run, and the `nulls` quality check counts these.

**Not stored:** `TerminalName`, `Temporary` and the other `additionalProperties` keys.

## `weather`: hourly weather for central London

**Path:** `weather/date=YYYY-MM-DD/part-<fetched_at>.parquet`, one file per fetch.
**Grain:** one row per hour per fetch.
**Unique key:** `fetched_at` + `time`.
**Source:** Open-Meteo forecast API, one point at 51.5074, -0.1278 (Charing Cross), with `past_days=1&forecast_days=1`.

Each fetch returns about 72 hours: yesterday, today and tomorrow, including forecast hours (48 hours, without tomorrow, before 9 Dec 2026). Consecutive fetches therefore **overlap on `time`**. That is intended: each fetch is kept as a separate "vintage". When joining weather to bike data, use the latest `fetched_at` for each `time` that was available at prediction time.

| Column | Type | Description | Source field |
|---|---|---|---|
| `fetched_at` | timestamp (UTC) | When our collector called the API. | collector clock |
| `time` | timestamp (UTC) | The hour this row describes. | `hourly.time` |
| `temperature_c` | float, nullable | Air temperature at 2 m, °C, at that hour. | `hourly.temperature_2m` |
| `precipitation_mm` | float, nullable | Total precipitation (rain + snow) over the preceding hour, mm. | `hourly.precipitation` |
| `wind_speed_kmh` | float, nullable | Wind speed at 10 m, km/h. | `hourly.wind_speed_10m` |

## `quality`: data-quality reports

**Path:** `quality/date=YYYY-MM-DD/<dataset>-<fetched_at>.json`, one report per dataset per run.

| Field | Description |
|---|---|
| `dataset` | `tfl` or `weather`. |
| `fetched_at` | ISO timestamp of the snapshot that was checked. |
| `status` | Worst status of any check: `pass`, `warn` or `fail`. |
| `checks[].name` | Check name (see below). |
| `checks[].status` | `pass`, `warn` or `fail`. |
| `checks[].message` | One-line explanation. |
| `checks[].details` | Counts behind the status. Lists of offending `station_ids` are capped at 20. |

TfL checks: `capacity`, `negative_counts`, `nulls`, `station_count`, `feed_freshness`, `stale_stations`, `snapshot_gap`. Weather checks: `weather_rows`, `weather_nulls`. Their thresholds are in `src/bikeshare/config.py`.

## `reference/station_areas.csv`: station -> area map

Fitted once by `python -m bikeshare.areas` and versioned on `main` (see "Areas" in `decisions.md`).

| Column | Type | Description |
|---|---|---|
| `station_id` | string | TfL station id. |
| `name` | string | Station name when the map was fitted. |
| `lat`, `lon` | float | Station location when the map was fitted. Area centres are the mean of these. |
| `area_id` | integer | 0-29, numbered west to east by area centre. |
| `area_name` | string | The area's most common neighbourhood (text after the last comma in station names), made unique with a number if needed. |

## Derived: area states and targets

Computed on demand, not stored: `targets.add_targets(targets.area_states(tfl, load_area_map()))`. One row per `(fetched_at, area_id)`.

| Column | Type | Description |
|---|---|---|
| `fetched_at` | timestamp (UTC) | The snapshot. |
| `area_id`, `area_name` | integer, string | From the area map. Stations missing from the map join the nearest area. |
| `n_stations` | integer | Stations in the area in this snapshot. |
| `n_in_service` | integer | Stations installed, not locked, with at least one usable dock (bikes + free docks > 0) and a known bike count. Only these count below. |
| `n_empty`, `n_full` | integer | In-service stations with 0 bikes / 0 free docks. |
| `bikes`, `free_docks` | integer | Totals over in-service stations. |
| `share_empty`, `share_full` | float, nullable | `n_empty / n_in_service`, `n_full / n_in_service`. Missing if nothing is in service. |
| `is_empty`, `is_full` | boolean, nullable | Share at least `AREA_EMPTY_SHARE` / `AREA_FULL_SHARE` (30%). |
| `target_time` | timestamp (UTC), nullable | The snapshot nearest to `fetched_at` + 60 min, if within 10 min; otherwise missing. |
| `target_empty`, `target_full` | boolean, nullable | The area's state at `target_time`: **what the forecast predicts**. |
| `empty_changes`, `full_changes` | boolean, nullable | True where the state at `target_time` differs from now. Used to score models on the rows where "same as now" is wrong. |

## Derived: feature table

Computed on demand, not stored: `features.build_features(tfl, weather, load_area_map())`. One row per `(area_id, time)`, where `time` is a 15-minute grid time in UTC. **Every column except the targets uses only data available at `time`.**

| Columns | Description |
|---|---|
| `area_id`, `area_name`, `time` | Keys. |
| `snapshot_time`, `snapshot_age_minutes` | The snapshot used: the latest at or before `time`, at most 20 minutes old. Grid times without one are dropped. |
| `n_in_service`, `bikes`, `free_docks`, `share_empty`, `share_full`, `is_empty`, `is_full` | The area's current state, as in the area-state table above. |
| `fill` | `bikes / (bikes + free_docks)`: how full the area's usable docks are. |
| `<col>_lag_15m`, `_lag_1h`, `_lag_1d`, `_lag_7d` | `share_empty`, `share_full` and `fill` that long before `time`. Missing if that grid time had no snapshot, or the history is too short. |
| `last_week_empty_1h_ahead`, `last_week_full_1h_ahead` | The state at `time` + 1 h − 7 days: the moment last week that matches what we predict. Input to the same-hour-last-week baseline. Observed long before `time`, so not a leak. |
| `bikes_change_15m`, `bikes_change_1h` | Net bikes gained (+) or lost (−): the demand proxy. It mixes rentals, returns and rebalancing. |
| `hour`, `day_of_week`, `is_weekend`, `is_bank_holiday` | London local time. `day_of_week`: Monday = 0. |
| `is_holiday_season` | Date inside `config.HOLIDAY_SEASONS` (Christmas / New Year, London local date). |
| `period` | `"working_day"`, `"weekend"` or `"holiday"` (bank holiday or holiday season). The backtest reports each separately. |
| `hour_sin`, `hour_cos` | Time of day on a circle, for linear models. |
| `temperature_c`, `precipitation_mm`, `wind_speed_kmh` | Weather for the hour containing `time`, from the latest fetch made at or before `time`. |
| `*_next_hour` | The same for the following hour (a forecast at `time`). |
| `target_time`, `target_empty`, `target_full`, `empty_changes`, `full_changes` | The area's state at `time` + 60 minutes, as in the area-state table. Missing for the newest hour and around gaps; train and score only where `target_empty` is known. |

## Partition column `date`

Reading the Parquet files through DuckDB (`bikeshare.storage.connect()` or `query()`) adds a `date` column, taken from the `date=YYYY-MM-DD` folder name. It is the UTC date of `fetched_at`, not of the weather `time`. It is not stored inside the files.
