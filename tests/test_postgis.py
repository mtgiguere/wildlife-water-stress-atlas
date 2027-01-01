"""
test_postgis.py

Loads a tiny world into a REAL PostGIS, exports it, and checks the files written.
The unit tests mock the database, and once passed while the query could not run.

These replace the water and occurrence tables, so they use their own variable and
refuse any database whose name does not end in _test:

    docker run -d --rm --name atlas-test-db -p 55432:5432 -e POSTGRES_HOST_AUTH_METHOD=trust -e POSTGRES_DB=atlas_test postgis/postgis:16-3.4
    WILDLIFE_ATLAS_TEST_DB_URL=postgresql+psycopg2://postgres@127.0.0.1:55432/atlas_test pytest -m postgis --no-cov
"""

import os

import geopandas as gpd
import pytest
from pyproj import Geod
from shapely.geometry import LineString, Point, box
from sqlalchemy import create_engine, text

import scripts.load_postgis as load_postgis
from scripts.export_stress import compute_species_stress
from scripts.export_stress_scores import export_stress_scores
from wildlife_water_stress_atlas.config.species import SPECIES_CONFIG

pytestmark = pytest.mark.postgis

HIPPO, FLAMINGO = "Hippopotamus amphibius", "Phoenicopterus roseus"

WATER = [
    # type, flow_m3s, area_km2, months_water, geometry
    ("river", 0.01, None, 12, LineString([(30.001, 0), (30.001, 0.2)])),  # a trickle
    ("river", 50.0, None, 12, LineString([(30.05, 0), (30.05, 0.2)])),
    ("lake", None, 500.0, 12, box(31, 0, 31.2, 0.2)),
    ("salt_pan", None, 80.0, 4, box(32, 0, 32.1, 0.1)),
    ("river", 50.0, None, 12, LineString([(29, -1), (29, -0.9)])),
    ("river", 50.0, None, 12, LineString([(33, 1), (33, 1.1)])),
    # Far south a degree east is shorter than a degree north: from (20, -34) the first
    # of these is nearer in degrees (0.10 against 0.11), the second in metres.
    ("river", 50.0, None, 12, LineString([(19.95, -33.9), (20.05, -33.9)])),
    ("river", 50.0, None, 12, LineString([(20.11, -34.05), (20.11, -33.95)])),
]
# Beside the trickle, in the lake, beside the salt pan, outside the mapped area, and far south.
OCCURRENCES = [Point(30.0, 0.1), Point(31.1, 0.1), Point(31.995, 0.05), Point(60, 50), Point(20, -34)]
FAR_SOUTH = 4


@pytest.fixture(scope="module")
def engine():
    engine = create_engine(os.environ["WILDLIFE_ATLAS_TEST_DB_URL"])
    assert engine.url.database.endswith("_test"), "refusing to overwrite a database that is not named *_test"
    return engine


@pytest.fixture(scope="module")
def water():
    kinds, flows, areas, months, shapes = zip(*WATER, strict=True)
    return gpd.GeoDataFrame(
        {"source_id": [f"w{i}" for i in range(len(WATER))], "water_type": kinds, "flow_m3s": flows, "area_km2": areas, "months_water": months},
        geometry=list(shapes),
        crs="EPSG:4326",
    ).astype({"flow_m3s": float, "area_km2": float})


@pytest.fixture(scope="module")
def occurrences():
    n = len(OCCURRENCES)
    return gpd.GeoDataFrame({"species": ["x"] * n, "year": [2020, 2021, 2022, 2023, 2024], "month": [1, 7, 8, 12, 2]}, geometry=OCCURRENCES, crs="EPSG:4326")


@pytest.fixture(scope="module")
def loaded(engine, water, occurrences, tmp_path_factory):
    """The real loader, run on small files in place of the real ones."""
    data = tmp_path_factory.mktemp("data")
    water.to_file(data / "water.gpkg")
    for cfg in SPECIES_CONFIG.values():
        occurrences.to_file(data / cfg["gbif_cache_file"])

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(load_postgis, "SCORING_WATER_PATH", data / "water.gpkg")
        patch.setattr(load_postgis, "DATA_DIR", data)
        for _ in range(2):  # the second load must replace the first, not fail or double it
            load_postgis.load_water(engine)
            load_postgis.load_occurrences(engine)
    return engine


@pytest.mark.parametrize("species", SPECIES_CONFIG)
def test_points_and_stress_views_agree_on_water(loaded, water, occurrences, species, tmp_path):
    """Two implementations of one rule (SQL and GeoPandas), compared for every species."""
    export_stress_scores(loaded, species, tmp_path / "out.geojson")
    points = gpd.read_file(tmp_path / "out.geojson").sort_values("year")

    roads = gpd.GeoDataFrame({"road_class": ["primary"]}, geometry=[Point(0, 0)], crs="EPSG:4326")
    settlements = gpd.GeoDataFrame({"settlement_class": ["town"]}, geometry=[Point(0, 0)], crs="EPSG:4326")
    stress = compute_species_stress(occurrences, water=water, roads=roads, settlements=settlements, species=species)

    assert points["month"].tolist() == [1, 7, 8, 12, 2]
    assert points["stress_score"].tolist() == pytest.approx(stress["stress_water"].tolist(), rel=0.001, abs=1e-6, nan_ok=True)
    covered = points["stress_score"].notna().tolist()
    assert covered == [True, True, True, False, True]
    assert points["water_type"][covered].tolist() == stress["water_type"][covered].tolist()


def test_exported_scores_respect_what_each_species_can_use(loaded, tmp_path):
    results = {}
    for species in (HIPPO, FLAMINGO):
        export_stress_scores(loaded, species, tmp_path / "out.geojson")
        results[species] = gpd.read_file(tmp_path / "out.geojson").sort_values("year").reset_index(drop=True)

    # The trickle is 110 m away but too small for a hippo; the real river is 5.5 km away.
    assert results[HIPPO]["distance_m"][0] == pytest.approx(5_566, rel=0.01)
    assert results[HIPPO]["distance_m"][1] == 0
    assert results[HIPPO]["water_type"][2] != "salt_pan"
    assert results[FLAMINGO]["water_type"][2] == "salt_pan"


def test_nearest_water_is_nearest_in_metres_not_degrees(loaded, tmp_path):
    export_stress_scores(loaded, HIPPO, tmp_path / "out.geojson")
    far_south = gpd.read_file(tmp_path / "out.geojson").sort_values("year").iloc[FAR_SOUTH]
    expected = Geod(ellps="WGS84").line_length([20, 20.11], [-34, -34])
    assert far_south["distance_m"] == pytest.approx(expected, rel=0.001)


def test_reloading_replaces_the_tables(loaded):
    with loaded.connect() as connection:
        assert connection.execute(text("SELECT count(*) FROM water_sources")).scalar() == len(WATER)
        assert connection.execute(text("SELECT count(*) FROM occurrences_loxodonta_africana")).scalar() == len(OCCURRENCES)
