"""
test_export_road_threats.py

Tests for scripts/export_road_threats.py

TESTING STRATEGY:
-----------------
compute_road_threats() accepts GeoDataFrames directly — tested with real fixtures,
no mocking needed (it is pure spatial computation over small test data).

export_road_threat() and export_all_road_threats() do file I/O — gpd.read_file
and load_all_threats are mocked so tests run without real data on disk.

FUNCTION COVERAGE:
------------------
- compute_road_threats(occurrences, roads, scientific_name)
- export_road_threat(occurrences_path, roads_path, output_path, scientific_name)
- export_all_road_threats(data_dir, roads_path, output_dir)
- main()
"""

import json
from pathlib import Path
from unittest.mock import patch

import geopandas as gpd
import pandas as pd
import pytest
from shapely.geometry import LineString, Point

from wildlife_water_stress_atlas.config.species import SPECIES_CONFIG

# ---------------------------------------------------------------------------
# Shared fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def mock_occurrences():
    return gpd.GeoDataFrame(
        {"species": ["Hyperolius marmoratus"], "year": [2020]},
        geometry=[Point(1, 0)],
        crs="EPSG:4326",
    )


@pytest.fixture
def mock_roads():
    """Normalized roads GDF as OSMRoads.load() produces.

    The second road is an EXTENT ANCHOR: far from every test occurrence (never
    the nearest), it widens the layer's bounding box the way a continental layer
    does, so occurrences near x=0 count as covered (see within_layer_extent).
    """
    return gpd.GeoDataFrame(
        {
            "road_class": ["primary", "primary"],
            "source_id": ["road_0", "road_anchor"],
            "region": ["africa", "africa"],
        },
        geometry=[LineString([(0, -1), (0, 1)]), LineString([(10, -10), (10, 10)])],
        crs="EPSG:4326",
    )


@pytest.fixture
def mock_result_gdf():
    """Pre-computed result GDF — used when mocking compute_road_threats."""
    return gpd.GeoDataFrame(
        {
            "species": ["Hyperolius marmoratus"],
            "year": [2020],
            "distance_to_road_m": [500.0],
            "road_class": ["primary"],
            "road_threat_score": [0.4],
        },
        geometry=[Point(1, 0)],
        crs="EPSG:4326",
    )


# ---------------------------------------------------------------------------
# compute_road_threats — pure computation, no mocking
# ---------------------------------------------------------------------------


def test_compute_road_threats_returns_geodataframe(mock_occurrences, mock_roads):
    from scripts.export_road_threats import compute_road_threats

    result = compute_road_threats(mock_occurrences, mock_roads, "Hyperolius marmoratus")

    assert isinstance(result, gpd.GeoDataFrame)


def test_compute_road_threats_adds_road_threat_score(mock_occurrences, mock_roads):
    from scripts.export_road_threats import compute_road_threats

    result = compute_road_threats(mock_occurrences, mock_roads, "Hyperolius marmoratus")

    assert "road_threat_score" in result.columns


def test_compute_road_threats_score_is_in_valid_range(mock_occurrences, mock_roads):
    from scripts.export_road_threats import compute_road_threats

    result = compute_road_threats(mock_occurrences, mock_roads, "Hyperolius marmoratus")

    assert result["road_threat_score"].between(0.0, 1.0).all()


def test_compute_road_threats_adds_distance_and_class_columns(mock_occurrences, mock_roads):
    from scripts.export_road_threats import compute_road_threats

    result = compute_road_threats(mock_occurrences, mock_roads, "Hyperolius marmoratus")

    assert "distance_to_road_m" in result.columns
    assert "road_class" in result.columns


def test_compute_road_threats_flamingo_score_is_zero(mock_roads):
    """Flamingos fly — road_sensitivity=0.0, so all scores must be 0.0."""
    from scripts.export_road_threats import compute_road_threats

    occurrences = gpd.GeoDataFrame(
        {"species": ["Phoenicopterus roseus"], "year": [2020]},
        geometry=[Point(1, 0)],
        crs="EPSG:4326",
    )

    result = compute_road_threats(occurrences, mock_roads, "Phoenicopterus roseus")

    assert (result["road_threat_score"] == 0.0).all()


def test_compute_road_threats_frog_score_exceeds_elephant_score(mock_roads):
    """Reed frogs are more road-sensitive than elephants — scores must reflect that."""
    from scripts.export_road_threats import compute_road_threats

    occ = gpd.GeoDataFrame(
        {"species": ["placeholder"], "year": [2020]},
        geometry=[Point(0.001, 0)],
        crs="EPSG:4326",
    )

    frog_result = compute_road_threats(occ.assign(species="Hyperolius marmoratus"), mock_roads, "Hyperolius marmoratus")
    elephant_result = compute_road_threats(occ.assign(species="Loxodonta africana"), mock_roads, "Loxodonta africana")

    assert frog_result.iloc[0]["road_threat_score"] > elephant_result.iloc[0]["road_threat_score"]


