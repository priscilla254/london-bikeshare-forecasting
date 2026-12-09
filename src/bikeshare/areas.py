"""Group docking stations into areas, the unit we forecast for.

Why areas: single docks are noisy and sparse, and an operator rebalances by
neighbourhood, not by dock. Dock-level forecasting is a stretch goal.

How (provisional, 9 Dec 2026, see "Areas" in docs/decisions.md):
- k-means on station locations, `config.AREA_N_CLUSTERS = 30` areas. On the first
  day of data this gave 13-44 stations per area, while a lat/lon grid left some
  cells with a single station (`scripts/explore.py` prints the comparison).
- The map is fitted ONCE and saved to `config.AREA_MAP_PATH` (on `main`, so it is
  versioned with the code). An area must mean the same stations in every backtest
  fold, so we never refit silently.
- Stations that appear later join the nearest existing area centre.

Typical use:
    python -m bikeshare.areas --data-dir data      # fit from the latest snapshot, save
    station_map = load_area_map()
    mapping = assign_areas(stations, station_map)  # station_id -> area_id
"""

import argparse
import logging
from pathlib import Path

import numpy as np
import pandas as pd

from bikeshare import config, storage

log = logging.getLogger(__name__)

# Kilometres per degree, measured at a fixed point (central London). Distances in
# degrees are distorted: one degree of longitude is only ~0.62 of a degree of
# latitude here. A fixed origin keeps coordinates identical between runs.
KM_PER_DEG_LAT = 111.2
KM_PER_DEG_LON = 111.2 * np.cos(np.radians(config.AREA_ORIGIN_LAT))

MAP_COLUMNS = ["station_id", "name", "lat", "lon", "area_id", "area_name"]


def to_km(lat: pd.Series, lon: pd.Series) -> np.ndarray:
    """Project lat/lon to x/y in km from central London (fine at city scale)."""
    x = (lon.to_numpy(float) - config.AREA_ORIGIN_LON) * KM_PER_DEG_LON
    y = (lat.to_numpy(float) - config.AREA_ORIGIN_LAT) * KM_PER_DEG_LAT
    return np.column_stack([x, y])


def neighbourhood(name: str) -> str:
    """'River Street , Clerkenwell' -> 'Clerkenwell' (TfL names end in the area)."""
    return str(name).rsplit(",", 1)[-1].strip()


def _name_areas(station_map: pd.DataFrame) -> pd.Series:
    """Name each area after its most common neighbourhood, e.g. 'Holborn'.

    Ties go to the alphabetically first name. If two areas get the same name, the
    later ones get a number ('Hyde Park 2'), so names are unique.
    """
    hoods = station_map.assign(hood=station_map["name"].map(neighbourhood))
    counts = hoods.groupby(["area_id", "hood"]).size().reset_index(name="n")
    counts = counts.sort_values(["area_id", "n", "hood"], ascending=[True, False, True])
    names = counts.drop_duplicates("area_id").set_index("area_id")["hood"].sort_index()
    seen: dict[str, int] = {}
    unique = {}
    for area_id, name in names.items():
        seen[name] = seen.get(name, 0) + 1
        unique[area_id] = name if seen[name] == 1 else f"{name} {seen[name]}"
    return station_map["area_id"].map(unique)


def fit_areas(
    stations: pd.DataFrame,
    n_areas: int = config.AREA_N_CLUSTERS,
    seed: int = config.AREA_RANDOM_SEED,
) -> pd.DataFrame:
    """Cluster stations into `n_areas` areas with k-means on their location.

    `stations` needs `station_id`, `name`, `lat`, `lon` (e.g. one TfL snapshot).
    Returns one row per station with `area_id` (0..n_areas-1, numbered west to
    east by area centre, so ids don't depend on k-means' arbitrary label order)
    and a readable `area_name`.
    """
    from sklearn.cluster import KMeans  # in the `model` extra

    stations = stations.dropna(subset=["lat", "lon"]).drop_duplicates("station_id")
    if len(stations) < n_areas:
        raise ValueError(f"need at least {n_areas} stations with a location, got {len(stations)}")

    xy = to_km(stations["lat"], stations["lon"])
    # n_init=10: run k-means from 10 starting points and keep the best, so the
    # result doesn't hinge on one unlucky start. The seed makes it repeatable.
    km = KMeans(n_clusters=n_areas, n_init=10, random_state=seed).fit(xy)

    # Renumber clusters west -> east (by centre x, then y as a tie-break).
    order = np.lexsort((km.cluster_centers_[:, 1], km.cluster_centers_[:, 0]))
    new_id = np.empty(n_areas, dtype=int)
    new_id[order] = np.arange(n_areas)

    station_map = stations[["station_id", "name", "lat", "lon"]].copy()
    station_map["area_id"] = new_id[km.labels_]
    station_map["area_name"] = _name_areas(station_map)
    return station_map.sort_values(["area_id", "station_id"]).reset_index(drop=True)[MAP_COLUMNS]


