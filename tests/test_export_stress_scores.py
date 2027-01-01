"""
test_export_stress_scores.py

Tests for scripts/export_stress_scores.py

TESTING STRATEGY:
-----------------
Stress score export reads from PostGIS and writes GeoJSON.
Unit tests mock the database engine — no real PostGIS connection needed.
Integration tests (marked) hit real PostGIS.

FUNCTION COVERAGE:
------------------
- compute_stress_scores(engine, scientific_name)   — KNN query → GeoDataFrame with stress cols
- score_water(occurrences, scientific_name)        — pure scoring step (coverage + type weights)
- export_stress_scores(engine, scientific_name, output_path) — writes enriched GeoJSON
- export_all_stress_scores(engine, output_dir)     — orchestrates all species
- main()                                           — entry point
"""

import json
import re
from pathlib import Path
from unittest.mock import MagicMock, patch

import geopandas as gpd
import pandas as pd
import pytest
from shapely.geometry import Point

from wildlife_water_stress_atlas.config.species import SPECIES_CONFIG, get_stressor_params

# ---------------------------------------------------------------------------
# compute_stress_scores()
# ---------------------------------------------------------------------------


def make_mock_stress_gdf(n=3):
    """Helper — returns a minimal GeoDataFrame as PostGIS query would produce."""
    return gpd.GeoDataFrame(
        {
            "species": ["Loxodonta africana"] * n,
            "year": [2020] * n,
            "distance_m": [5000.0, 150000.0, 300000.0],
            "water_type": ["river"] * n,
            "covered": [True] * n,
        },
        geometry=[Point(20 + i, -10) for i in range(n)],
        crs="EPSG:4326",
    )


def test_compute_stress_scores_returns_geodataframe():
    """compute_stress_scores() returns a GeoDataFrame."""
    from scripts.export_stress_scores import compute_stress_scores

    mock_engine = MagicMock()
    mock_gdf = make_mock_stress_gdf()

    with patch("scripts.export_stress_scores.gpd.read_postgis", return_value=mock_gdf):
        result = compute_stress_scores(mock_engine, "Loxodonta africana")

    assert isinstance(result, gpd.GeoDataFrame)


def test_compute_stress_scores_adds_distance_column():
    """compute_stress_scores() result contains distance_m column."""
    from scripts.export_stress_scores import compute_stress_scores

    mock_engine = MagicMock()
    mock_gdf = make_mock_stress_gdf()

    with patch("scripts.export_stress_scores.gpd.read_postgis", return_value=mock_gdf):
        result = compute_stress_scores(mock_engine, "Loxodonta africana")

    assert "distance_m" in result.columns


def test_compute_stress_scores_adds_stress_score_column():
    """compute_stress_scores() result contains stress_score column (0-1 float)."""
    from scripts.export_stress_scores import compute_stress_scores

    mock_engine = MagicMock()
    mock_gdf = make_mock_stress_gdf()

    with patch("scripts.export_stress_scores.gpd.read_postgis", return_value=mock_gdf):
        result = compute_stress_scores(mock_engine, "Loxodonta africana")

    assert "stress_score" in result.columns
    assert result["stress_score"].between(0.0, 1.0).all()


def test_compute_stress_scores_adds_stress_level_column():
    """compute_stress_scores() result contains stress_level column (low/moderate/high)."""
    from scripts.export_stress_scores import compute_stress_scores

    mock_engine = MagicMock()
    mock_gdf = make_mock_stress_gdf()

    with patch("scripts.export_stress_scores.gpd.read_postgis", return_value=mock_gdf):
        result = compute_stress_scores(mock_engine, "Loxodonta africana")

    assert "stress_level" in result.columns
    assert set(result["stress_level"].unique()).issubset({"low", "moderate", "high"})


