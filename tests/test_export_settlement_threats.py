"""
test_export_settlement_threats.py

Tests for scripts/export_settlement_threats.py

Mirrors test_export_road_threats.py. compute_settlement_threats() is pure
spatial computation (tested with real small fixtures); the file-I/O functions
mock gpd.read_file and load_all_threats.
"""

import json
from pathlib import Path
from unittest.mock import patch

import geopandas as gpd
import pandas as pd
import pytest
from shapely.geometry import Point

from wildlife_water_stress_atlas.config.species import SPECIES_CONFIG


@pytest.fixture
def mock_occurrences():
    return gpd.GeoDataFrame(
        {"species": ["Hyperolius marmoratus"], "year": [2020]},
        geometry=[Point(1, 0)],
        crs="EPSG:4326",
    )


@pytest.fixture
def mock_settlements():
    """Normalized settlements GDF as OSMSettlements.load() produces.

    The last two villages are EXTENT ANCHORS: far from every test occurrence
    (never the nearest), they widen the layer's bounding box the way a
    continental layer does, so the occurrences near the origin count as covered
    (see within_layer_extent).
    """
    return gpd.GeoDataFrame(
        {
            "settlement_class": ["city", "village", "village", "village"],
            "source_id": ["settlement_0", "settlement_1", "anchor_sw", "anchor_ne"],
            "region": ["africa"] * 4,
        },
        geometry=[Point(0, 0), Point(0.5, 0), Point(-10, -10), Point(10, 10)],
        crs="EPSG:4326",
    )


@pytest.fixture
def mock_result_gdf():
    return gpd.GeoDataFrame(
        {
            "species": ["Hyperolius marmoratus"],
            "year": [2020],
            "distance_to_settlement_m": [500.0],
            "settlement_class": ["city"],
            "settlement_threat_score": [0.4],
        },
        geometry=[Point(1, 0)],
        crs="EPSG:4326",
    )


# ---------------------------------------------------------------------------
# compute_settlement_threats — pure computation
# ---------------------------------------------------------------------------


def test_compute_settlement_threats_adds_score(mock_occurrences, mock_settlements):
    from scripts.export_settlement_threats import compute_settlement_threats

    result = compute_settlement_threats(mock_occurrences, mock_settlements, "Hyperolius marmoratus")
    assert "settlement_threat_score" in result.columns


def test_compute_settlement_threats_score_in_range(mock_occurrences, mock_settlements):
    from scripts.export_settlement_threats import compute_settlement_threats

    result = compute_settlement_threats(mock_occurrences, mock_settlements, "Hyperolius marmoratus")
    assert result["settlement_threat_score"].between(0.0, 1.0).all()


def test_compute_settlement_threats_adds_distance_and_class(mock_occurrences, mock_settlements):
    from scripts.export_settlement_threats import compute_settlement_threats

    result = compute_settlement_threats(mock_occurrences, mock_settlements, "Hyperolius marmoratus")
    assert "distance_to_settlement_m" in result.columns
    assert "settlement_class" in result.columns


def test_compute_settlement_threats_flamingo_score_is_zero(mock_settlements):
    """Flamingos are immune to ground human pressure — settlement_sensitivity=0.0."""
    from scripts.export_settlement_threats import compute_settlement_threats

    occ = gpd.GeoDataFrame(
        {"species": ["Phoenicopterus roseus"], "year": [2020]},
        geometry=[Point(0.001, 0)],
        crs="EPSG:4326",
    )
    result = compute_settlement_threats(occ, mock_settlements, "Phoenicopterus roseus")
    assert (result["settlement_threat_score"] == 0.0).all()


def test_compute_settlement_threats_works_for_all_species(mock_settlements):
    from scripts.export_settlement_threats import compute_settlement_threats

    for scientific_name in SPECIES_CONFIG:
        occ = gpd.GeoDataFrame(
            {"species": [scientific_name], "year": [2020]},
            geometry=[Point(0.001, 0)],
            crs="EPSG:4326",
        )
        result = compute_settlement_threats(occ, mock_settlements, scientific_name)
        assert result["settlement_threat_score"].between(0.0, 1.0).all()


# ---------------------------------------------------------------------------
# Out-of-extent occurrences are UNCOVERED, not scored
#
# WHY: nearest-feature distance always returns a number, so an occurrence the
# settlement layer does not cover is measured to wherever the data stops and gets a
# confident score. export_stress already marks these uncovered (fix #3 of the
# data-honesty pass); this view must agree with it, or the same occurrence reads
# "NO DATA" in STRESS and "NONE" here. Score, distance AND class are all
# meaningless out of extent, so all three are null.
# ---------------------------------------------------------------------------


