"""
test_export_stress.py

Phase C2: compute_species_stress composes the overlap layer (distance from each
occurrence to each stressor's features) + the generic engine to produce, per
occurrence, a per-stressor score breakdown AND the cumulative aggregate.

This is the engine's first real consumer over geospatial data. The golden guard
cross-checks it against the LEGACY per-stressor pipelines over the same fixtures:
the generic road/settlement/water columns must match road_threat_score /
settlement_threat_score / water_stress_score exactly.
"""

import json
from pathlib import Path
from unittest.mock import patch

import geopandas as gpd
import pandas as pd
import pytest
from shapely.geometry import LineString, Point

from scripts.export_road_threats import compute_road_threats
from scripts.export_settlement_threats import compute_settlement_threats
from scripts.export_stress import compute_species_stress, export_species_stress
from tests._scoring_oracle import water_stress_score
from wildlife_water_stress_atlas.analytics.overlap import add_distance_to_water
from wildlife_water_stress_atlas.config.species import SPECIES_CONFIG, get_stressor_params

_FROG = "Hyperolius marmoratus"


@pytest.fixture
def occurrences():
    return gpd.GeoDataFrame(
        {"species": [_FROG, _FROG, _FROG], "year": [2019, 2020, 2021]},
        geometry=[Point(0.05, 0), Point(0.5, 0.2), Point(1.0, 1.0)],
        crs="EPSG:4326",
    )


# Each layer below carries a deliberately DISTANT extra feature (suffix "_far").
#
# Do not delete these as dead weight. Scoring now asks whether an occurrence
# falls inside the layer's extent, and a layer built from one line has a
# degenerate bounding box — a single north-south river spans zero width in x,
# so every occurrence beside it would read as "no water data here". Real
# continental layers span the occurrences they are scored against; these
# anchors give the fixtures that same property.
#
# Every anchor is placed far enough away that it is never the nearest feature
# to any occurrence, so all measured distances — and therefore every golden
# comparison against the legacy pipeline — are exactly what they were.


@pytest.fixture
def water():
    return gpd.GeoDataFrame(
        {"type": ["river", "river_far"]},
        geometry=[LineString([(0, -1), (0, 1)]), LineString([(0, -2), (2, -2)])],
        crs="EPSG:4326",
    )


@pytest.fixture
def roads():
    return gpd.GeoDataFrame(
        {
            "road_class": ["motorway", "primary", "primary"],
            "source_id": ["r0", "r1", "r_far"],
            "region": ["africa", "africa", "africa"],
        },
        geometry=[
            LineString([(0.1, -1), (0.1, 1)]),
            LineString([(0.6, -1), (0.6, 1)]),
            LineString([(0, -3), (2, -3)]),
        ],
        crs="EPSG:4326",
    )


@pytest.fixture
def settlements():
    return gpd.GeoDataFrame(
        {
            "settlement_class": ["city", "town", "town", "town"],
            "source_id": ["s0", "s1", "s_far_a", "s_far_b"],
            "region": ["africa", "africa", "africa", "africa"],
        },
        geometry=[Point(0.2, 0), Point(0.8, 0.5), Point(0.0, 2.0), Point(2.0, 2.0)],
        crs="EPSG:4326",
    )


def _stress(occ, water, roads, settlements):
    return compute_species_stress(occ, water=water, roads=roads, settlements=settlements, species=_FROG)


# ---------------------------------------------------------------------------
# Output shape
# ---------------------------------------------------------------------------


def test_produces_per_stressor_and_aggregate_columns(occurrences, water, roads, settlements):
    result = _stress(occurrences, water, roads, settlements)
    for col in ("stress_water", "stress_roads", "stress_settlements", "stress_aggregate"):
        assert col in result.columns
    assert len(result) == len(occurrences)


def test_aggregate_in_unit_interval(occurrences, water, roads, settlements):
    result = _stress(occurrences, water, roads, settlements)
    assert result["stress_aggregate"].between(0.0, 1.0).all()


# ---------------------------------------------------------------------------
# GOLDEN — generic columns reproduce the legacy per-stressor pipelines
# ---------------------------------------------------------------------------


def test_roads_column_matches_legacy_road_threats(occurrences, water, roads, settlements):
    generic = _stress(occurrences, water, roads, settlements)
    legacy = compute_road_threats(occurrences, roads, _FROG)
    assert list(generic["stress_roads"].round(9)) == list(legacy["road_threat_score"].round(9))


