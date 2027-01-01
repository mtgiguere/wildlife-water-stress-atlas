import geopandas as gpd
import pandas as pd
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from pyproj import Geod
from shapely.geometry import LineString, Point, Polygon, box

from wildlife_water_stress_atlas.analytics.overlap import add_distance_to_road, add_distance_to_settlement, add_distance_to_water


def test_add_distance_to_water_adds_distance_column():
    # Renamed: elephants -> occurrences, rivers -> water
    # The function must work for any species and any water source type
    occurrences = gpd.GeoDataFrame(
        {"species": ["Loxodonta africana"]},
        geometry=[Point(1, 1)],
        crs="EPSG:4326",
    )

    water = gpd.GeoDataFrame(
        {"type": ["river"], "name": ["Test River"]},
        geometry=[LineString([(0, 0), (0, 2)])],
        crs="EPSG:4326",
    )

    result = add_distance_to_water(occurrences, water)

    assert "distance_to_water" in result.columns
    assert len(result) == 1
    assert result.loc[0, "distance_to_water"] >= 0


def test_add_distance_to_water_works_with_lake_geometry():
    # This test exists to prove the function is not river-specific.
    # Previously the parameter was named 'rivers' — this confirms a lake
    # polygon produces a valid distance just as a river linestring does.
    occurrences = gpd.GeoDataFrame(
        {"species": ["Loxodonta africana"]},
        geometry=[Point(5, 5)],
        crs="EPSG:4326",
    )

    water = gpd.GeoDataFrame(
        {"type": ["lake"], "name": ["Test Lake"]},
        geometry=[Polygon([(0, 0), (0, 2), (2, 2), (2, 0)])],
        crs="EPSG:4326",
    )

    result = add_distance_to_water(occurrences, water)

    assert "distance_to_water" in result.columns
    assert result.loc[0, "distance_to_water"] >= 0


def test_add_distance_to_water_works_with_combined_water_sources():
    # The real use case: a combined layer of rivers AND lakes passed together.
    # This is what the pipeline will do once pans and wetlands are added.
    occurrences = gpd.GeoDataFrame(
        {"species": ["Loxodonta africana"]},
        geometry=[Point(1, 1)],
        crs="EPSG:4326",
    )

    water = gpd.GeoDataFrame(
        {"type": ["river", "lake"]},
        geometry=[
            LineString([(0, 0), (0, 2)]),
            Polygon([(3, 3), (3, 4), (4, 4), (4, 3)]),
        ],
        crs="EPSG:4326",
    )

    result = add_distance_to_water(occurrences, water)

    assert "distance_to_water" in result.columns
    assert result.loc[0, "distance_to_water"] >= 0


def test_add_distance_to_water_picks_the_nearest_of_several():
    # With several water features, the distance must be to the NEAREST one — the
    # whole point of the indexed nearest-join (and unchanged from brute-force).
    occurrences = gpd.GeoDataFrame(
        {"species": ["X"]},
        geometry=[Point(0, 0)],
        crs="EPSG:4326",
    )
    water = gpd.GeoDataFrame(
        {"type": ["far_lake", "near_river"]},
        geometry=[
            Polygon([(5, 5), (5, 6), (6, 6), (6, 5)]),  # far (~5 deg away)
            LineString([(0.1, -1), (0.1, 1)]),  # near (~0.1 deg = ~11 km east)
        ],
        crs="EPSG:4326",
    )

    result = add_distance_to_water(occurrences, water)
    d = result.loc[0, "distance_to_water"]
    assert 8_000 < d < 15_000, f"expected the ~11km river, got {d}m (picked the far lake?)"
    assert len(result) == 1  # nearest-join must not duplicate the occurrence


def test_add_distance_to_water_empty_occurrences_returns_empty():
    """Empty occurrences GeoDataFrame produces an empty result — no crash."""
    occurrences = gpd.GeoDataFrame(
        {"species": []},
        geometry=[],
        crs="EPSG:4326",
    )

    water = gpd.GeoDataFrame(
        {"type": ["river"]},
        geometry=[LineString([(0, 0), (0, 2)])],
        crs="EPSG:4326",
    )

    result = add_distance_to_water(occurrences, water)

    assert isinstance(result, gpd.GeoDataFrame)
    assert len(result) == 0
    assert "distance_to_water" in result.columns


