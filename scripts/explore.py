"""Explore the collected data before building areas, features and forecasts.

Prints a plain-text report in seven sections. The choices it informed (k-means
areas, the 30% empty/full threshold, extra metrics on state changes) are
recorded in docs/decisions.md.

Run from the repo root, with the `data` branch checked out as ./data:

    pip install -e ".[model]"          # scikit-learn, for the k-means comparison
    python scripts/explore.py --data-dir data

Every number depends on how much data has been collected, so re-run it before
revisiting a decision.
"""

import argparse
import glob
import json
from pathlib import Path

import numpy as np
import pandas as pd

from bikeshare import config
from bikeshare.storage import connect

# Kilometres per degree at London's latitude, so distances are roughly in km.
KM_PER_DEG_LAT = 111.2
KM_PER_DEG_LON = 111.2 * np.cos(np.radians(51.5))


def header(title: str) -> None:
    print(f"\n=== {title} " + "=" * max(0, 70 - len(title)))


def snapshot_timing(con) -> None:
    """Are snapshots arriving every ~15 minutes? Any duplicates or long gaps?"""
    header("1. Snapshot timing")
    snaps = con.sql("select fetched_at, count(*) as stations from tfl group by 1 order by 1").df()
    gap = snaps.fetched_at.diff().dt.total_seconds() / 60
    print(f"snapshots: {len(snaps)}  from {snaps.fetched_at.min()}  to {snaps.fetched_at.max()}")
    print(f"stations per snapshot: {snaps.stations.min()} to {snaps.stations.max()}")
    print(f"gap (minutes): median {gap.median():.1f}, max {gap.max():.0f}")
    print(f"gaps over {config.MAX_GAP_MINUTES} min: {(gap > config.MAX_GAP_MINUTES).sum()}")
    # Two triggers (external timer + GitHub backup) can fire close together.
    print(f"near-duplicates (under 5 min apart): {(gap < 5).sum()}")


def station_quirks(con) -> None:
    """Broken docks, closed stations and capacity changes: what cleaning needs."""
    header("2. Station quirks (cleaning rules)")
    latest = "fetched_at = (select max(fetched_at) from tfl)"
    row = con.sql(f"""
        select
          count(*) as stations,
          avg(case when n_bikes + n_empty_docks < n_docks then 1.0 else 0 end)
            as share_with_unusable_docks,
          sum(n_docks - n_bikes - n_empty_docks) * 1.0 / sum(n_docks)
            as share_of_docks_unusable,
          sum(case when n_docks = 0 then 1 else 0 end) as stations_with_0_docks
        from tfl where {latest}
    """).df()
    print(row.T.round(3).to_string(header=False))
    changed = con.sql("""
        select station_id, any_value(name) as name, list(distinct n_docks) as docks_seen
        from tfl group by 1 having count(distinct n_docks) > 1
    """).df()
    print(f"stations whose dock count changed: {len(changed)}")
    print(changed.to_string(index=False))


def daily_pattern(con) -> None:
    """How the system behaves through the day (London local time)."""
    header("3. Daily pattern by London hour")
    by_hour = con.sql(f"""
        with moves as (
          select fetched_at, station_id, n_bikes, n_empty_docks, n_docks,
            n_bikes - lag(n_bikes) over (partition by station_id order by fetched_at)
              as change
          from tfl
        )
        select
          hour(fetched_at at time zone '{config.LONDON_TZ}') as hour,
          count(distinct fetched_at) as snaps,
          avg(case when n_bikes = 0 then 1.0 else 0 end) as share_empty,
          avg(case when n_empty_docks = 0 then 1.0 else 0 end) as share_full,
          avg(case when change <> 0 then 1.0 else 0 end) as share_moved,
          sum(n_bikes) / count(distinct fetched_at) as bikes_docked
        from moves where n_docks > 0
        group by 1 order by 1
    """).df()
    print(by_hour.round(3).to_string(index=False))


def station_locations(con) -> pd.DataFrame:
    """Latest location of every station, with x/y in km from the network centre."""
    st = con.sql("""
        select station_id, name, lat, lon, n_docks
        from tfl where fetched_at = (select max(fetched_at) from tfl)
    """).df()
    st["x_km"] = (st.lon - st.lon.mean()) * KM_PER_DEG_LON
    st["y_km"] = (st.lat - st.lat.mean()) * KM_PER_DEG_LAT
    return st


def summarise_areas(st: pd.DataFrame, labels, name: str) -> None:
    """One line describing how even a set of areas is."""
    sizes = pd.Series(labels).value_counts()
    docks = st.groupby(labels).n_docks.sum()
    # Radius: furthest station from its area's centre.
    xy = st[["x_km", "y_km"]]
    centre = xy.groupby(labels).transform("mean")
    radius = np.sqrt(((xy - centre) ** 2).sum(axis=1)).groupby(labels).max()
    print(
        f"{name:16s} areas={len(sizes):3d}  stations/area {sizes.min():3d}-{sizes.max():3d}"
        f"  docks/area {docks.min():5d}-{docks.max():5d}  max radius {radius.max():.1f} km"
    )