def test_compute_stress_scores_low_distance_gives_low_stress():
    """Occurrence close to water gets low stress score."""
    from scripts.export_stress_scores import compute_stress_scores

    mock_engine = MagicMock()
    mock_gdf = gpd.GeoDataFrame(
        {"species": ["Loxodonta africana"], "year": [2020], "distance_m": [1000.0], "water_type": ["river"], "covered": [True]},
        geometry=[Point(20, -10)],
        crs="EPSG:4326",
    )

    with patch("scripts.export_stress_scores.gpd.read_postgis", return_value=mock_gdf):
        result = compute_stress_scores(mock_engine, "Loxodonta africana")

    assert result["stress_level"].iloc[0] == "low"


def test_compute_stress_scores_high_distance_gives_high_stress():
    """Occurrence far from water (at threshold) gets high stress score."""
    from scripts.export_stress_scores import compute_stress_scores

    mock_engine = MagicMock()
    threshold = get_stressor_params("Loxodonta africana", "water")["threshold_m"]
    mock_gdf = gpd.GeoDataFrame(
        {"species": ["Loxodonta africana"], "year": [2020], "distance_m": [float(threshold)], "water_type": ["river"], "covered": [True]},
        geometry=[Point(20, -10)],
        crs="EPSG:4326",
    )

    with patch("scripts.export_stress_scores.gpd.read_postgis", return_value=mock_gdf):
        result = compute_stress_scores(mock_engine, "Loxodonta africana")

    assert result["stress_level"].iloc[0] == "high"


def test_compute_stress_scores_works_for_all_species():
    """compute_stress_scores() works for every species in SPECIES_CONFIG."""
    from scripts.export_stress_scores import compute_stress_scores

    mock_engine = MagicMock()

    for scientific_name in SPECIES_CONFIG:
        mock_gdf = gpd.GeoDataFrame(
            {"species": [scientific_name], "year": [2020], "distance_m": [1000.0], "water_type": ["river"], "covered": [True]},
            geometry=[Point(20, -10)],
            crs="EPSG:4326",
        )
        with patch("scripts.export_stress_scores.gpd.read_postgis", return_value=mock_gdf):
            result = compute_stress_scores(mock_engine, scientific_name)
        assert "stress_score" in result.columns


# ---------------------------------------------------------------------------
# score_water() — coverage + source dependability
#
# Water is a RESOURCE, so scoring an occurrence the layer does not cover is worse
# than an invented zero: the huge distance inverts into MAXIMUM scarcity.
# ---------------------------------------------------------------------------


def knn_rows(distance_m, water_type, covered, species="Loxodonta africana"):
    """Rows as knn_query returns them."""
    n = len(distance_m)
    return gpd.GeoDataFrame(
        {"species": [species] * n, "year": [2020] * n, "month": [7] * n, "distance_m": distance_m, "water_type": water_type, "covered": covered},
        geometry=[Point(20 + i, -10) for i in range(n)],
        crs="EPSG:4326",
    )


def test_uncovered_occurrence_is_unscored_not_maximum_scarcity():
    from scripts.export_stress_scores import score_water

    out = score_water(knn_rows([5_000.0, 4_000_000.0], ["river", "river"], [True, False]), "Loxodonta africana")

    assert out["stress_level"].iloc[0] == "low"
    for col in ("distance_m", "water_type", "stress_score", "stress_level"):
        assert pd.isna(out[col].iloc[1]), f"{col} must be null out of extent"
        assert pd.notna(out[col].iloc[0]), f"{col} must survive in extent"


def test_all_uncovered_species_is_entirely_unscored():
    from scripts.export_stress_scores import score_water

    out = score_water(knn_rows([4e6, 5e6], ["river", "river"], [False, False]), "Xenopus laevis")

    assert out["stress_score"].isna().all()
    assert out["stress_level"].isna().all()


def test_empty_water_table_leaves_everything_unscored():
    """LEFT JOIN LATERAL yields null distance/type when water_sources is empty."""
    from scripts.export_stress_scores import score_water

    out = score_water(knn_rows([None, None], [None, None], [False, False]), "Loxodonta africana")

    assert len(out) == 2
    assert out["stress_score"].isna().all()


def test_score_water_accepts_no_occurrences():
    from scripts.export_stress_scores import score_water

    assert len(score_water(knn_rows([], [], []), "Loxodonta africana")) == 0


