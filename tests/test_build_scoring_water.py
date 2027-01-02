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
- build_scoring_water(base, rivers, lakes, waterholes)
- export_scoring_water(base_path, hydrorivers_path, seasonality_path, gauges_path, glwd_path, osm_path, output_path)
- main()
- load_postgis.load_water()
"""

from pathlib import Path
from unittest.mock import MagicMock, patch

import geopandas as gpd
import numpy as np
import pandas as pd
import pytest
import rasterio
from affine import Affine
from shapely.geometry import LineString, MultiLineString, Point, box

import scripts.export_stress as export_stress
import scripts.load_postgis as load_postgis
from scripts.build_scoring_water import (
    BASE_WATER_PATH,
    GLWD_PATH,
    HYDRORIVERS_PATH,
    OSM_WATER_PATH,
    RIVER_GAUGES_PATH,
    RIVER_SEASONALITY_PATH,
    SCORING_WATER_PATH,
    build_scoring_water,
    export_scoring_water,
    main,
)
from wildlife_water_stress_atlas.analytics.water_access import filter_accessible_water, usable_water_sql
from wildlife_water_stress_atlas.config.species import get_stressor_params

SCHEMA = {"source_id", "water_type", "mechanism", "permanence", "reliability", "months_water", "region", "flow_m3s", "area_km2", "geometry"}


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
    gpd.GeoDataFrame({"HYRIV_ID": [1, 2], "DIS_AV_CMS": [0.05, 120.0], "NEXT_DOWN": [0, 0], "UPLAND_SKM": [50.0, 9000.0]}, geometry=segments, crs="EPSG:4326").to_file(rivers_path)
    seasonality_path = tmp_path / "seasonality.csv"
    pd.DataFrame({"HYRIV_ID": [1, 2], "predprob30": [0.9, 0.1]}).to_csv(seasonality_path, index=False)
    gauges_path = tmp_path / "gauges.csv"
    pd.DataFrame({"HYRIV_ID": [1], "runs_dry": [True]}).to_csv(gauges_path, index=False)
    glwd_path = tmp_path / "glwd.tif"
    # Two-degree pixels from 20E, 10N: freshwater lake, reservoir, then a wetland the base already holds.
    pixels = np.array([[1, 0, 3], [0, 0, 0], [9, 0, 0]], dtype=np.uint8)
    with rasterio.open(glwd_path, "w", driver="GTiff", width=3, height=3, count=1, dtype="uint8", crs="EPSG:4326", transform=Affine(2, 0, 20, 0, -2, 10)) as dst:
        dst.write(pixels, 1)
    osm_path = tmp_path / "osm.gpkg"
    gpd.GeoDataFrame({"osm_id": ["node/1", "way/2"], "salty": [False, True]}, geometry=[Point(16, -19), box(17, -19, 17.1, -18.9)], crs="EPSG:4326").to_file(osm_path)
    return base_path, rivers_path, seasonality_path, gauges_path, glwd_path, osm_path, tmp_path / "out" / "scoring.gpkg"


def test_export_keeps_base_features_and_adds_every_river_and_lake(paths):
    export_scoring_water(*paths)
    out = gpd.read_file(paths[6])

    assert out["water_type"].value_counts().to_dict() == {"river": 2, "lake": 2, "permanent_water": 2, "saline_lake": 1}
    assert set(out.columns) == SCHEMA
    assert out["source_id"].is_unique
    assert out.crs.to_epsg() == 4326
    assert out.drop(columns=["flow_m3s", "area_km2"]).notna().all().all()


def test_export_records_the_size_of_each_source(paths):
    """Biologists set minimum sizes: flow for rivers, area for everything with one."""
    export_scoring_water(*paths)
    out = gpd.read_file(paths[6])
    is_river = out["water_type"] == "river"

    assert sorted(out.loc[is_river, "flow_m3s"]) == pytest.approx([0.05, 120.0])
    assert out.loc[is_river, "area_km2"].isna().all()
    assert out.loc[~is_river, "flow_m3s"].isna().all()
    # One square degree at the equator is ~12,300 km2. Web Mercator would inflate lakes away from it.
    assert out.loc[out["source_id"] == "permanent_water_0", "area_km2"].item() == pytest.approx(12_300, rel=0.01)


def test_a_species_needing_year_round_water_loses_the_seasonal_river(paths, monkeypatch):
    """min_months_water could never catch a river: every one said 12."""
    export_scoring_water(*paths)
    out = gpd.read_file(paths[6])
    monkeypatch.setitem(get_stressor_params("Hippopotamus amphibius", "water"), "min_flow_m3s", 0.01)
    assert sorted(filter_accessible_water(out, "Hippopotamus amphibius").query("water_type == 'river'")["flow_m3s"]) == [0.05, 120.0]

    monkeypatch.setitem(get_stressor_params("Hippopotamus amphibius", "water"), "min_months_water", 12)
    assert filter_accessible_water(out, "Hippopotamus amphibius").query("water_type == 'river'")["flow_m3s"].tolist() == [120.0]


def test_waterholes_are_year_round_and_salty_ones_are_kept_apart(paths):
    export_scoring_water(*paths)
    osm = gpd.read_file(paths[6]).query("source_id.str.startswith('osm_')").set_index("source_id")

    assert osm["water_type"].to_dict() == {"osm_node/1": "permanent_water", "osm_way/2": "saline_lake"}
    assert osm["months_water"].tolist() == [12, 12]
    assert osm["permanence"].tolist() == ["permanent"] * 2


def test_building_without_river_predictions_is_an_error(paths):
    paths[2].unlink()
    with pytest.raises(FileNotFoundError):
        export_scoring_water(*paths)


def test_a_gauge_overrules_the_prediction(paths):
    """Kruger's Sabie and Crocodile are predicted to stop; their gauges say they rarely do."""
    pd.DataFrame({"HYRIV_ID": [1, 2], "runs_dry": [False, True]}).to_csv(paths[3], index=False)
    export_scoring_water(*paths)
    rivers = gpd.read_file(paths[6]).query("water_type == 'river'").set_index("flow_m3s")

    assert rivers["permanence"].to_dict() == {0.05: "permanent", 120.0: "seasonal"}
    assert rivers["months_water"].to_dict() == {0.05: 12, 120.0: 11}