def test_settlements_column_matches_legacy_settlement_threats(occurrences, water, roads, settlements):
    generic = _stress(occurrences, water, roads, settlements)
    legacy = compute_settlement_threats(occurrences, settlements, _FROG)
    assert list(generic["stress_settlements"].round(9)) == list(legacy["settlement_threat_score"].round(9))


def test_water_column_matches_legacy_water_stress(occurrences, water, roads, settlements):
    generic = _stress(occurrences, water, roads, settlements)
    legacy = add_distance_to_water(occurrences, water)
    expected = [water_stress_score(d, _FROG) for d in legacy["distance_to_water"]]
    assert list(generic["stress_water"].round(9)) == [round(e, 9) for e in expected]


def test_aggregate_is_noisy_or_of_the_three(occurrences, water, roads, settlements):
    result = _stress(occurrences, water, roads, settlements)
    for _, row in result.iterrows():
        expected = 1 - (1 - row["stress_water"]) * (1 - row["stress_roads"]) * (1 - row["stress_settlements"])
        assert row["stress_aggregate"] == pytest.approx(expected)


# ---------------------------------------------------------------------------
# export_species_stress — file writing
# ---------------------------------------------------------------------------


def test_export_species_stress_writes_geojson_with_aggregate(tmp_path, occurrences, water, roads, settlements):
    from scripts.export_stress import export_species_stress

    out = tmp_path / "stress.geojson"
    with patch("scripts.export_stress.gpd.read_file", return_value=occurrences):
        export_species_stress(tmp_path / "occ.gpkg", out, _FROG, water=water, roads=roads, settlements=settlements)

    assert out.exists()
    data = json.load(open(out))
    assert data["type"] == "FeatureCollection"
    props = data["features"][0]["properties"]
    for key in ("species", "stress_water", "stress_roads", "stress_settlements", "stress_aggregate"):
        assert key in props


def test_export_species_stress_creates_output_directory(tmp_path, occurrences, water, roads, settlements):
    from scripts.export_stress import export_species_stress

    out = tmp_path / "deep" / "nested" / "stress.geojson"
    with patch("scripts.export_stress.gpd.read_file", return_value=occurrences):
        export_species_stress(tmp_path / "occ.gpkg", out, _FROG, water=water, roads=roads, settlements=settlements)

    assert out.exists()


# ---------------------------------------------------------------------------
# export_all_stress — one file per species, loaders reused
# ---------------------------------------------------------------------------


def test_export_all_stress_one_file_per_species(tmp_path):
    from scripts.export_stress import export_all_stress

    with (
        patch("scripts.export_stress.export_species_stress") as mock_export,
        patch("scripts.export_stress.gpd.read_file"),
        patch("scripts.export_stress.load_all_threats"),
    ):
        export_all_stress(
            data_dir=tmp_path / "data",
            water_path=tmp_path / "w.gpkg",
            roads_path=tmp_path / "r.gpkg",
            settlements_path=tmp_path / "s.gpkg",
            output_dir=tmp_path / "out",
        )

    assert mock_export.call_count == len(SPECIES_CONFIG)


def test_export_all_stress_correct_output_names(tmp_path):
    from scripts.export_stress import export_all_stress

    with (
        patch("scripts.export_stress.export_species_stress") as mock_export,
        patch("scripts.export_stress.gpd.read_file"),
        patch("scripts.export_stress.load_all_threats"),
    ):
        export_all_stress(
            data_dir=tmp_path / "data",
            water_path=tmp_path / "w.gpkg",
            roads_path=tmp_path / "r.gpkg",
            settlements_path=tmp_path / "s.gpkg",
            output_dir=tmp_path / "out",
        )

    names = [call.args[1].name for call in mock_export.call_args_list]
    for scientific_name in SPECIES_CONFIG:
        slug = scientific_name.lower().replace(" ", "_")
        assert f"stress_gbif_{slug}.geojson" in names