def test_water_type_weight_reaches_the_score():
    """An elephant's pan (0.4) is a less dependable source than a river (1.0)."""
    from scripts.export_stress_scores import score_water

    out = score_water(knn_rows([60_000.0, 60_000.0], ["river", "pan"], [True, True]), "Loxodonta africana")

    params = get_stressor_params("Loxodonta africana", "water")
    river, pan = out["stress_score"]
    assert pan == pytest.approx(river * params["type_weights"]["river"] / params["type_weights"]["pan"])


def test_score_water_matches_compute_species_stress():
    """Cross-seam: the POINTS and STRESS views must agree on the same measurement."""
    from scripts.export_stress_scores import score_water
    from wildlife_water_stress_atlas.analytics.stress_engine import score_species_stress
    from wildlife_water_stress_atlas.analytics.stressors import FeatureProximity

    for species in SPECIES_CONFIG:
        out = score_water(knn_rows([1_500.0], ["permanent_water"], [True], species), species)
        engine = score_species_stress(species, {"water": FeatureProximity(1_500.0, "permanent_water")})
        assert out["stress_score"].iloc[0] == pytest.approx(engine.breakdown["water"].value)


def test_export_writes_json_null_and_all_columns(tmp_path):
    """The frontend gates on null, so uncovered must reach disk as null (not NaN or missing)."""
    from scripts.export_stress_scores import export_stress_scores

    rows = knn_rows([5_000.0, 4e6], ["river", "river"], [True, False])
    path = tmp_path / "out.geojson"
    with patch("scripts.export_stress_scores.gpd.read_postgis", return_value=rows):
        export_stress_scores(MagicMock(), "Loxodonta africana", path)

    covered, uncovered = (f["properties"] for f in json.loads(path.read_text())["features"])
    assert set(covered) == {"species", "year", "month", "distance_m", "water_type", "stress_score", "stress_level"}
    assert covered["month"] == 7
    for key in ("distance_m", "water_type", "stress_score", "stress_level"):
        assert uncovered[key] is None


def test_knn_query_selects_every_occurrence_column():
    """The export keeps whichever OCCURRENCE_COLS exist, so one missing here vanishes silently."""
    from scripts.export_stress_scores import knn_query
    from wildlife_water_stress_atlas.ingest.gbif import OCCURRENCE_COLS

    for col in OCCURRENCE_COLS:
        assert f"o.{col}" in knn_query("Loxodonta africana")


@pytest.mark.parametrize("species", SPECIES_CONFIG)
def test_knn_query_searches_exactly_the_accessible_types(species):
    from scripts.export_stress_scores import knn_query

    searched = re.findall(r"WHERE water_type = '(\w+)'", knn_query(species))
    assert sorted(searched) == sorted(get_stressor_params(species, "water")["accessible_types"])


def test_covered_occurrence_with_no_usable_water_is_unscored():
    from scripts.export_stress_scores import score_water

    out = score_water(knn_rows([None], [None], [True]), "Hippopotamus amphibius")
    assert out["stress_score"].isna().all()


@pytest.mark.integration
@pytest.mark.parametrize("species", ["Hippopotamus amphibius", "Loxodonta africana"])
def test_real_postgis_picks_the_same_source_as_the_stress_view(species):
    """POINTS (SQL) and STRESS (GeoPandas) pick a source independently: hold them together."""
    from sqlalchemy import create_engine

    from scripts.export_stress_scores import knn_query
    from wildlife_water_stress_atlas.analytics.overlap import add_distance_to_water
    from wildlife_water_stress_atlas.analytics.water_access import filter_accessible_water
    from wildlife_water_stress_atlas.utils.database import database_url

    engine = create_engine(database_url())
    rows = gpd.read_postgis(knn_query(species) + " LIMIT 200", engine, geom_col="geometry")
    weights = get_stressor_params(species, "water")["type_weights"]
    rows = rows[rows["covered"] & rows.geometry.x.between(25, 40) & rows.geometry.y.between(-10, 5)].reset_index(drop=True)
    assert len(rows) > 10
    water = gpd.read_postgis("SELECT water_type, flow_m3s, area_km2, months_water, geometry FROM water_sources WHERE geometry && ST_MakeEnvelope(23, -12, 42, 7, 4326)", engine, geom_col="geometry")
    python = add_distance_to_water(rows[["geometry"]], filter_accessible_water(water, species), type_weights=weights)
    assert (python["water_type"].to_numpy() == rows["water_type"].to_numpy()).mean() > 0.95