def test_compute_road_threats_works_for_all_species(mock_roads):
    """Every species in SPECIES_CONFIG must produce a valid result — no KeyErrors."""
    from scripts.export_road_threats import compute_road_threats

    for scientific_name in SPECIES_CONFIG:
        occurrences = gpd.GeoDataFrame(
            {"species": [scientific_name], "year": [2020]},
            geometry=[Point(1, 0)],
            crs="EPSG:4326",
        )
        result = compute_road_threats(occurrences, mock_roads, scientific_name)
        assert result["road_threat_score"].between(0.0, 1.0).all()


# ---------------------------------------------------------------------------
# Out-of-extent occurrences are UNCOVERED, not scored
#
# WHY: nearest-feature distance always returns a number, so an occurrence the
# road layer does not cover is measured to wherever the data stops and gets a
# confident score. export_stress already marks these uncovered (fix #3 of the
# data-honesty pass); this view must agree with it, or the same occurrence reads
# "NO DATA" in STRESS and "NONE" here. Score, distance AND class are all
# meaningless out of extent, so all three are null.
# ---------------------------------------------------------------------------


def _road_occ(points):
    return gpd.GeoDataFrame(
        {"species": ["Hyperolius marmoratus"] * len(points), "year": [2020] * len(points)},
        geometry=points,
        crs="EPSG:4326",
    )


def test_compute_road_threats_leaves_an_out_of_extent_occurrence_unscored(mock_roads):
    from scripts.export_road_threats import compute_road_threats

    result = compute_road_threats(_road_occ([Point(50, 50)]), mock_roads, "Hyperolius marmoratus")

    row = result.iloc[0]
    assert pd.isna(row["road_threat_score"])
    assert pd.isna(row["distance_to_road_m"])
    assert pd.isna(row["road_class"])


def test_compute_road_threats_scores_only_the_covered_occurrences(mock_roads):
    from scripts.export_road_threats import compute_road_threats

    result = compute_road_threats(_road_occ([Point(1, 0), Point(50, 50)]), mock_roads, "Hyperolius marmoratus")

    assert 0.0 <= result.iloc[0]["road_threat_score"] <= 1.0
    assert result.iloc[0]["road_class"] is not None
    assert pd.isna(result.iloc[1]["road_threat_score"])


def test_compute_road_threats_treats_an_empty_layer_as_covering_nothing(mock_roads):
    """A layer that failed to load must not certify every occurrence as safe."""
    from scripts.export_road_threats import compute_road_threats

    result = compute_road_threats(_road_occ([Point(1, 0)]), mock_roads.iloc[0:0], "Hyperolius marmoratus")

    assert pd.isna(result.iloc[0]["road_threat_score"])


def test_export_road_threat_writes_json_null_for_an_uncovered_occurrence(tmp_path, mock_roads):
    """The frontend contract: an uncovered score reaches the map as JSON null —
    not NaN (invalid JSON), not 0 (an invented "no threat")."""
    from scripts.export_road_threats import export_road_threat

    occ_path = tmp_path / "occ.gpkg"
    _road_occ([Point(1, 0), Point(50, 50)]).to_file(occ_path, driver="GPKG")
    out = tmp_path / "out.geojson"

    export_road_threat(occ_path, tmp_path / "unused.gpkg", out, "Hyperolius marmoratus", roads=mock_roads)

    props = [f["properties"] for f in json.loads(out.read_text())["features"]]
    assert isinstance(props[0]["road_threat_score"], float)
    assert props[1]["road_threat_score"] is None
    assert props[1]["distance_to_road_m"] is None
    assert props[1]["road_class"] is None


# ---------------------------------------------------------------------------
# build_backbone_roads — pure subsetting + simplification for the map layer
# ---------------------------------------------------------------------------


@pytest.fixture
def mixed_class_roads():
    return gpd.GeoDataFrame(
        {"road_class": ["motorway", "trunk", "primary", "secondary", "tertiary"]},
        geometry=[LineString([(i, 0), (i + 1, 1)]) for i in range(5)],
        crs="EPSG:4326",
    )


def test_build_backbone_roads_returns_geodataframe(mixed_class_roads):
    from scripts.export_road_threats import build_backbone_roads

    assert isinstance(build_backbone_roads(mixed_class_roads), gpd.GeoDataFrame)


def test_build_backbone_roads_keeps_only_backbone_classes(mixed_class_roads):
    """Only motorway/trunk/primary survive — secondary and tertiary are dropped."""
    from scripts.export_road_threats import build_backbone_roads

    result = build_backbone_roads(mixed_class_roads)

    assert set(result["road_class"]) == {"motorway", "trunk", "primary"}