def area_centres(station_map: pd.DataFrame) -> pd.DataFrame:
    """Centre of each area = mean location of its stations (what k-means uses)."""
    return (
        station_map.groupby(["area_id", "area_name"])
        .agg(lat=("lat", "mean"), lon=("lon", "mean"), n_stations=("station_id", "size"))
        .reset_index()
    )


def assign_areas(stations: pd.DataFrame, station_map: pd.DataFrame) -> pd.DataFrame:
    """Return `station_id -> area_id` for every station in `stations`.

    Stations in the saved map keep their area, even if TfL nudges their
    coordinates. Stations the map hasn't seen go to the nearest area centre and
    are flagged `new_station=True`, so they can be reviewed. Stations with no
    location get `area_id = <NA>`.
    """
    result = stations[["station_id", "lat", "lon"]].drop_duplicates("station_id").copy()
    known = station_map.set_index("station_id")["area_id"]
    result["area_id"] = result["station_id"].map(known).astype("Int64")
    result["new_station"] = result["area_id"].isna()

    unseen = result["new_station"] & result["lat"].notna() & result["lon"].notna()
    if unseen.any():
        centres = area_centres(station_map)
        rows = to_km(result.loc[unseen, "lat"], result.loc[unseen, "lon"])
        cents = to_km(centres["lat"], centres["lon"])
        # Distance from every new station to every centre; pick the closest.
        dist = np.linalg.norm(rows[:, None, :] - cents[None, :, :], axis=2)
        result.loc[unseen, "area_id"] = centres["area_id"].to_numpy()[dist.argmin(axis=1)]
        log.warning("%d station(s) not in the area map, assigned to nearest area", unseen.sum())

    names = station_map.drop_duplicates("area_id").set_index("area_id")["area_name"]
    result["area_name"] = result["area_id"].map(names)
    return result[["station_id", "area_id", "area_name", "new_station"]].reset_index(drop=True)


def save_area_map(station_map: pd.DataFrame, path: Path = config.AREA_MAP_PATH) -> Path:
    """Write the map as CSV: small, and readable in a git diff."""
    path.parent.mkdir(parents=True, exist_ok=True)
    # Fixed "\n" line endings, so the file is byte-identical on Windows and Linux.
    station_map[MAP_COLUMNS].to_csv(path, index=False, float_format="%.6f", lineterminator="\n")
    return path


def load_area_map(path: Path = config.AREA_MAP_PATH) -> pd.DataFrame:
    """Read a saved map back with the same types it was written with."""
    return pd.read_csv(
        path, dtype={"station_id": "string", "name": "string", "area_name": "string"}
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Fit and save the station -> area map.")
    parser.add_argument("--data-dir", type=Path, default=config.DEFAULT_DATA_DIR)
    parser.add_argument("--out", type=Path, default=config.AREA_MAP_PATH)
    parser.add_argument("--n-areas", type=int, default=config.AREA_N_CLUSTERS)
    parser.add_argument("--force", action="store_true", help="replace an existing map")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    # Refitting changes what every area means, which invalidates old results.
    if args.out.exists() and not args.force:
        log.error("%s already exists; refitting changes every area. Use --force.", args.out)
        return 1
    snapshot = storage.latest_snapshot(config.TFL_DATASET, args.data_dir)
    if snapshot is None:
        log.error("no TfL snapshots under %s", args.data_dir)
        return 1

    station_map = fit_areas(snapshot, n_areas=args.n_areas)
    save_area_map(station_map, args.out)
    sizes = station_map.groupby("area_id").size()
    print(
        f"saved {args.out}: {len(station_map)} stations in {sizes.size} areas "
        f"({sizes.min()}-{sizes.max()} stations each), "
        f"fitted on snapshot {snapshot['fetched_at'].max():%Y-%m-%d %H:%M} UTC"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
