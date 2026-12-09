"""Tests for grouping stations into areas (k-means, saved map, new stations)."""

import numpy as np
import pandas as pd
import pytest

from bikeshare import areas, storage

pytest.importorskip("sklearn")  # k-means lives in the `model` extra

# Three tight clusters, clearly separated west -> east, with TfL-style names.
CLUSTERS = [
    ("Paddington", 51.515, -0.180),
    ("Holborn", 51.517, -0.115),
    ("Canary Wharf", 51.505, -0.020),
]


def make_stations(per_cluster: int = 5, seed: int = 1) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    rows = []
    for c, (hood, lat, lon) in enumerate(CLUSTERS):
        for i in range(per_cluster):
            rows.append(
                {
                    "station_id": f"BikePoints_{c}{i}",
                    "name": f"Street {i} , {hood}",
                    "lat": lat + rng.normal(0, 0.002),
                    "lon": lon + rng.normal(0, 0.002),
                }
            )
    return pd.DataFrame(rows)


@pytest.fixture
def station_map() -> pd.DataFrame:
    return areas.fit_areas(make_stations(), n_areas=3)


def test_neighbourhood_is_text_after_last_comma():
    assert areas.neighbourhood("River Street , Clerkenwell") == "Clerkenwell"
    assert areas.neighbourhood("No comma") == "No comma"


def test_fit_finds_the_clusters_numbered_west_to_east(station_map):
    assert len(station_map) == 15
    names = station_map.drop_duplicates("area_id").set_index("area_id")["area_name"]
    assert names.to_dict() == {0: "Paddington", 1: "Holborn", 2: "Canary Wharf"}
    # Every station landed with its own cluster.
    hood = station_map["name"].map(areas.neighbourhood)
    assert (hood == station_map["area_name"]).all()


def test_fit_is_repeatable_and_ignores_input_order():
    stations = make_stations()
    first = areas.fit_areas(stations, n_areas=3)
    shuffled = areas.fit_areas(stations.sample(frac=1, random_state=7), n_areas=3)
    pd.testing.assert_frame_equal(first, shuffled)


def test_fit_drops_stations_without_location():
    stations = make_stations()
    stations.loc[0, "lat"] = np.nan
    assert len(areas.fit_areas(stations, n_areas=3)) == 14


def test_fit_needs_at_least_one_station_per_area():
    with pytest.raises(ValueError, match="at least 4"):
        areas.fit_areas(make_stations(per_cluster=1), n_areas=4)


def test_duplicate_area_names_get_a_number():
    stations = make_stations()
    stations["name"] = "Street , Hyde Park"  # every station in the same neighbourhood
    names = areas.fit_areas(stations, n_areas=3)["area_name"].unique()
    assert sorted(names) == ["Hyde Park", "Hyde Park 2", "Hyde Park 3"]


def test_assign_keeps_saved_area_even_if_coordinates_move(station_map):
    stations = station_map[["station_id", "lat", "lon"]].copy()
    # TfL nudges a Paddington station far east; it must keep its saved area.
    stations.loc[0, "lon"] = -0.020
    result = areas.assign_areas(stations, station_map)
    assert result.loc[0, "area_id"] == station_map.loc[0, "area_id"]
    assert not result["new_station"].any()


def test_assign_puts_new_station_in_nearest_area(station_map):
    new = pd.DataFrame(
        {"station_id": ["BikePoints_new"], "lat": [51.506], "lon": [-0.025]}  # near Canary Wharf
    )
    result = areas.assign_areas(new, station_map)
    assert result.loc[0, "area_name"] == "Canary Wharf"
    assert result.loc[0, "new_station"]


def test_assign_new_station_without_location_gets_no_area(station_map):
    new = pd.DataFrame({"station_id": ["BikePoints_x"], "lat": [np.nan], "lon": [np.nan]})
    result = areas.assign_areas(new, station_map)
    assert pd.isna(result.loc[0, "area_id"])
    assert result.loc[0, "new_station"]


def test_save_and_load_round_trip(station_map, tmp_path):
    path = areas.save_area_map(station_map, tmp_path / "ref" / "map.csv")
    loaded = areas.load_area_map(path)
    assert list(loaded.columns) == areas.MAP_COLUMNS
    assert loaded["station_id"].tolist() == station_map["station_id"].tolist()
    assert (loaded["area_id"] == station_map["area_id"]).all()
    assert np.allclose(loaded["lat"], station_map["lat"], atol=1e-6)


def _store_snapshot(data_dir):
    snap = make_stations()
    snap["fetched_at"] = pd.Timestamp("2026-12-09 12:00", tz="UTC")
    storage.write_tfl(snap, data_dir)


def test_cli_fits_and_saves(tmp_path, capsys):
    _store_snapshot(tmp_path / "data")
    out = tmp_path / "map.csv"
    args = ["--data-dir", str(tmp_path / "data"), "--out", str(out), "--n-areas", "3"]
    assert areas.main(args) == 0
    assert len(areas.load_area_map(out)) == 15
    assert "15 stations in 3 areas" in capsys.readouterr().out


def test_cli_refuses_to_overwrite_without_force(tmp_path):
    _store_snapshot(tmp_path / "data")
    out = tmp_path / "map.csv"
    out.write_text("existing")
    args = ["--data-dir", str(tmp_path / "data"), "--out", str(out), "--n-areas", "3"]
    assert areas.main(args) == 1
    assert out.read_text() == "existing"
    assert areas.main([*args, "--force"]) == 0


def test_cli_fails_without_snapshots(tmp_path):
    assert areas.main(["--data-dir", str(tmp_path), "--out", str(tmp_path / "m.csv")]) == 1