def test_build_backbone_roads_simplifies_geometry():
    """A many-vertex line is simplified to fewer vertices for web display."""
    from scripts.export_road_threats import build_backbone_roads

    zigzag = [(x / 50.0, (x % 2) / 50.0) for x in range(60)]
    roads = gpd.GeoDataFrame({"road_class": ["motorway"]}, geometry=[LineString(zigzag)], crs="EPSG:4326")

    result = build_backbone_roads(roads, tolerance=0.5)

    assert len(result.iloc[0].geometry.coords) < len(zigzag)


def test_build_backbone_roads_keeps_road_class_column(mixed_class_roads):
    from scripts.export_road_threats import build_backbone_roads

    assert "road_class" in build_backbone_roads(mixed_class_roads).columns


# ---------------------------------------------------------------------------
# export_backbone_roads — file I/O
# ---------------------------------------------------------------------------


def test_export_backbone_roads_writes_backbone_only_geojson(tmp_path, mixed_class_roads):
    from scripts.export_road_threats import export_backbone_roads

    out = tmp_path / "roads_backbone.geojson"
    with patch("scripts.export_road_threats.load_all_threats", return_value=mixed_class_roads):
        export_backbone_roads(roads_path=tmp_path / "roads.gpkg", output_path=out)

    assert out.exists()
    data = json.load(open(out))
    assert data["type"] == "FeatureCollection"
    assert {f["properties"]["road_class"] for f in data["features"]} == {"motorway", "trunk", "primary"}


def test_export_backbone_roads_creates_output_directory(tmp_path, mixed_class_roads):
    from scripts.export_road_threats import export_backbone_roads

    out = tmp_path / "deep" / "nested" / "roads_backbone.geojson"
    with patch("scripts.export_road_threats.load_all_threats", return_value=mixed_class_roads):
        export_backbone_roads(roads_path=tmp_path / "roads.gpkg", output_path=out)

    assert out.exists()


def test_export_backbone_roads_uses_preloaded_roads(tmp_path, mixed_class_roads):
    """When roads are passed in, the GPKG is not reloaded."""
    from scripts.export_road_threats import export_backbone_roads

    out = tmp_path / "rb.geojson"
    with patch("scripts.export_road_threats.load_all_threats") as mock_load:
        export_backbone_roads(roads_path=tmp_path / "roads.gpkg", output_path=out, roads=mixed_class_roads)
        mock_load.assert_not_called()

    assert out.exists()


# ---------------------------------------------------------------------------
# export_road_threat — file I/O mocked
# ---------------------------------------------------------------------------


def test_export_road_threat_writes_output_file(tmp_path, mock_occurrences, mock_roads, mock_result_gdf):
    from scripts.export_road_threats import export_road_threat

    output_path = tmp_path / "road_threats_gbif_hyperolius_marmoratus.geojson"

    with (
        patch("scripts.export_road_threats.gpd.read_file", return_value=mock_occurrences),
        patch("scripts.export_road_threats.load_all_threats", return_value=mock_roads),
        patch("scripts.export_road_threats.compute_road_threats", return_value=mock_result_gdf),
    ):
        export_road_threat(
            occurrences_path=tmp_path / "gbif.gpkg",
            roads_path=tmp_path / "roads.gpkg",
            output_path=output_path,
            scientific_name="Hyperolius marmoratus",
        )

    assert output_path.exists()


def test_export_road_threat_output_is_valid_geojson(tmp_path, mock_result_gdf):
    from scripts.export_road_threats import export_road_threat

    output_path = tmp_path / "road_threats.geojson"

    with (
        patch("scripts.export_road_threats.gpd.read_file", return_value=mock_result_gdf),
        patch("scripts.export_road_threats.load_all_threats", return_value=mock_result_gdf),
        patch("scripts.export_road_threats.compute_road_threats", return_value=mock_result_gdf),
    ):
        export_road_threat(
            occurrences_path=tmp_path / "gbif.gpkg",
            roads_path=tmp_path / "roads.gpkg",
            output_path=output_path,
            scientific_name="Hyperolius marmoratus",
        )

    with open(output_path) as f:
        data = json.load(f)

    assert data["type"] == "FeatureCollection"
    assert len(data["features"]) == 1