@pytest.mark.integration
def test_real_postgis_coverage_matches_within_layer_extent():
    """The SQL extent test must agree with the Python one the other exports use."""
    from sqlalchemy import create_engine

    from scripts.export_stress_scores import knn_query
    from wildlife_water_stress_atlas.analytics.overlap import within_layer_extent
    from wildlife_water_stress_atlas.utils.database import database_url

    engine = create_engine(database_url())
    rows = gpd.read_postgis(knn_query("Xenopus laevis"), engine, geom_col="geometry")
    # Only the layer's bounds matter here, so don't download 2.4M geometries.
    water = gpd.read_postgis("SELECT ST_SetSRID(ST_Extent(geometry)::geometry, 4326) AS geometry FROM water_sources", engine, geom_col="geometry")

    assert rows["covered"].any() and not rows["covered"].all()
    assert rows["covered"].tolist() == within_layer_extent(rows, water).tolist()
    assert rows["water_type"].notna().all()


# ---------------------------------------------------------------------------
# export_stress_scores()
# ---------------------------------------------------------------------------


def test_export_stress_scores_writes_geojson(tmp_path):
    """export_stress_scores() writes a GeoJSON file to the output path."""
    from scripts.export_stress_scores import export_stress_scores

    mock_engine = MagicMock()
    output_path = tmp_path / "stress_loxodonta_africana.geojson"

    mock_gdf = gpd.GeoDataFrame(
        {
            "species": ["Loxodonta africana"],
            "year": [2020],
            "distance_m": [5000.0],
            "stress_score": [0.016],
            "stress_level": ["low"],
        },
        geometry=[Point(20, -10)],
        crs="EPSG:4326",
    )

    with patch("scripts.export_stress_scores.compute_stress_scores", return_value=mock_gdf):
        export_stress_scores(mock_engine, "Loxodonta africana", output_path)

    assert output_path.exists()


def test_export_stress_scores_output_is_valid_geojson(tmp_path):
    """export_stress_scores() output is valid GeoJSON FeatureCollection."""
    from scripts.export_stress_scores import export_stress_scores

    mock_engine = MagicMock()
    output_path = tmp_path / "stress_loxodonta_africana.geojson"

    mock_gdf = gpd.GeoDataFrame(
        {
            "species": ["Loxodonta africana"],
            "year": [2020],
            "distance_m": [5000.0],
            "stress_score": [0.016],
            "stress_level": ["low"],
        },
        geometry=[Point(20, -10)],
        crs="EPSG:4326",
    )

    with patch("scripts.export_stress_scores.compute_stress_scores", return_value=mock_gdf):
        export_stress_scores(mock_engine, "Loxodonta africana", output_path)

    with open(output_path) as f:
        data = json.load(f)

    assert data["type"] == "FeatureCollection"
    assert len(data["features"]) == 1


def test_export_stress_scores_output_contains_stress_fields(tmp_path):
    """Exported GeoJSON features contain stress_score and stress_level properties."""
    from scripts.export_stress_scores import export_stress_scores

    mock_engine = MagicMock()
    output_path = tmp_path / "stress_loxodonta_africana.geojson"

    mock_gdf = gpd.GeoDataFrame(
        {
            "species": ["Loxodonta africana"],
            "year": [2020],
            "distance_m": [5000.0],
            "stress_score": [0.016],
            "stress_level": ["low"],
        },
        geometry=[Point(20, -10)],
        crs="EPSG:4326",
    )

    with patch("scripts.export_stress_scores.compute_stress_scores", return_value=mock_gdf):
        export_stress_scores(mock_engine, "Loxodonta africana", output_path)

    with open(output_path) as f:
        data = json.load(f)

    props = data["features"][0]["properties"]
    assert "stress_score" in props
    assert "stress_level" in props
    assert "year" in props
    assert "species" in props