def test_add_distance_to_water_distance_is_in_meters():
    """Distances should be metric (meters in EPSG:3857), not degrees.

    One degree of longitude at the equator is ~111km. A point 1 degree
    away from a river should produce a distance in the tens-of-thousands
    range (meters), not a value close to 1.0 (which would indicate
    the computation stayed in degree-based coordinates).
    """
    occurrences = gpd.GeoDataFrame(
        {"species": ["Loxodonta africana"]},
        geometry=[Point(1, 0)],
        crs="EPSG:4326",
    )

    water = gpd.GeoDataFrame(
        {"type": ["river"]},
        geometry=[LineString([(0, -1), (0, 1)])],
        crs="EPSG:4326",
    )

    result = add_distance_to_water(occurrences, water)

    distance = result.loc[0, "distance_to_water"]
    assert distance > 10_000, f"Distance {distance}m looks like degrees, not meters"
    assert distance < 200_000, f"Distance {distance}m is implausibly large for a 1-degree separation"


# ---------------------------------------------------------------------------
# within_layer_extent — is a measurement against this layer meaningful at all?
#
# WHY: distance-to-nearest-feature always returns a number, even when the layer
# does not cover the point. That number is not a measurement, it is an artifact
# of where the data happens to stop. The shipped flamingo layer scored records
# in Spain against Africa-only hydrography: 2,163km to the "nearest" river read
# as near-maximum water stress (mean stress_aggregate 0.660 outside Africa vs
# 0.045 inside). The settlements layer is a regional subset, so the same hole
# exists for West African occurrences of every species.
# ---------------------------------------------------------------------------


def test_point_inside_the_layer_extent_is_covered():
    from wildlife_water_stress_atlas.analytics.overlap import within_layer_extent

    points = gpd.GeoDataFrame(geometry=[Point(0.5, 0.5)], crs="EPSG:4326")
    layer = gpd.GeoDataFrame(geometry=[LineString([(0, 0), (1, 1)])], crs="EPSG:4326")

    assert list(within_layer_extent(points, layer)) == [True]


def test_point_outside_the_layer_extent_is_not_covered():
    from wildlife_water_stress_atlas.analytics.overlap import within_layer_extent

    points = gpd.GeoDataFrame(geometry=[Point(50.0, 40.0)], crs="EPSG:4326")
    layer = gpd.GeoDataFrame(geometry=[LineString([(0, 0), (1, 1)])], crs="EPSG:4326")

    assert list(within_layer_extent(points, layer)) == [False]


def test_point_exactly_on_the_extent_boundary_is_covered():
    """Boundary case stated explicitly: the edge is inside. An off-by-one here
    would strip coverage from occurrences at the very edge of a regional
    subset — precisely the records the caller most needs to reason about."""
    from wildlife_water_stress_atlas.analytics.overlap import within_layer_extent

    points = gpd.GeoDataFrame(geometry=[Point(1.0, 1.0)], crs="EPSG:4326")
    layer = gpd.GeoDataFrame(geometry=[LineString([(0, 0), (1, 1)])], crs="EPSG:4326")

    assert list(within_layer_extent(points, layer)) == [True]


def test_mixed_points_are_classified_independently():
    from wildlife_water_stress_atlas.analytics.overlap import within_layer_extent

    points = gpd.GeoDataFrame(
        geometry=[Point(0.5, 0.5), Point(50.0, 40.0), Point(0.1, 0.9)],
        crs="EPSG:4326",
    )
    layer = gpd.GeoDataFrame(geometry=[LineString([(0, 0), (1, 1)])], crs="EPSG:4326")

    assert list(within_layer_extent(points, layer)) == [True, False, True]


def test_an_empty_layer_covers_nothing():
    """A layer that failed to load must not silently certify every point as
    covered — that would turn a missing file into universal zero stress."""
    from wildlife_water_stress_atlas.analytics.overlap import within_layer_extent

    points = gpd.GeoDataFrame(geometry=[Point(0.5, 0.5), Point(2, 2)], crs="EPSG:4326")
    layer = gpd.GeoDataFrame(geometry=[], crs="EPSG:4326")

    assert list(within_layer_extent(points, layer)) == [False, False]


def test_no_points_yields_no_verdicts():
    from wildlife_water_stress_atlas.analytics.overlap import within_layer_extent

    points = gpd.GeoDataFrame(geometry=[], crs="EPSG:4326")
    layer = gpd.GeoDataFrame(geometry=[LineString([(0, 0), (1, 1)])], crs="EPSG:4326")

    assert len(within_layer_extent(points, layer)) == 0


def test_verdicts_are_aligned_to_the_input_index():
    """The caller uses this to select rows, so a reset index would silently
    misattribute coverage to the wrong occurrences."""
    from wildlife_water_stress_atlas.analytics.overlap import within_layer_extent

    points = gpd.GeoDataFrame(geometry=[Point(0.5, 0.5), Point(50.0, 40.0)], crs="EPSG:4326", index=[7, 9])
    layer = gpd.GeoDataFrame(geometry=[LineString([(0, 0), (1, 1)])], crs="EPSG:4326")

    result = within_layer_extent(points, layer)

    assert list(result.index) == [7, 9]
    assert result.loc[7]
    assert not result.loc[9]