def test_building_without_river_gauges_is_an_error(paths):
    paths[3].unlink()
    with pytest.raises(FileNotFoundError):
        export_scoring_water(*paths)


def test_salt_pans_are_separated_from_fresh_pans(base):
    """The cached base predates the salt_pan type and labels both 'pan'."""
    pans = gpd.GeoDataFrame({**{c: [base[c].item()] * 2 for c in base.columns if c != "geometry"}}, geometry=[box(1, 1, 2, 2), box(3, 3, 4, 4)], crs="EPSG:4326")
    pans["water_type"], pans["permanence"] = "pan", ["ephemeral", "seasonal"]
    pans["source_id"] = ["pan_0", "pan_1"]

    out = build_scoring_water(pans, base.assign(source_id="r"), base.assign(source_id="l"), base.assign(source_id="o"))

    assert dict(zip(out["source_id"], out["water_type"], strict=True)) == {
        "pan_0": "pan",
        "pan_1": "salt_pan",
        "hydrorivers_r": "permanent_water",
        "glwd_l": "permanent_water",
        "osm_o": "permanent_water",
    }


def test_a_base_that_already_has_lakes_does_not_double_them(base):
    out = build_scoring_water(
        gpd.GeoDataFrame(pd.concat([base, base.assign(water_type="lake", source_id="lake_0")], ignore_index=True)),
        base.assign(water_type="river"),
        base.assign(water_type="lake"),
        base.copy(),
    )
    assert (out["water_type"] == "lake").sum() == 1


def test_base_rivers_are_replaced(base):
    """The base's Natural Earth rivers all say year-round, so its Limpopo hid the seasonal one."""
    with_river = gpd.GeoDataFrame(pd.concat([base, base.assign(water_type="river", source_id="river_0")], ignore_index=True))
    rivers = base.assign(water_type="river", source_id="river_0", permanence="seasonal", months_water=11)

    out = build_scoring_water(with_river, rivers, base.assign(water_type="lake"), base.copy())

    assert out.loc[out["water_type"] == "river", ["source_id", "permanence"]].to_numpy().tolist() == [["hydrorivers_river_0", "seasonal"]]
    assert out["source_id"].is_unique


@pytest.mark.parametrize("empty", ["base", "rivers", "lakes", "waterholes"])
def test_an_empty_input_is_an_error(base, empty):
    """A silently missing source is how the sparse layer brought back false-red hippos."""
    inputs = {"base": base, "rivers": base.copy(), "lakes": base.copy(), "waterholes": base.copy()}
    inputs[empty] = base.iloc[:0]
    with pytest.raises(ValueError, match=empty):
        build_scoring_water(**inputs)