def test_export_all_stress_finishes_the_rest_then_reports_a_failed_species(tmp_path):
    from scripts.export_stress import export_all_stress

    calls = {"n": 0}
    error_species = next(iter(SPECIES_CONFIG))

    def flaky(occ_path, out_path, species, **kw):
        calls["n"] += 1
        if species == error_species:
            raise RuntimeError("boom")

    with (
        patch("scripts.export_stress.export_species_stress", side_effect=flaky),
        patch("scripts.export_stress.gpd.read_file"),
        patch("scripts.export_stress.load_all_threats"),
    ):
        with pytest.raises(RuntimeError, match=error_species):
            export_all_stress(
                data_dir=tmp_path / "data",
                water_path=tmp_path / "w.gpkg",
                roads_path=tmp_path / "r.gpkg",
                settlements_path=tmp_path / "s.gpkg",
                output_dir=tmp_path / "out",
            )

    assert calls["n"] == len(SPECIES_CONFIG)


def test_main_calls_export_all_stress():
    from scripts.export_stress import main

    with patch("scripts.export_stress.export_all_stress") as mock_all:
        main()
        mock_all.assert_called_once()
        assert mock_all.call_args.kwargs["output_dir"] == Path("apps/mapbox/data")


# ---------------------------------------------------------------------------
# Fast aggregate builder — combine the already-computed per-stressor exports
# into the cumulative stress layer (noisy-OR), without recomputing distances.
# ---------------------------------------------------------------------------


def test_build_stress_from_scores_matches_engine_noisy_or():
    from scripts.export_stress import build_stress_from_scores
    from wildlife_water_stress_atlas.analytics.stressors import Score, aggregate_stress

    pts = [Point(0, 0), Point(1, 1), Point(2, 2)]
    triples = [(0.0, 0.2, 0.1), (0.5, 0.0, 0.4), (1.0, 0.3, 0.0)]
    water = gpd.GeoDataFrame({"species": ["X"] * 3, "year": [2019, 2020, 2021], "stress_score": [t[0] for t in triples]}, geometry=pts, crs="EPSG:4326")
    roads = gpd.GeoDataFrame({"species": ["X"] * 3, "year": [2019, 2020, 2021], "road_threat_score": [t[1] for t in triples]}, geometry=pts, crs="EPSG:4326")
    setts = gpd.GeoDataFrame({"species": ["X"] * 3, "year": [2019, 2020, 2021], "settlement_threat_score": [t[2] for t in triples]}, geometry=pts, crs="EPSG:4326")

    out = build_stress_from_scores(water, roads, setts)

    assert list(out.columns) == ["species", "year", "stress_water", "stress_roads", "stress_settlements", "stress_aggregate", "geometry"]
    for i, (w, r, s) in enumerate(triples):
        expected = aggregate_stress([Score(w, True), Score(r, True), Score(s, True)]).value
        assert out["stress_aggregate"].iloc[i] == pytest.approx(expected)
        assert out["stress_water"].iloc[i] == pytest.approx(w)
        assert out["stress_roads"].iloc[i] == pytest.approx(r)
        assert out["stress_settlements"].iloc[i] == pytest.approx(s)


def test_build_stress_from_scores_rejects_misaligned_inputs():
    from scripts.export_stress import build_stress_from_scores

    one = gpd.GeoDataFrame({"species": ["X"], "year": [2020], "stress_score": [0.1]}, geometry=[Point(0, 0)], crs="EPSG:4326")
    two = gpd.GeoDataFrame(
        {"species": ["X", "X"], "year": [2020, 2021], "road_threat_score": [0.1, 0.2], "settlement_threat_score": [0.1, 0.2]},
        geometry=[Point(0, 0), Point(1, 1)],
        crs="EPSG:4326",
    )
    with pytest.raises(ValueError):
        build_stress_from_scores(one, two, two)


# ---------------------------------------------------------------------------
# rescore_water_with_added_source — fold an ADDITIONAL accessible water source
# (e.g. HydroRIVERS) into an existing per-occurrence water-stress table.
# ---------------------------------------------------------------------------