# ---------------------------------------------------------------------------
# The nearest water source's TYPE must survive the join
#
# WHY: every species config carries expert-set `type_weights` for water — an
# elephant's pan is 0.4, its wetland 0.7, its river 1.0 — and species.py
# validates that those keys exactly match accessible_types. Nothing consumed
# them: add_distance_to_water selected [["geometry"]] and threw the type away,
# so a 2-month ephemeral pan scored identically to a permanent lake at the same
# distance. add_distance_to_road already keeps road_class; this is the same.
# ---------------------------------------------------------------------------


def test_add_distance_to_water_reports_the_nearest_source_type():
    from wildlife_water_stress_atlas.analytics.overlap import add_distance_to_water

    occurrences = gpd.GeoDataFrame({"species": ["X"]}, geometry=[Point(0.1, 0)], crs="EPSG:4326")
    water = gpd.GeoDataFrame(
        {"water_type": ["pan", "river"]},
        geometry=[Point(0.0, 0.0), Point(5.0, 0.0)],
        crs="EPSG:4326",
    )

    result = add_distance_to_water(occurrences, water)

    assert result["water_type"].iloc[0] == "pan"


def test_add_distance_to_water_type_tracks_which_source_is_nearest():
    """Not just 'a type column exists' — the RIGHT one. Same fixture, occurrence
    moved so the river is now nearest."""
    from wildlife_water_stress_atlas.analytics.overlap import add_distance_to_water

    occurrences = gpd.GeoDataFrame({"species": ["X"]}, geometry=[Point(4.9, 0)], crs="EPSG:4326")
    water = gpd.GeoDataFrame(
        {"water_type": ["pan", "river"]},
        geometry=[Point(0.0, 0.0), Point(5.0, 0.0)],
        crs="EPSG:4326",
    )

    result = add_distance_to_water(occurrences, water)

    assert result["water_type"].iloc[0] == "river"


def test_add_distance_to_water_tolerates_a_layer_without_types():
    """Older water GeoPackages predate the column; they must still score."""
    from wildlife_water_stress_atlas.analytics.overlap import add_distance_to_water

    occurrences = gpd.GeoDataFrame({"species": ["X"]}, geometry=[Point(0.1, 0)], crs="EPSG:4326")
    water = gpd.GeoDataFrame(geometry=[Point(0.0, 0.0)], crs="EPSG:4326")

    result = add_distance_to_water(occurrences, water)

    assert "distance_to_water" in result.columns
    assert result["water_type"].isna().all()


# ---------------------------------------------------------------------------
# add_distance_to_water(type_weights=...) — best USABLE source, not just nearest
#
# Usable = a type the species can access. Best = smallest distance / weight, the
# effective distance ResourceStressor scores. Picking the raw nearest would let a
# nearby poor source mask a good one, so ADDING water could raise stress.
# ---------------------------------------------------------------------------


def _water_at(**lon_by_type):
    from shapely.geometry import Point

    return gpd.GeoDataFrame({"water_type": list(lon_by_type)}, geometry=[Point(x, 0) for x in lon_by_type.values()], crs="EPSG:4326")


def _animal():
    from shapely.geometry import Point

    return gpd.GeoDataFrame({"species": ["x"]}, geometry=[Point(0, 0)], crs="EPSG:4326")


def test_inaccessible_water_is_never_selected():
    from wildlife_water_stress_atlas.analytics.overlap import add_distance_to_water

    out = add_distance_to_water(_animal(), _water_at(saline_lake=0.01, river=0.5), type_weights={"river": 1.0})
    assert out["water_type"].iloc[0] == "river"


def test_a_slightly_farther_dependable_source_beats_a_nearer_poor_one():
    from wildlife_water_stress_atlas.analytics.overlap import add_distance_to_water

    weights = {"river": 1.0, "pan": 0.4}
    assert add_distance_to_water(_animal(), _water_at(pan=0.10, river=0.11), type_weights=weights)["water_type"].iloc[0] == "river"
    # ...but not one that is farther than the discount is worth
    assert add_distance_to_water(_animal(), _water_at(pan=0.10, river=0.30), type_weights=weights)["water_type"].iloc[0] == "pan"