def _settlement_occ(points):
    return gpd.GeoDataFrame(
        {"species": ["Hyperolius marmoratus"] * len(points), "year": [2020] * len(points)},
        geometry=points,
        crs="EPSG:4326",
    )


def test_compute_settlement_threats_leaves_an_out_of_extent_occurrence_unscored(mock_settlements):
    from scripts.export_settlement_threats import compute_settlement_threats

    result = compute_settlement_threats(_settlement_occ([Point(50, 50)]), mock_settlements, "Hyperolius marmoratus")

    row = result.iloc[0]
    assert pd.isna(row["settlement_threat_score"])
    assert pd.isna(row["distance_to_settlement_m"])
    assert pd.isna(row["settlement_class"])


def test_compute_settlement_threats_scores_only_the_covered_occurrences(mock_settlements):
    from scripts.export_settlement_threats import compute_settlement_threats

    result = compute_settlement_threats(_settlement_occ([Point(1, 0), Point(50, 50)]), mock_settlements, "Hyperolius marmoratus")

    assert 0.0 <= result.iloc[0]["settlement_threat_score"] <= 1.0
    assert result.iloc[0]["settlement_class"] is not None
    assert pd.isna(result.iloc[1]["settlement_threat_score"])


def test_compute_settlement_threats_treats_an_empty_layer_as_covering_nothing(mock_settlements):
    """A layer that failed to load must not certify every occurrence as safe."""
    from scripts.export_settlement_threats import compute_settlement_threats

    result = compute_settlement_threats(_settlement_occ([Point(1, 0)]), mock_settlements.iloc[0:0], "Hyperolius marmoratus")

    assert pd.isna(result.iloc[0]["settlement_threat_score"])


def test_export_settlement_threat_writes_json_null_for_an_uncovered_occurrence(tmp_path, mock_settlements):
    """The frontend contract: an uncovered score reaches the map as JSON null —
    not NaN (invalid JSON), not 0 (an invented "no threat")."""
    from scripts.export_settlement_threats import export_settlement_threat

    occ_path = tmp_path / "occ.gpkg"
    _settlement_occ([Point(1, 0), Point(50, 50)]).to_file(occ_path, driver="GPKG")
    out = tmp_path / "out.geojson"

    export_settlement_threat(occ_path, tmp_path / "unused.gpkg", out, "Hyperolius marmoratus", settlements=mock_settlements)

    props = [f["properties"] for f in json.loads(out.read_text())["features"]]
    assert isinstance(props[0]["settlement_threat_score"], float)
    assert props[1]["settlement_threat_score"] is None
    assert props[1]["distance_to_settlement_m"] is None
    assert props[1]["settlement_class"] is None


# ---------------------------------------------------------------------------
# build_settlement_points — display layer (larger classes only)
# ---------------------------------------------------------------------------


@pytest.fixture
def mixed_class_settlements():
    return gpd.GeoDataFrame(
        {"settlement_class": ["city", "town", "village", "hamlet"]},
        geometry=[Point(i, 0) for i in range(4)],
        crs="EPSG:4326",
    )


@pytest.fixture
def named_settlements():
    """Normalized settlements carrying names, as OSMSettlements.load() produces."""
    return gpd.GeoDataFrame(
        {
            "settlement_class": ["city", "town", "village"],
            "name": ["Nairobi", "Naivasha", "Tiny Village"],
            "source_id": ["settlement_0", "settlement_1", "settlement_2"],
            "region": ["africa"] * 3,
        },
        geometry=[Point(i, 0) for i in range(3)],
        crs="EPSG:4326",
    )


def test_build_settlement_points_keeps_only_display_classes(mixed_class_settlements):
    """Only city/town are shown on the map — village/hamlet would clutter it."""
    from scripts.export_settlement_threats import build_settlement_points

    result = build_settlement_points(mixed_class_settlements)
    assert set(result["settlement_class"]) == {"city", "town"}


def test_build_settlement_points_keeps_class_column(mixed_class_settlements):
    from scripts.export_settlement_threats import build_settlement_points

    assert "settlement_class" in build_settlement_points(mixed_class_settlements).columns


def test_build_settlement_points_keeps_name_column(named_settlements):
    """The SETTLEMENTS view labels its points, so the display layer carries `name`
    with each point's own value — the display subset must not shuffle labels."""
    from scripts.export_settlement_threats import build_settlement_points

    result = build_settlement_points(named_settlements)
    assert "name" in result.columns, f"display layer dropped the name column; got {list(result.columns)}"
    assert dict(zip(result["settlement_class"], result["name"], strict=True)) == {"city": "Nairobi", "town": "Naivasha"}


