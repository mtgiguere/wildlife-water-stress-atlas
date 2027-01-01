import geopandas as gpd
import pytest
from shapely.geometry import Point


def test_aggregate_stress_to_grid_returns_grid_gdf():
    from wildlife_water_stress_atlas.analytics.spatial import (
        aggregate_stress_to_grid,
    )

    gdf = gpd.GeoDataFrame(
        {
            "water_stress_score": [0.2, 0.8],
            "stress_level": ["low", "high"],
        },
        geometry=[
            Point(30.0, -20.0),
            Point(30.1, -20.1),
        ],
        crs="EPSG:4326",
    )

    result = aggregate_stress_to_grid(gdf, cell_size_meters=50_000)

    assert isinstance(result, gpd.GeoDataFrame)
    assert "water_stress_score" in result.columns
    assert result.crs.to_string() == "EPSG:4326"
    assert not result.empty


def test_aggregate_stress_to_grid_averages_scores_within_same_cell():
    from wildlife_water_stress_atlas.analytics.spatial import (
        aggregate_stress_to_grid,
    )

    gdf = gpd.GeoDataFrame(
        {
            "water_stress_score": [0.2, 0.8],
            "stress_level": ["low", "high"],
        },
        geometry=[
            Point(30.0000, -20.0000),
            Point(30.0001, -20.0001),
        ],
        crs="EPSG:4326",
    )

    result = aggregate_stress_to_grid(gdf, cell_size_meters=50_000)

    assert len(result) == 1
    assert result.iloc[0]["water_stress_score"] == 0.5


def test_aggregate_stress_to_grid_includes_high_stress_percentage():
    from wildlife_water_stress_atlas.analytics.spatial import (
        aggregate_stress_to_grid,
    )

    gdf = gpd.GeoDataFrame(
        {
            "water_stress_score": [0.9, 0.85, 0.2, 0.3],
            "stress_level": ["high", "high", "low", "low"],
        },
        geometry=[
            Point(0, 0),
            Point(0.01, 0.01),
            Point(1, 1),
            Point(1.01, 1.01),
        ],
        crs="EPSG:4326",
    )

    result = aggregate_stress_to_grid(gdf, cell_size_meters=100_000)

    assert "high_stress_pct" in result.columns
    assert result["high_stress_pct"].between(0.0, 1.0).all()
    assert len(result) > 0


def test_aggregate_stress_to_grid_high_stress_pct_value_is_correct():
    """Two high-stress points in the same cell → pct = 1.0; two low-stress → pct = 0.0."""
    from wildlife_water_stress_atlas.analytics.spatial import aggregate_stress_to_grid

    gdf = gpd.GeoDataFrame(
        {
            "water_stress_score": [0.9, 0.85, 0.2, 0.3],
            "stress_level": ["high", "high", "low", "low"],
        },
        geometry=[
            Point(0, 0),
            Point(0.01, 0.01),
            Point(1, 1),
            Point(1.01, 1.01),
        ],
        crs="EPSG:4326",
    )

    result = aggregate_stress_to_grid(gdf, cell_size_meters=100_000)

    pcts = sorted(result["high_stress_pct"].tolist())
    assert pcts[0] == pytest.approx(0.0)
    assert pcts[-1] == pytest.approx(1.0)


def test_aggregate_stress_to_grid_handles_empty_input():
    """Empty GeoDataFrame input produces an empty result, not a crash."""
    from wildlife_water_stress_atlas.analytics.spatial import aggregate_stress_to_grid

    empty = gpd.GeoDataFrame(
        {"water_stress_score": [], "stress_level": []},
        geometry=[],
        crs="EPSG:4326",
    )

    result = aggregate_stress_to_grid(empty, cell_size_meters=50_000)

    assert isinstance(result, gpd.GeoDataFrame)
    assert len(result) == 0


@pytest.mark.parametrize("latitude", [0.1, -19.0, -34.0])
def test_grid_cells_are_the_size_asked_for_at_any_latitude(latitude):
    """In Web Mercator a 50 km cell at the Cape covered only 41 x 41 km."""
    from pyproj import Geod

    from wildlife_water_stress_atlas.analytics.spatial import aggregate_stress_to_grid

    gdf = gpd.GeoDataFrame({"water_stress_score": [0.5], "stress_level": ["low"]}, geometry=[Point(20, latitude)], crs="EPSG:4326")
    cell = aggregate_stress_to_grid(gdf, cell_size_meters=50_000).geometry.item()
    assert abs(Geod(ellps="WGS84").geometry_area_perimeter(cell)[0]) / 1e6 == pytest.approx(2_500, rel=0.01)