def test_rescore_water_with_added_source_takes_nearer_distance_and_rescores():
    from scripts.export_stress import rescore_water_with_added_source
    from tests._scoring_oracle import water_stress_score
    from wildlife_water_stress_atlas.analytics.scoring import classify_stress_level

    sci = "Hippopotamus amphibius"
    pts = [Point(0, 0), Point(1, 1), Point(2, 2)]
    stress = gpd.GeoDataFrame(
        {"species": [sci] * 3, "year": [2019, 2020, 2021], "distance_m": [500.0, 20_000.0, 8_000.0], "stress_score": [0.0, 0.0, 0.0], "stress_level": ["x"] * 3},
        geometry=pts,
        crs="EPSG:4326",
    )
    added = [100_000.0, 3_000.0, 50_000.0]  # a nearer river only at index 1

    out = rescore_water_with_added_source(stress, added, sci)

    # nearer of the two distances, elementwise
    assert list(out["distance_m"]) == [500.0, 3_000.0, 8_000.0]
    # stress + level recomputed from the new distance, matching the engine/oracle
    for i, d in enumerate([500.0, 3_000.0, 8_000.0]):
        assert out["stress_score"].iloc[i] == pytest.approx(water_stress_score(d, sci))
        assert out["stress_level"].iloc[i] == classify_stress_level(water_stress_score(d, sci))
    # row-aligned + schema preserved
    assert len(out) == 3
    assert list(out.columns) == ["species", "year", "distance_m", "stress_score", "stress_level", "geometry"]


def test_rescore_keeps_uncovered_occurrences_unscored():
    """Null distance = outside the water layer's extent. Neither NaN stress nor a
    distance to an added Africa-only source may stand in for a measurement."""
    from scripts.export_stress import rescore_water_with_added_source

    stress = gpd.GeoDataFrame(
        {"species": ["X"] * 2, "year": [2020] * 2, "distance_m": [500.0, None], "stress_score": [0.0, None], "stress_level": ["low", None]},
        geometry=[Point(0, 0), Point(100, 50)],
        crs="EPSG:4326",
    )
    out = rescore_water_with_added_source(stress, [900.0, 4e6], "Loxodonta africana")

    assert out["stress_level"].iloc[0] == "low"
    for col in ("distance_m", "stress_score", "stress_level"):
        assert pd.isna(out[col].iloc[1])


def test_rescore_scores_each_occurrence_by_its_nearest_sources_type():
    from scripts.export_stress import rescore_water_with_added_source

    sci = "Loxodonta africana"
    stress = gpd.GeoDataFrame(
        {"distance_m": [60_000.0, 90_000.0], "water_type": ["pan", "pan"], "stress_score": [0.0] * 2, "stress_level": ["low"] * 2},
        geometry=[Point(0, 0), Point(1, 1)],
        crs="EPSG:4326",
    )
    out = rescore_water_with_added_source(stress, [90_000.0, 60_000.0], sci, added_water_type="river")

    assert list(out["water_type"]) == ["pan", "river"]
    weights = get_stressor_params(sci, "water")["type_weights"]
    pan, river = out["stress_score"]
    assert pan == pytest.approx(river * weights["river"] / weights["pan"])


def test_rescore_water_with_added_source_rejects_length_mismatch():
    from scripts.export_stress import rescore_water_with_added_source

    stress = gpd.GeoDataFrame(
        {"species": ["X"], "year": [2020], "distance_m": [1.0], "stress_score": [0.0], "stress_level": ["low"]},
        geometry=[Point(0, 0)],
        crs="EPSG:4326",
    )
    with pytest.raises(ValueError):
        rescore_water_with_added_source(stress, [1.0, 2.0], "X")


# ---------------------------------------------------------------------------
# Out-of-extent occurrences are UNCOVERED, not scored
#
# WHY: sjoin_nearest always returns a distance, so an occurrence the layer does
# not cover still gets scored — against whatever sits at the edge of the data.
# For a HAZARD that reads as a confident 0.0 ("verified safe"); for a RESOURCE
# it inverts into near-maximum stress. Both are fabrications. The shipped
# flamingo layer averaged 0.660 aggregate stress outside Africa vs 0.045 inside
# purely from this.
#
# Score(covered=False) already exists for exactly this and the engine already
# excludes uncovered scores from the noisy-OR — compute_species_stress just
# never passed None.
# ---------------------------------------------------------------------------


@pytest.fixture
def wide_roads():
    """A layer whose extent comfortably contains the far-away occurrence."""
    return gpd.GeoDataFrame(
        {"road_class": ["motorway"], "source_id": ["r0"], "region": ["africa"]},
        geometry=[LineString([(0, 0), (10, 10)])],
        crs="EPSG:4326",
    )


@pytest.fixture
def wide_settlements():
    return gpd.GeoDataFrame(
        {"settlement_class": ["city", "town"], "source_id": ["s0", "s1"], "region": ["africa", "africa"]},
        geometry=[Point(1, 1), Point(9, 9)],
        crs="EPSG:4326",
    )