def test_best_source_distance_is_the_real_distance_not_the_effective_one():
    from wildlife_water_stress_atlas.analytics.overlap import add_distance_to_water

    water = _water_at(pan=0.1)
    plain = add_distance_to_water(_animal(), water)["distance_to_water"].iloc[0]
    assert add_distance_to_water(_animal(), water, type_weights={"pan": 0.4})["distance_to_water"].iloc[0] == pytest.approx(plain)


def test_no_usable_water_in_the_layer_gives_no_distance():
    from wildlife_water_stress_atlas.analytics.overlap import add_distance_to_water

    out = add_distance_to_water(_animal(), _water_at(saline_lake=0.1), type_weights={"river": 1.0})
    assert len(out) == 1
    assert pd.isna(out["distance_to_water"].iloc[0])
    assert pd.isna(out["water_type"].iloc[0])


@given(
    existing=st.dictionaries(st.sampled_from(["river", "pan", "wetland", "saline_lake"]), st.floats(0.01, 3), min_size=1),
    added=st.tuples(st.sampled_from(["river", "pan", "wetland", "saline_lake"]), st.floats(0.01, 3)),
)
@settings(max_examples=40, deadline=None)
def test_adding_water_never_raises_stress(existing, added):
    from wildlife_water_stress_atlas.analytics.overlap import add_distance_to_water
    from wildlife_water_stress_atlas.analytics.stress_engine import score_stressor
    from wildlife_water_stress_atlas.analytics.stressors import FeatureProximity
    from wildlife_water_stress_atlas.config.species import get_stressor_params

    species = "Loxodonta africana"
    weights = get_stressor_params(species, "water")["type_weights"]

    def stress(water):
        row = add_distance_to_water(_animal(), water, type_weights=weights).iloc[0]
        return score_stressor(species, "water", FeatureProximity(row["distance_to_water"], row["water_type"]))

    before = _water_at(**existing)
    after = pd.concat([before, _water_at(**{added[0]: added[1]})], ignore_index=True)
    assert stress(after) <= stress(before) + 1e-9


# ---------------------------------------------------------------------------
# True distances: Web Mercator stretches them by 1 / cos(latitude), 20% at the Cape
# ---------------------------------------------------------------------------

_GEOD = Geod(ellps="WGS84")


def _measure(kind, occurrences, features):
    """Distance from each occurrence to the nearest feature, through each public function."""
    if kind == "water":
        return add_distance_to_water(occurrences, features.assign(water_type="river"))["distance_to_water"]
    if kind == "usable water":
        return add_distance_to_water(occurrences, features.assign(water_type="river"), type_weights={"river": 1.0})["distance_to_water"]
    if kind == "roads":
        return add_distance_to_road(occurrences, features.assign(road_class="primary"))["distance_to_road_m"]
    return add_distance_to_settlement(occurrences, features.assign(settlement_class="town"))["distance_to_settlement_m"]


_KINDS = ["water", "usable water", "roads", "settlements"]


def _points(*coordinates):
    return gpd.GeoDataFrame(geometry=[Point(c) for c in coordinates], crs="EPSG:4326")


@pytest.mark.parametrize("latitude", [0, -19, -34, 36])
@pytest.mark.parametrize("kind", _KINDS)
def test_distance_is_true_metres_at_any_latitude(kind, latitude):
    expected = _GEOD.line_length([20, 20.3], [latitude, latitude + 0.2])
    assert _measure(kind, _points((20, latitude)), _points((20.3, latitude + 0.2))).tolist() == pytest.approx([expected], rel=1e-6)


@pytest.mark.parametrize("kind", _KINDS)
def test_distance_is_to_the_nearest_part_of_a_line_and_zero_inside_an_area(kind):
    features = gpd.GeoDataFrame(geometry=[LineString([(20, -34), (21, -34)]), box(25, -34, 26, -33)], crs="EPSG:4326")
    out = _measure(kind, _points((20.5, -34.1), (25.5, -33.5)), features)
    assert out.tolist() == pytest.approx([_GEOD.line_length([20.5, 20.5], [-34.1, -34]), 0.0], rel=1e-4)


@pytest.mark.parametrize("kind", _KINDS)
@given(features=st.lists(st.tuples(st.floats(18, 22), st.floats(-36, -32)), min_size=1, max_size=8))
@settings(max_examples=40, deadline=None)
def test_the_nearest_feature_is_nearest_in_metres(kind, features):
    """Within 2%: the search is on a flat map, which is very slightly off over hundreds of km."""
    truth = min(_GEOD.inv(20, -34, x, y)[2] for x, y in features)
    assert _measure(kind, _points((20, -34)), _points(*features)).item() == pytest.approx(truth, rel=0.02, abs=1)
