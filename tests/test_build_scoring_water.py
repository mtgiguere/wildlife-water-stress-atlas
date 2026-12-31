"""
test_build_scoring_water.py

Tests for scripts/build_scoring_water.py and the scripts that read its output.

TESTING STRATEGY:
-----------------
Real (tiny) GeoPackages, no mocked readers: HydroRivers reads any OGR file, so a
small GeoPackage stands in for the 1.5M-segment geodatabase. Only the PostGIS
write is mocked. An integration test checks the real layer is dense enough.

FUNCTION COVERAGE:
------------------
- build_scoring_water(base, rivers)
- export_scoring_water(base_path, hydrorivers_path, output_path)
- main()
- load_postgis.load_water()
"""

from pathlib import Path
from unittest.mock import MagicMock, patch

import geopandas as gpd
import pytest
from shapely.geometry import LineString, MultiLineString, box

import scripts.export_stress as export_stress
import scripts.load_postgis as load_postgis
from scripts.build_scoring_water import BASE_WATER_PATH, HYDRORIVERS_PATH, SCORING_WATER_PATH, build_scoring_water, export_scoring_water, main

SCHEMA = {"source_id", "water_type", "mechanism", "permanence", "reliability", "months_water", "region", "geometry"}


@pytest.fixture
def base():
    return gpd.GeoDataFrame(
        {
            "source_id": ["permanent_water_0"],
            "water_type": ["permanent_water"],
            "mechanism": ["WaterMechanism.PERMANENT_SURFACE"],
            "permanence": ["permanent"],
            "reliability": [0.9],
            "months_water": [12],
            "region": ["africa"],
        },
        geometry=[box(30, 0, 31, 1)],
        crs="EPSG:4326",
    )


@pytest.fixture
def paths(tmp_path, base):
    base_path, rivers_path = tmp_path / "base.gpkg", tmp_path / "rivers.gpkg"
    base.to_file(base_path)
    segments = [MultiLineString([LineString([(20, -5), (21, -5)])]), MultiLineString([LineString([(22, -6), (23, -6)])])]
    gpd.GeoDataFrame({"ORD_STRA": [1, 3]}, geometry=segments, crs="EPSG:4326").to_file(rivers_path)
    return base_path, rivers_path, tmp_path / "out" / "scoring.gpkg"


def test_export_keeps_base_features_and_adds_every_river(paths):
    export_scoring_water(*paths)
    out = gpd.read_file(paths[2])

    assert out["water_type"].value_counts().to_dict() == {"river": 2, "permanent_water": 1}
    assert set(out.columns) == SCHEMA
    assert out["source_id"].is_unique
    assert out.crs.to_epsg() == 4326
    assert out.notna().all().all()


def test_river_ids_do_not_collide_with_base_rivers(base):
    """Base already has Natural Earth rivers named river_0…; HydroRivers numbers from 0 too."""
    base["source_id"] = ["river_0"]
    rivers = base.copy()

    out = build_scoring_water(base, rivers)

    assert len(out) == 2
    assert out["source_id"].is_unique


@pytest.mark.parametrize("empty", ["base", "rivers"])
def test_an_empty_input_is_an_error(base, empty):
    """A silently missing source is how the sparse layer brought back false-red hippos."""
    inputs = {"base": base, "rivers": base.copy()}
    inputs[empty] = base.iloc[:0]
    with pytest.raises(ValueError, match=empty):
        build_scoring_water(**inputs)


def test_failed_build_leaves_the_existing_layer_untouched(paths):
    base_path, rivers_path, output_path = paths
    export_scoring_water(base_path, rivers_path, output_path)
    before = output_path.read_bytes()

    with patch.object(gpd.GeoDataFrame, "to_file", side_effect=OSError("disk full")), pytest.raises(OSError):
        export_scoring_water(base_path, rivers_path, output_path)

    assert output_path.read_bytes() == before


def test_main_uses_the_default_paths():
    with patch("scripts.build_scoring_water.export_scoring_water") as mock_export:
        main()
    mock_export.assert_called_once_with(BASE_WATER_PATH, HYDRORIVERS_PATH, SCORING_WATER_PATH)


def test_scoring_neither_reads_nor_writes_the_browser_display_layer():
    """The display file drops every seasonal source and coarsens shapes by up to
    ~10 km, and 1.5M rivers must never reach a browser."""
    assert "water_africa_simplified.gpkg" not in {BASE_WATER_PATH.name, SCORING_WATER_PATH.name}


def test_both_scoring_paths_read_the_scoring_layer():
    """POINTS (via PostGIS) and STRESS (in memory) must score against the same water."""
    assert export_stress.DEFAULT_WATER_PATH == SCORING_WATER_PATH

    engine = MagicMock()
    with patch.object(load_postgis, "ENGINE", engine), patch("scripts.load_postgis.gpd.read_file") as read:
        read.return_value.__getitem__.return_value.unique.return_value = ["river", "pan"]
        load_postgis.load_water()

    assert Path(read.call_args.args[0]) == SCORING_WATER_PATH
    # One transaction: a failed load must not leave water_sources missing or partial.
    connection = engine.begin.return_value.__enter__.return_value
    read.return_value.to_postgis.assert_called_once_with("water_sources", connection, if_exists="replace", index=False, chunksize=50_000)
    # knn_query searches one type at a time; without a per-type index, finding a rare
    # type means walking past every nearer river.
    executed = " ".join(str(call.args[0]) for call in connection.execute.call_args_list)
    # "lake" has no rows here but species can use it: unindexed, looking for a type
    # that is absent walks the whole table for every occurrence.
    for water_type in ("river", "pan", "lake"):
        assert f"USING GIST (geometry) WHERE water_type = '{water_type}'" in executed


@pytest.mark.parametrize("script", sorted(Path("scripts").glob("*.py")), ids=lambda p: p.name)
def test_scripts_do_not_import_each_other(script):
    """`python scripts/x.py` puts scripts/ on the path, not the repo root, so
    `from scripts...` works under pytest and crashes when run as documented."""
    assert "from scripts" not in script.read_text(encoding="utf-8")


@pytest.mark.parametrize("script", sorted(Path("scripts").glob("*.py")), ids=lambda p: p.name)
def test_database_urls_name_the_installed_driver(script):
    """A bare postgresql:// means psycopg2 on SQLAlchemy 2.0 but psycopg (not a
    dependency of ours) from 2.1, so it crashes on any fresh install."""
    assert "postgresql://" not in script.read_text(encoding="utf-8")


@pytest.mark.integration
def test_real_scoring_layer_contains_hydrorivers():
    from pyogrio import read_info

    assert read_info(SCORING_WATER_PATH)["features"] > 1_500_000