@pytest.fixture
def narrow_water():
    """Water mapped only near the origin — bounds (0, 0, 0, 1)."""
    return gpd.GeoDataFrame({"type": ["river"]}, geometry=[LineString([(0, 0), (0, 1)])], crs="EPSG:4326")


@pytest.fixture
def far_occurrence():
    """At (5, 5): inside the road and settlement extents, far outside water's."""
    return gpd.GeoDataFrame(
        {"species": [_FROG], "year": [2021]},
        geometry=[Point(5, 5)],
        crs="EPSG:4326",
    )


def test_occurrence_outside_the_water_extent_reports_no_water_score(far_occurrence, narrow_water, wide_roads, wide_settlements):
    """Specifies: absent water data reads as unknown, never as scarcity."""
    result = _stress(far_occurrence, narrow_water, wide_roads, wide_settlements)

    assert result["stress_water"].iloc[0] is None


def test_uncovered_water_is_excluded_from_the_aggregate(far_occurrence, narrow_water, wide_roads, wide_settlements):
    """THE case that makes this a correctness bug rather than a labelling one.

    A RESOURCE inverts distance, so an out-of-extent point looks maximally
    water-stressed and saturates the noisy-OR. The aggregate must be the union
    of the covered stressors ONLY.
    """
    result = _stress(far_occurrence, narrow_water, wide_roads, wide_settlements)
    row = result.iloc[0]

    expected = 1.0 - (1.0 - row["stress_roads"]) * (1.0 - row["stress_settlements"])

    assert row["stress_aggregate"] == pytest.approx(expected)
    assert row["stress_aggregate"] < 0.99, "a fabricated water score would saturate the union"


def test_occurrence_outside_the_settlement_extent_reports_no_settlement_score(narrow_water, wide_roads):
    """The regional-subset case: the shipped settlements layer covers only
    eastern/southern Africa, so West African occurrences of every species sit
    outside it and were being scored a confident 0.0."""
    settlements_east_only = gpd.GeoDataFrame(
        {"settlement_class": ["city"], "source_id": ["s0"], "region": ["africa"]},
        geometry=[Point(30, -10)],
        crs="EPSG:4326",
    )
    west_african = gpd.GeoDataFrame(
        {"species": [_FROG], "year": [2021]},
        geometry=[Point(-5, 6)],
        crs="EPSG:4326",
    )

    result = compute_species_stress(west_african, water=narrow_water, roads=wide_roads, settlements=settlements_east_only, species=_FROG)

    assert result["stress_settlements"].iloc[0] is None


def test_aggregate_is_none_when_every_stressor_is_uncovered(far_occurrence, narrow_water):
    """No-data must propagate all the way up. An aggregate of 0.0 here would
    render as 'measured, unstressed' — the exact confusion Score.covered and
    the grey/green legend split exist to prevent."""
    empty_roads = gpd.GeoDataFrame({"road_class": [], "source_id": [], "region": []}, geometry=[], crs="EPSG:4326")
    empty_settlements = gpd.GeoDataFrame({"settlement_class": [], "source_id": [], "region": []}, geometry=[], crs="EPSG:4326")

    result = compute_species_stress(far_occurrence, water=narrow_water, roads=empty_roads, settlements=empty_settlements, species=_FROG)

    assert result["stress_aggregate"].iloc[0] is None


def test_fully_covered_occurrences_are_unaffected(occurrences, water, roads, settlements):
    """Regression guard: coverage must not disturb scoring where data exists.
    Every stressor here spans the occurrences, so every score stays a number."""
    covering_water = gpd.GeoDataFrame({"type": ["river"]}, geometry=[LineString([(-1, -1), (2, 2)])], crs="EPSG:4326")
    covering_roads = gpd.GeoDataFrame(
        {"road_class": ["motorway"], "source_id": ["r0"], "region": ["africa"]},
        geometry=[LineString([(-1, -1), (2, 2)])],
        crs="EPSG:4326",
    )
    covering_settlements = gpd.GeoDataFrame(
        {"settlement_class": ["city", "town"], "source_id": ["s0", "s1"], "region": ["africa", "africa"]},
        geometry=[Point(-1, -1), Point(2, 2)],
        crs="EPSG:4326",
    )

    result = compute_species_stress(occurrences, water=covering_water, roads=covering_roads, settlements=covering_settlements, species=_FROG)

    for col in ("stress_water", "stress_roads", "stress_settlements", "stress_aggregate"):
        assert result[col].notna().all(), f"{col} should be fully covered here"