def test_export_settlement_points_geojson_carries_names(tmp_path, named_settlements):
    """Names reach the on-disk GeoJSON the map actually reads."""
    from scripts.export_settlement_threats import export_settlement_points

    out = tmp_path / "settlements_points.geojson"
    with patch("scripts.export_settlement_threats.load_all_threats", return_value=named_settlements):
        export_settlement_points(settlements_path=tmp_path / "s.gpkg", output_path=out)

    data = json.load(open(out))
    assert {f["properties"]["name"] for f in data["features"]} == {"Nairobi", "Naivasha"}


def test_settlement_names_survive_the_whole_fetch_to_geojson_chain(tmp_path):
    """CONTRACT TEST across every stage that independently prunes columns.

    Names were dropped at three separate points — the fetch filter, the ingest
    normalizer, and the display-layer subset. Each stage's own unit test can pass
    while the pipeline still yields unlabeled dots, because no single test spans
    the seams (TDD_CONTRACT Bug #1: column-name drift between two individually
    green functions). This runs the real chain through a real GeoPackage on disk
    with no mocking, so a name lost at ANY stage — including the gpkg write —
    fails here.
    """
    from scripts.export_settlement_threats import build_settlement_points, export_settlement_points
    from scripts.fetch_road_data import _filter_settlements
    from wildlife_water_stress_atlas.ingest.threats import load_all_threats

    # Stage 1: a Geofabrik-shaped places layer, post-fclass-rename.
    raw_places = gpd.GeoDataFrame(
        {
            "place": ["city", "town", "village", "suburb"],
            "name": ["Nairobi", "Naivasha", "Tiny Village", "Some Suburb"],
            "osm_id": [1, 2, 3, 4],
        },
        geometry=[Point(20 + i, -10) for i in range(4)],
        crs="EPSG:4326",
    )
    filtered = _filter_settlements(raw_places)
    assert "name" in filtered.columns, "stage 1 (fetch filter) dropped the name"

    # Stage 2: persist exactly as the continental fetch does, then re-read it.
    gpkg = tmp_path / "africa_settlements.gpkg"
    filtered.to_file(gpkg, driver="GPKG")
    normalized = load_all_threats(
        {"sources": {"osm_settlements": {"path": str(gpkg)}}},
        bbox=(-20.0, -35.0, 55.0, 38.0),
    )
    assert "name" in normalized.columns, "stage 2 (ingest normalize) dropped the name"

    # Stage 3 + 4: display subset and GeoJSON export.
    out = tmp_path / "settlements_points.geojson"
    export_settlement_points(settlements_path=gpkg, output_path=out, settlements=normalized)

    props = [f["properties"] for f in json.load(open(out))["features"]]
    assert {p["name"] for p in props} == {"Nairobi", "Naivasha"}, f"names lost between normalize and GeoJSON: {props}"
    assert {p["settlement_class"] for p in props} == {"city", "town"}
    assert "Tiny Village" not in {p["name"] for p in props}, "village leaked into the display layer"
    assert build_settlement_points(normalized)["name"].notna().all()


def test_export_settlement_points_writes_geojson(tmp_path, mixed_class_settlements):
    from scripts.export_settlement_threats import export_settlement_points

    out = tmp_path / "settlements_points.geojson"
    with patch("scripts.export_settlement_threats.load_all_threats", return_value=mixed_class_settlements):
        export_settlement_points(settlements_path=tmp_path / "s.gpkg", output_path=out)

    assert out.exists()
    data = json.load(open(out))
    assert data["type"] == "FeatureCollection"
    assert {f["properties"]["settlement_class"] for f in data["features"]} == {"city", "town"}


def test_export_settlement_points_uses_preloaded_settlements(tmp_path, mixed_class_settlements):
    from scripts.export_settlement_threats import export_settlement_points

    out = tmp_path / "sp.geojson"
    with patch("scripts.export_settlement_threats.load_all_threats") as mock_load:
        export_settlement_points(settlements_path=tmp_path / "s.gpkg", output_path=out, settlements=mixed_class_settlements)
        mock_load.assert_not_called()
    assert out.exists()


# ---------------------------------------------------------------------------
# export_settlement_threat — file I/O mocked
# ---------------------------------------------------------------------------