def test_export_road_threat_output_has_required_properties(tmp_path, mock_result_gdf):
    from scripts.export_road_threats import export_road_threat

    output_path = tmp_path / "road_threats.geojson"

    with (
        patch("scripts.export_road_threats.gpd.read_file", return_value=mock_result_gdf),
        patch("scripts.export_road_threats.load_all_threats", return_value=mock_result_gdf),
        patch("scripts.export_road_threats.compute_road_threats", return_value=mock_result_gdf),
    ):
        export_road_threat(
            occurrences_path=tmp_path / "gbif.gpkg",
            roads_path=tmp_path / "roads.gpkg",
            output_path=output_path,
            scientific_name="Hyperolius marmoratus",
        )

    with open(output_path) as f:
        data = json.load(f)

    props = data["features"][0]["properties"]
    assert "road_threat_score" in props
    assert "road_class" in props
    assert "distance_to_road_m" in props
    assert "species" in props
    assert "year" in props


def test_export_road_threat_creates_output_directory(tmp_path, mock_result_gdf):
    from scripts.export_road_threats import export_road_threat

    output_path = tmp_path / "deep" / "nested" / "road_threats.geojson"

    with (
        patch("scripts.export_road_threats.gpd.read_file", return_value=mock_result_gdf),
        patch("scripts.export_road_threats.load_all_threats", return_value=mock_result_gdf),
        patch("scripts.export_road_threats.compute_road_threats", return_value=mock_result_gdf),
    ):
        export_road_threat(
            occurrences_path=tmp_path / "gbif.gpkg",
            roads_path=tmp_path / "roads.gpkg",
            output_path=output_path,
            scientific_name="Hyperolius marmoratus",
        )

    assert output_path.exists()


# ---------------------------------------------------------------------------
# export_all_road_threats
# ---------------------------------------------------------------------------


def test_export_all_road_threats_exports_one_file_per_species(tmp_path):
    from scripts.export_road_threats import export_all_road_threats

    with patch("scripts.export_road_threats.export_road_threat") as mock_export, patch("scripts.export_road_threats.load_all_threats"):
        export_all_road_threats(
            data_dir=tmp_path / "data",
            roads_path=tmp_path / "roads.gpkg",
            output_dir=tmp_path / "output",
        )

    assert mock_export.call_count == len(SPECIES_CONFIG)


def test_export_all_road_threats_passes_correct_output_paths(tmp_path):
    from scripts.export_road_threats import export_all_road_threats

    output_dir = tmp_path / "output"

    with patch("scripts.export_road_threats.export_road_threat") as mock_export, patch("scripts.export_road_threats.load_all_threats"):
        export_all_road_threats(
            data_dir=tmp_path / "data",
            roads_path=tmp_path / "roads.gpkg",
            output_dir=output_dir,
        )

    output_paths = [call.kwargs["output_path"] for call in mock_export.call_args_list]
    output_names = [p.name for p in output_paths]

    for scientific_name in SPECIES_CONFIG:
        slug = scientific_name.lower().replace(" ", "_")
        expected = f"road_threats_gbif_{slug}.geojson"
        assert expected in output_names, f"Missing output file for {scientific_name}"


def test_export_all_road_threats_finishes_the_rest_then_reports_a_failed_species(tmp_path):
    """The others still export, but the run must not look successful: the failed
    species keeps its old file beside the new ones."""
    from scripts.export_road_threats import export_all_road_threats

    call_count = {"n": 0}
    error_species = list(SPECIES_CONFIG.keys())[0]

    def flaky_export(**kwargs):
        call_count["n"] += 1
        if kwargs["scientific_name"] == error_species:
            raise RuntimeError("simulated export failure")

    with patch("scripts.export_road_threats.export_road_threat", side_effect=flaky_export), patch("scripts.export_road_threats.load_all_threats"):
        with pytest.raises(RuntimeError, match=error_species):
            export_all_road_threats(
                data_dir=tmp_path / "data",
                roads_path=tmp_path / "roads.gpkg",
                output_dir=tmp_path / "output",
            )

    assert call_count["n"] == len(SPECIES_CONFIG)


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------


def test_main_calls_export_all_road_threats():
    from scripts.export_road_threats import main

    with (
        patch("scripts.export_road_threats.export_all_road_threats") as mock_export,
        patch("scripts.export_road_threats.export_backbone_roads"),
    ):
        main()
        mock_export.assert_called_once()
        call_kwargs = mock_export.call_args.kwargs
        assert call_kwargs["roads_path"] == Path("data/raw/threats/africa_roads.gpkg")
        assert call_kwargs["output_dir"] == Path("apps/mapbox/data")


def test_main_exports_backbone_roads_for_map_layer():
    from scripts.export_road_threats import main

    with (
        patch("scripts.export_road_threats.export_all_road_threats"),
        patch("scripts.export_road_threats.export_backbone_roads") as mock_backbone,
    ):
        main()
        mock_backbone.assert_called_once()
        assert mock_backbone.call_args.kwargs["output_path"] == Path("apps/mapbox/data/roads_backbone.geojson")