# ---------------------------------------------------------------------------
# build_stress_from_scores must not certify coverage it cannot know
#
# This is the FAST path that actually produced the shipped stress_gbif_* files:
# it re-aggregates the already-computed per-stressor exports instead of
# recomputing distances. It wrapped every input in Score(value, True), so a
# missing per-stressor score would enter the noisy-OR as a measured 0.0.
# ---------------------------------------------------------------------------


def _scores_frame(col, values, pts):
    return gpd.GeoDataFrame(
        {"species": ["X"] * len(values), "year": [2019, 2020, 2021][: len(values)], col: values},
        geometry=pts,
        crs="EPSG:4326",
    )


def test_missing_per_stressor_score_is_excluded_from_the_aggregate():
    """A null water score means the water export had no reading there. The
    aggregate must be the union of what IS known, not of a fabricated zero."""
    from scripts.export_stress import build_stress_from_scores

    pts = [Point(0, 0)]
    water = _scores_frame("stress_score", [None], pts)
    roads = _scores_frame("road_threat_score", [0.5], pts)
    setts = _scores_frame("settlement_threat_score", [0.2], pts)

    out = build_stress_from_scores(water, roads, setts)

    assert out["stress_water"].iloc[0] is None
    assert out["stress_aggregate"].iloc[0] == pytest.approx(1.0 - (1 - 0.5) * (1 - 0.2))


def test_all_missing_per_stressor_scores_give_an_uncovered_aggregate():
    from scripts.export_stress import build_stress_from_scores

    pts = [Point(0, 0)]
    water = _scores_frame("stress_score", [None], pts)
    roads = _scores_frame("road_threat_score", [None], pts)
    setts = _scores_frame("settlement_threat_score", [None], pts)

    out = build_stress_from_scores(water, roads, setts)

    assert out["stress_aggregate"].iloc[0] is None


def test_present_scores_still_aggregate_exactly_as_before():
    """Regression guard: honouring nulls must not perturb the ordinary path."""
    from scripts.export_stress import build_stress_from_scores

    pts = [Point(0, 0), Point(1, 1), Point(2, 2)]
    triples = [(0.0, 0.2, 0.1), (0.5, 0.0, 0.4), (1.0, 0.3, 0.0)]
    water = _scores_frame("stress_score", [t[0] for t in triples], pts)
    roads = _scores_frame("road_threat_score", [t[1] for t in triples], pts)
    setts = _scores_frame("settlement_threat_score", [t[2] for t in triples], pts)

    out = build_stress_from_scores(water, roads, setts)

    for i, (w, r, s) in enumerate(triples):
        assert out["stress_aggregate"].iloc[i] == pytest.approx(1.0 - (1 - w) * (1 - r) * (1 - s))


# ---------------------------------------------------------------------------
# The nearest water source's TYPE reaches the scorer
#
# compute_species_stress passed FeatureProximity(distance, None) for water, so
# the expert type_weights in every species config — validated by species.py,
# read by get_water_type_weights, and consumed by nothing — never applied.
# A reed frog depends on wetlands (1.0) far more than rivers (0.6); an elephant
# is the other way round. None of that reached a score.
# ---------------------------------------------------------------------------


def _one_typed_water(water_type):
    """One nearby source of the given type, plus a distant anchor so the layer's
    extent covers the occurrence (see the fixture note above)."""
    return gpd.GeoDataFrame(
        {"water_type": [water_type, water_type]},
        geometry=[Point(0.0, 0.0), Point(2.0, 2.0)],
        crs="EPSG:4326",
    )


# ~222m from the source at (0, 0) — comfortably inside the frog's 2,000m water
# threshold. This matters: beyond the threshold every source saturates at
# maximum scarcity and the weighting becomes unobservable, so a far-away
# occurrence would make these tests pass no matter what the code did.
_NEAR_WATER = Point(0.002, 0)


def _frog_at_near_water():
    return gpd.GeoDataFrame({"species": [_FROG], "year": [2020]}, geometry=[_NEAR_WATER], crs="EPSG:4326")