def test_export_settlement_threat_output_has_required_properties(tmp_path, mock_result_gdf):
    from scripts.export_settlement_threats import export_settlement_threat

    output_path = tmp_path / "settlement_threats.geojson"
    with (
        patch("scripts.export_settlement_threats.gpd.read_file", return_value=mock_result_gdf),
        patch("scripts.export_settlement_threats.load_all_threats", return_value=mock_result_gdf),
        patch("scripts.export_settlement_threats.compute_settlement_threats", return_value=mock_result_gdf),
    ):
        export_settlement_threat(
            occurrences_path=tmp_path / "gbif.gpkg",
            settlements_path=tmp_path / "s.gpkg",
            output_path=output_path,
            scientific_name="Hyperolius marmoratus",
        )

    data = json.load(open(output_path))
    assert data["type"] == "FeatureCollection"
    props = data["features"][0]["properties"]
    assert "settlement_threat_score" in props
    assert "settlement_class" in props
    assert "distance_to_settlement_m" in props
    assert "species" in props
    assert "year" in props


def test_export_settlement_threat_creates_output_directory(tmp_path, mock_result_gdf):
    from scripts.export_settlement_threats import export_settlement_threat

    output_path = tmp_path / "deep" / "nested" / "settlement_threats.geojson"
    with (
        patch("scripts.export_settlement_threats.gpd.read_file", return_value=mock_result_gdf),
        patch("scripts.export_settlement_threats.load_all_threats", return_value=mock_result_gdf),
        patch("scripts.export_settlement_threats.compute_settlement_threats", return_value=mock_result_gdf),
    ):
        export_settlement_threat(
            occurrences_path=tmp_path / "gbif.gpkg",
            settlements_path=tmp_path / "s.gpkg",
            output_path=output_path,
            scientific_name="Hyperolius marmoratus",
        )

    assert output_path.exists()


# ---------------------------------------------------------------------------
# export_all_settlement_threats
# ---------------------------------------------------------------------------


def test_export_all_settlement_threats_one_file_per_species(tmp_path):
    from scripts.export_settlement_threats import export_all_settlement_threats

    with patch("scripts.export_settlement_threats.export_settlement_threat") as mock_export, patch("scripts.export_settlement_threats.load_all_threats"):
        export_all_settlement_threats(
            data_dir=tmp_path / "data",
            settlements_path=tmp_path / "s.gpkg",
            output_dir=tmp_path / "output",
        )

    assert mock_export.call_count == len(SPECIES_CONFIG)


def test_export_all_settlement_threats_correct_output_names(tmp_path):
    from scripts.export_settlement_threats import export_all_settlement_threats

    with patch("scripts.export_settlement_threats.export_settlement_threat") as mock_export, patch("scripts.export_settlement_threats.load_all_threats"):
        export_all_settlement_threats(
            data_dir=tmp_path / "data",
            settlements_path=tmp_path / "s.gpkg",
            output_dir=tmp_path / "output",
        )

    names = [call.kwargs["output_path"].name for call in mock_export.call_args_list]
    for scientific_name in SPECIES_CONFIG:
        slug = scientific_name.lower().replace(" ", "_")
        assert f"settlement_threats_gbif_{slug}.geojson" in names


def test_export_all_settlement_threats_finishes_the_rest_then_reports_a_failed_species(tmp_path):
    from scripts.export_settlement_threats import export_all_settlement_threats

    call_count = {"n": 0}
    error_species = list(SPECIES_CONFIG.keys())[0]

    def flaky(**kwargs):
        call_count["n"] += 1
        if kwargs["scientific_name"] == error_species:
            raise RuntimeError("boom")

    with patch("scripts.export_settlement_threats.export_settlement_threat", side_effect=flaky), patch("scripts.export_settlement_threats.load_all_threats"):
        with pytest.raises(RuntimeError, match=error_species):
            export_all_settlement_threats(
                data_dir=tmp_path / "data",
                settlements_path=tmp_path / "s.gpkg",
                output_dir=tmp_path / "output",
            )

    assert call_count["n"] == len(SPECIES_CONFIG)


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------


def test_main_calls_export_all_and_points():
    from scripts.export_settlement_threats import main

    with (
        patch("scripts.export_settlement_threats.export_all_settlement_threats") as mock_all,
        patch("scripts.export_settlement_threats.export_settlement_points") as mock_points,
    ):
        main()
        mock_all.assert_called_once()
        assert mock_all.call_args.kwargs["settlements_path"] == Path("data/raw/threats/africa_settlements.gpkg")
        assert mock_all.call_args.kwargs["output_dir"] == Path("apps/mapbox/data")
        mock_points.assert_called_once()
        assert mock_points.call_args.kwargs["output_path"] == Path("apps/mapbox/data/settlements_points.geojson")