def test_failed_build_leaves_the_existing_layer_untouched(paths):
    output_path = paths[6]
    export_scoring_water(*paths)
    before = output_path.read_bytes()

    with patch.object(gpd.GeoDataFrame, "to_file", side_effect=OSError("disk full")), pytest.raises(OSError):
        export_scoring_water(*paths)

    assert output_path.read_bytes() == before


def test_main_uses_the_default_paths():
    with patch("scripts.build_scoring_water.export_scoring_water") as mock_export:
        main()
    mock_export.assert_called_once_with(BASE_WATER_PATH, HYDRORIVERS_PATH, RIVER_SEASONALITY_PATH, RIVER_GAUGES_PATH, GLWD_PATH, OSM_WATER_PATH, SCORING_WATER_PATH)


def test_scoring_neither_reads_nor_writes_the_browser_display_layer():
    """The display file drops every seasonal source and coarsens shapes by up to
    ~10 km, and 1.5M rivers must never reach a browser."""
    assert "water_africa_simplified.gpkg" not in {BASE_WATER_PATH.name, SCORING_WATER_PATH.name}


def test_both_scoring_paths_read_the_scoring_layer():
    """POINTS (via PostGIS) and STRESS (in memory) must score against the same water."""
    assert export_stress.DEFAULT_WATER_PATH == SCORING_WATER_PATH

    engine = MagicMock()
    with patch("scripts.load_postgis.gpd.read_file") as read:
        read.return_value.__getitem__.return_value.unique.return_value = ["river", "pan"]
        load_postgis.load_water(engine)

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
        assert f"USING GIST ((geometry::geography)) WHERE water_type = '{water_type}'" in executed
    # A species' minimum size gets an index too, or each search walks past every smaller source.
    for predicate in usable_water_sql("Hippopotamus amphibius").values():
        assert f"USING GIST ((geometry::geography)) WHERE {predicate}" in executed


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


@pytest.mark.integration
@pytest.mark.parametrize(
    "name,lon,lat,min_km2",
    [("Victoria", 33.0, -1.0, 60_000), ("Tanganyika", 29.5, -6.0, 30_000), ("Malawi", 34.5, -12.0, 25_000), ("Kariba", 28.0, -17.0, 4_000)],
)
def test_real_scoring_layer_contains_the_great_lakes(name, lon, lat, min_km2):
    """Nothing supplied freshwater lakes, and river lines drawn through them hid it."""
    at_point = gpd.read_file(SCORING_WATER_PATH, bbox=(lon, lat, lon, lat))
    lake = at_point[(at_point["water_type"] == "lake") & at_point.contains(Point(lon, lat))]
    assert len(lake) == 1, name
    assert lake["area_km2"].item() > min_km2


@pytest.mark.integration
@pytest.mark.parametrize(
    "name,lon,lat,permanence",
    [
        ("Zambezi", 25.85, -17.92, "permanent"),
        ("Okavango", 21.79, -18.28, "permanent"),
        ("Mara", 35.02, -1.54, "permanent"),
        ("Limpopo", 29.99, -22.22, "seasonal"),
        ("Shashe", 29.25, -22.10, "seasonal"),
        ("Sabie at Lower Sabie", 31.92, -25.12, "permanent"),
        ("Crocodile at Crocodile Bridge", 31.89, -25.36, "permanent"),
        ("Ewaso Ng'iro", 38.66, 1.06, "seasonal"),
    ],
)
def test_real_scoring_layer_knows_which_rivers_run_dry(name, lon, lat, permanence):
    near = gpd.read_file(SCORING_WATER_PATH, bbox=(lon - 0.08, lat - 0.08, lon + 0.08, lat + 0.08))
    assert near.loc[near["flow_m3s"].idxmax(), "permanence"] == permanence, name


@pytest.mark.integration
def test_every_river_in_the_real_scoring_layer_has_a_flow():
    """One without came from another map, which labels every river year-round."""
    assert gpd.read_file(SCORING_WATER_PATH, where="water_type = 'river' AND flow_m3s IS NULL", rows=1).empty


@pytest.mark.integration
@pytest.mark.parametrize("name,lon,lat", [("Chudob, Etosha", 16.93, -18.86), ("Ngweshla, Hwange", 27.0, -19.0)])
def test_real_scoring_layer_contains_year_round_waterholes(name, lon, lat):
    near = gpd.read_file(SCORING_WATER_PATH, bbox=(lon - 0.15, lat - 0.15, lon + 0.15, lat + 0.15))
    assert near["source_id"].str.startswith("osm_").any(), name