def test_water_score_depends_on_the_nearest_source_type(wide_roads, wide_settlements):
    """Identical geometry, different water type — the score must differ.

    For Hyperolius marmoratus a lake (0.5) is a far less dependable resource
    than a wetland (1.0), so the lake must be strictly more stressful.
    """
    occ = _frog_at_near_water()

    wetland = compute_species_stress(occ, water=_one_typed_water("wetland"), roads=wide_roads, settlements=wide_settlements, species=_FROG)
    lake = compute_species_stress(occ, water=_one_typed_water("lake"), roads=wide_roads, settlements=wide_settlements, species=_FROG)

    assert lake["stress_water"].iloc[0] > wetland["stress_water"].iloc[0]


def test_water_type_weighting_matches_the_species_config(wide_roads, wide_settlements):
    """Pin the arithmetic to the configured weight, not just an ordering.

    An ordering-only assertion would survive the weight being applied with the
    wrong magnitude, or to the wrong stressor.
    """
    from wildlife_water_stress_atlas.analytics.water_access import get_water_type_weights
    from wildlife_water_stress_atlas.config.species import get_stressor_params

    occ = _frog_at_near_water()
    result = compute_species_stress(occ, water=_one_typed_water("lake"), roads=wide_roads, settlements=wide_settlements, species=_FROG)

    params = get_stressor_params(_FROG, "water")
    weight = get_water_type_weights(_FROG)["lake"]
    sensitivity = next(s["sensitivity"] for s in SPECIES_CONFIG[_FROG]["stressors"] if s["stressor_id"] == "water")

    distance = result["distance_to_water"].iloc[0]
    scarcity = min(distance / (params["threshold_m"] * weight), 1.0)
    assert scarcity < 1.0, "fixture must sit inside the usable threshold or weighting is unobservable"

    expected = sensitivity * scarcity

    assert result["stress_water"].iloc[0] == pytest.approx(expected)
    assert weight < 1.0, "fixture must use a discounted type or this asserts nothing"


def test_stress_view_scores_the_best_usable_water_source():
    """A hippo cannot use a saline lake: standing beside one is not zero stress."""
    species = "Hippopotamus amphibius"
    occ = gpd.GeoDataFrame({"species": [species], "year": [2020]}, geometry=[Point(0, 0)], crs="EPSG:4326")
    water = gpd.GeoDataFrame({"water_type": ["saline_lake", "river", "river"], "flow_m3s": [None, 50.0, 50.0]}, geometry=[Point(0.001, 0), Point(0.05, 0), Point(-1, -1)], crs="EPSG:4326")
    roads = gpd.GeoDataFrame({"road_class": ["primary"]}, geometry=[LineString([(-1, -1), (1, 1)])], crs="EPSG:4326")
    settlements = gpd.GeoDataFrame({"settlement_class": ["town"] * 2}, geometry=[Point(-1, -1), Point(1, 1)], crs="EPSG:4326")

    out = compute_species_stress(occ, water=water, roads=roads, settlements=settlements, species=species)
    assert out["water_type"].iloc[0] == "river"
    assert out["stress_water"].iloc[0] > 0.2

    none_usable = compute_species_stress(occ, water=water.assign(water_type="saline_lake"), roads=roads, settlements=settlements, species=species)
    assert pd.isna(none_usable["stress_water"].iloc[0])


def test_stress_view_skips_rivers_below_the_species_minimum():
    """A hippo beside a trickle is not beside water it can live in."""
    species = "Hippopotamus amphibius"
    occ = gpd.GeoDataFrame({"species": [species], "year": [2020]}, geometry=[Point(0, 0)], crs="EPSG:4326")
    water = gpd.GeoDataFrame({"water_type": ["river"] * 3, "flow_m3s": [0.01, 50.0, 50.0]}, geometry=[Point(0.001, 0), Point(0.05, 0), Point(-1, -1)], crs="EPSG:4326")
    roads = gpd.GeoDataFrame({"road_class": ["primary"]}, geometry=[LineString([(-1, -1), (1, 1)])], crs="EPSG:4326")
    settlements = gpd.GeoDataFrame({"settlement_class": ["town"] * 2}, geometry=[Point(-1, -1), Point(1, 1)], crs="EPSG:4326")

    out = compute_species_stress(occ, water=water, roads=roads, settlements=settlements, species=species)
    assert out["distance_to_water"].iloc[0] > 5_000

    # Ruled-out water still shows the layer describes this place: max scarcity, not "no data".
    far = water.assign(flow_m3s=[0.01, 0.01, 50.0])
    assert compute_species_stress(occ, water=far, roads=roads, settlements=settlements, species=species)["stress_water"].iloc[0] == 1.0