def kmeans_labels(st: pd.DataFrame, k: int):
    from sklearn.cluster import KMeans  # in the `model` extra

    km = KMeans(n_clusters=k, n_init=10, random_state=config.AREA_RANDOM_SEED)
    return km.fit_predict(st[["x_km", "y_km"]])


def compare_areas(st: pd.DataFrame) -> None:
    """Grid cells vs k-means clusters: which gives more even areas?"""
    header("4. Areas: grid vs k-means")
    extent_ns = st.y_km.max() - st.y_km.min()
    extent_ew = st.x_km.max() - st.x_km.min()
    print(f"network: {extent_ns:.1f} km N-S x {extent_ew:.1f} km E-W, {len(st)} stations")
    for cell_km in (2.0, 2.5):
        gx = np.floor(st.x_km / cell_km).astype(int).astype(str)
        gy = np.floor(st.y_km / cell_km).astype(int).astype(str)
        summarise_areas(st, (gx + "_" + gy).values, f"grid {cell_km} km")
    for k in (20, config.AREA_N_CLUSTERS, 40):
        summarise_areas(st, kmeans_labels(st, k), f"k-means k={k}")


def area_states(con, st: pd.DataFrame) -> pd.DataFrame:
    """Share of working stations empty / full per area per snapshot (chosen k)."""
    amap = pd.DataFrame(
        {"station_id": st.station_id, "area": kmeans_labels(st, config.AREA_N_CLUSTERS)}
    )
    con.register("area_map", amap)
    return con.sql("""
        select t.fetched_at, a.area,
          avg(case when n_bikes = 0 then 1.0 else 0 end) as share_empty,
          avg(case when n_empty_docks = 0 then 1.0 else 0 end) as share_full
        from tfl t join area_map a using (station_id)
        where t.n_docks > 0               -- 0 docks means the station is closed
        group by 1, 2 order by 2, 1
    """).df()


def threshold_sensitivity(areas: pd.DataFrame) -> None:
    """How rare is 'area empty/full' at each candidate threshold?"""
    header("5. Area empty/full rates by threshold")
    n_areas = areas.area.nunique()
    for col in ("share_empty", "share_full"):
        for thr in config.AREA_THRESHOLD_SENSITIVITY:
            hit = areas[col] >= thr
            print(
                f"{col:11s} >= {thr:.0%}: true in {hit.mean():6.1%} of area-snapshots,"
                f" {areas[hit].area.nunique():2d}/{n_areas} areas ever"
            )


def persistence_strength(areas: pd.DataFrame) -> None:
    """How often is an area's state the same 1 hour later? (the bar to beat)"""
    header("6. Persistence: same state 1 hour later")
    snaps_per_hour = 60 // config.EXPECTED_INTERVAL_MINUTES
    for col, thr in (
        ("share_empty", config.AREA_EMPTY_SHARE),
        ("share_full", config.AREA_FULL_SHARE),
    ):
        now = areas[col] >= thr
        # Approximate: assumes regular ~15-min snapshots.
        later = now.groupby(areas.area).shift(-snaps_per_hour)
        ok = later.notna()
        later = later[ok].astype(bool)
        same = (now[ok] == later).mean()
        turns_on = (~now[ok] & later).mean()
        print(
            f"{col} >= {thr:.0%}: same 1h later {same:.1%};"
            f" switches on within the hour {turns_on:.1%}"
        )


def feed_freshness_by_hour(data_dir: Path) -> None:
    """Freshest-station age from the quality reports, to tune day/night limits."""
    header("7. Freshest station age (minutes) by London hour")
    rows = []
    for path in glob.glob(str(data_dir / config.QUALITY_DIR / "date=*" / "tfl-*.json")):
        report = json.loads(Path(path).read_text())
        stamp = pd.Timestamp(Path(path).stem.split("-", 1)[1]).tz_convert(config.LONDON_TZ)
        for check in report["checks"]:
            age = check.get("details", {}).get("freshest_age_minutes")
            if check["name"] == "feed_freshness" and age is not None:
                rows.append((stamp.hour, age))
    if not rows:
        print("no feed_freshness results yet")
        return
    ages = pd.DataFrame(rows, columns=["hour", "age"])
    print(ages.groupby("hour").age.agg(["count", "median", "max"]).round(1).T.to_string())


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--data-dir", type=Path, default=config.DEFAULT_DATA_DIR)
    args = parser.parse_args()
    pd.set_option("display.width", 200)

    con = connect(args.data_dir)
    snapshot_timing(con)
    station_quirks(con)
    daily_pattern(con)
    st = station_locations(con)
    compare_areas(st)
    areas = area_states(con, st)
    threshold_sensitivity(areas)
    persistence_strength(areas)
    feed_freshness_by_hour(args.data_dir)


if __name__ == "__main__":
    main()