def test_export_stress_scores_creates_output_directory(tmp_path):
    """export_stress_scores() creates the output directory if it doesn't exist."""
    from scripts.export_stress_scores import export_stress_scores

    mock_engine = MagicMock()
    output_path = tmp_path / "deep" / "nested" / "dir" / "stress.geojson"

    mock_gdf = gpd.GeoDataFrame(
        {
            "species": ["Loxodonta africana"],
            "year": [2020],
            "distance_m": [5000.0],
            "stress_score": [0.016],
            "stress_level": ["low"],
        },
        geometry=[Point(20, -10)],
        crs="EPSG:4326",
    )

    with patch("scripts.export_stress_scores.compute_stress_scores", return_value=mock_gdf):
        export_stress_scores(mock_engine, "Loxodonta africana", output_path)

    assert output_path.exists()


# ---------------------------------------------------------------------------
# export_all_stress_scores()
# ---------------------------------------------------------------------------


def test_export_all_stress_scores_calls_export_for_each_species(tmp_path):
    """export_all_stress_scores() calls export_stress_scores for every species."""
    from scripts.export_stress_scores import export_all_stress_scores

    mock_engine = MagicMock()

    with patch("scripts.export_stress_scores.export_stress_scores") as mock_export:
        export_all_stress_scores(mock_engine, tmp_path)

    assert mock_export.call_count == len(SPECIES_CONFIG)


def test_export_all_stress_scores_passes_correct_output_paths(tmp_path):
    """export_all_stress_scores() passes correctly named output paths."""
    from scripts.export_stress_scores import export_all_stress_scores

    mock_engine = MagicMock()

    with patch("scripts.export_stress_scores.export_stress_scores") as mock_export:
        export_all_stress_scores(mock_engine, tmp_path)

    output_paths = [call.args[2] for call in mock_export.call_args_list]
    output_names = [p.name for p in output_paths]

    for scientific_name in SPECIES_CONFIG:
        slug = scientific_name.lower().replace(" ", "_")
        expected = f"stress_scores_gbif_{slug}.geojson"
        assert expected in output_names, f"Missing output file for {scientific_name}"


def test_export_all_stress_scores_reports_failed_species(tmp_path):
    """A failed species keeps its old file beside the new ones, so the run must not look successful."""
    from scripts.export_stress_scores import export_all_stress_scores

    mock_engine = MagicMock()
    error = ValueError("PostGIS connection failed")

    with patch("scripts.export_stress_scores.export_stress_scores", side_effect=error), pytest.raises(RuntimeError, match="Loxodonta africana"):
        export_all_stress_scores(mock_engine, tmp_path)


# ---------------------------------------------------------------------------
# main()
# ---------------------------------------------------------------------------


def test_main_calls_export_all_stress_scores(monkeypatch):
    """main() calls export_all_stress_scores with the correct default output path."""
    monkeypatch.setenv("WILDLIFE_ATLAS_DB_URL", "postgresql+psycopg2://unused")
    with patch("scripts.export_stress_scores.export_all_stress_scores") as mock_export, patch("scripts.export_stress_scores.create_engine"):
        from scripts.export_stress_scores import main

        main()
        mock_export.assert_called_once()
        call_kwargs = mock_export.call_args
        assert call_kwargs.kwargs.get("output_dir") == Path("apps/mapbox/data") or call_kwargs.args[1] == Path("apps/mapbox/data")


@pytest.mark.parametrize("species", SPECIES_CONFIG)
def test_knn_query_applies_the_same_limits_as_the_stress_view(species):
    from scripts.export_stress_scores import knn_query
    from wildlife_water_stress_atlas.analytics.water_access import usable_water_sql

    sql = knn_query(species)
    for predicate in usable_water_sql(species).values():
        assert f"WHERE {predicate} ORDER BY" in sql