# ---------------------------------------------------------------------------
# Dry season: year-round water only, against the animal's own dry-season limit
# ---------------------------------------------------------------------------

_ELEPHANT = "Loxodonta africana"


@pytest.fixture
def dry_limit(monkeypatch):
    """Elephant water params with a known dry-season limit."""
    params = get_stressor_params(_ELEPHANT, "water")
    monkeypatch.setitem(params, "dry_season_threshold_m", 50_000)
    return params


@pytest.fixture
def seasonal_river_then_permanent_river():
    """A river ~1 km away that dries up, and a year-round one ~22 km away."""
    return gpd.GeoDataFrame(
        {"water_type": ["river"] * 3, "months_water": [11, 12, 12]},
        geometry=[Point(0.01, 0), Point(0.2, 0), Point(-3, -3)],
        crs="EPSG:4326",
    )


def _elephant(water, wide_roads, wide_settlements):
    occ = gpd.GeoDataFrame({"species": [_ELEPHANT], "year": [2020]}, geometry=[Point(0, 0)], crs="EPSG:4326")
    return compute_species_stress(occ, water=water, roads=wide_roads, settlements=wide_settlements, species=_ELEPHANT).iloc[0]


def test_dry_season_ignores_the_river_that_dries_up(dry_limit, seasonal_river_then_permanent_river, wide_roads, wide_settlements):
    out = _elephant(seasonal_river_then_permanent_river, wide_roads, wide_settlements)

    assert out["distance_to_water"] == pytest.approx(1_113, rel=0.01)
    assert out["stress_water"] == pytest.approx(1_113 / 300_000, rel=0.01)
    assert out["stress_water_dry"] == pytest.approx(22_264 / 50_000, rel=0.01)


def test_changing_the_dry_season_limit_changes_only_the_dry_score(monkeypatch, dry_limit, seasonal_river_then_permanent_river, wide_roads, wide_settlements):
    before = _elephant(seasonal_river_then_permanent_river, wide_roads, wide_settlements)
    monkeypatch.setitem(dry_limit, "dry_season_threshold_m", 100_000)
    after = _elephant(seasonal_river_then_permanent_river, wide_roads, wide_settlements)

    assert after["stress_water_dry"] == pytest.approx(before["stress_water_dry"] / 2)
    assert after["stress_aggregate"] == before["stress_aggregate"]


def test_an_animal_without_a_dry_season_limit_has_no_dry_score(monkeypatch, dry_limit, seasonal_river_then_permanent_river, wide_roads, wide_settlements):
    """Never another animal's number, and never its own year-round limit."""
    monkeypatch.delitem(dry_limit, "dry_season_threshold_m")
    out = _elephant(seasonal_river_then_permanent_river, wide_roads, wide_settlements)

    assert pd.isna(out["stress_water_dry"])
    assert out["stress_water"] > 0


def test_dry_season_outside_the_water_layer_is_no_data(dry_limit, seasonal_river_then_permanent_river, wide_roads, wide_settlements):
    elsewhere = seasonal_river_then_permanent_river.translate(xoff=20)
    water = seasonal_river_then_permanent_river.set_geometry(elsewhere)
    assert pd.isna(_elephant(water, wide_roads, wide_settlements)["stress_water_dry"])


def test_no_year_round_water_in_reach_is_maximum_dry_stress(dry_limit, seasonal_river_then_permanent_river, wide_roads, wide_settlements):
    """The layer covers the place and every river near it dries up: that is measured, not missing."""
    water = seasonal_river_then_permanent_river.assign(months_water=[11, 11, 12])
    assert _elephant(water, wide_roads, wide_settlements)["stress_water_dry"] == 1.0


def test_dry_season_score_is_written_to_the_export(tmp_path, dry_limit, seasonal_river_then_permanent_river, wide_roads, wide_settlements):
    source, out = tmp_path / "occ.gpkg", tmp_path / "out.geojson"
    gpd.GeoDataFrame({"species": [_ELEPHANT], "year": [2020]}, geometry=[Point(0, 0)], crs="EPSG:4326").to_file(source)

    export_species_stress(source, out, _ELEPHANT, water=seasonal_river_then_permanent_river, roads=wide_roads, settlements=wide_settlements)

    assert gpd.read_file(out)["stress_water_dry"].item() == pytest.approx(22_264 / 50_000, rel=0.01)
