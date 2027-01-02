"""
test_river_gauges.py

Tests for ingest/river_gauges.py (what a gauge says, which river it is on, how far along
the river it speaks for) and for reading one file out of a remote zip.
"""

import io
import zipfile

import geopandas as gpd
import pandas as pd
import pytest
from shapely.geometry import LineString, Point

from wildlife_water_stress_atlas.ingest.river_gauges import place_gauges, river_verdicts, runs_dry
from wildlife_water_stress_atlas.utils.remote_file import RemoteFile, read_member


def _record(years=10, dry_months=(), days=30, dry_years=None):
    """Monthly GSIM rows; dry_months have a week without flow, in the first dry_years years."""
    dry_years = years if dry_years is None else dry_years
    rows = [(f"{1990 + y}-{m:02d}-28", 0.0 if m in dry_months and y < dry_years else 5.0, days) for y in range(years) for m in range(1, 13)]
    return pd.DataFrame(rows, columns=["date", "MIN7", "n.available"])


@pytest.mark.parametrize(
    "record,expected",
    [
        (_record(), False),
        (_record(dry_months=[9]), True),
        (_record(dry_months=[9], dry_years=9), False),  # under one dry month a year on average
        (_record(dry_months=[8, 9], dry_years=5), True),
        (_record(years=7, dry_months=[9]), None),  # too short to say
        (_record(dry_months=[9], days=10), None),  # mostly missing days
        (_record()[lambda r: ~r["date"].str.contains("-09-")], None),  # the dry month was never measured
    ],
)
def test_runs_dry_needs_a_dry_month_a_year_and_a_long_enough_record(record, expected):
    assert runs_dry(record) is expected


def test_a_missing_reading_is_not_a_dry_one():
    record = _record(years=12)
    record.loc[record["date"].str.contains("-09-") & (record.index < 24), "MIN7"] = None
    assert runs_dry(record) is False


def test_a_gauge_goes_on_the_nearby_river_with_the_matching_catchment():
    rivers = gpd.GeoDataFrame(
        {"HYRIV_ID": [1, 2, 3], "UPLAND_SKM": [100.0, 5000.0, 5100.0]},
        geometry=[LineString([(31, -25), (31.1, -25)]), LineString([(31, -25.01), (31.1, -25.01)]), LineString([(33, -25), (33.1, -25)])],
        crs="EPSG:4326",
    )
    gauges = gpd.GeoDataFrame(
        {"area": [5100.0, 100.0, 1000.0, None]},
        geometry=[Point(31.05, -25.0)] * 4,
        crs="EPSG:4326",
        index=["big", "small", "no match", "no area"],
    )
    assert place_gauges(gauges, rivers).to_dict() == {"big": 2, "small": 1}


# 1 -> 2 -> 3 -> 4 is the main river; side stream 9 joins at 3.
NETWORK = pd.DataFrame({"HYRIV_ID": [1, 2, 3, 4, 9], "NEXT_DOWN": [2, 3, 4, 0, 3], "UPLAND_SKM": [100.0, 120.0, 170.0, 400.0, 40.0]})


def _gauges(*rows):
    return pd.DataFrame(rows, columns=["HYRIV_ID", "runs_dry"])


def test_a_gauge_speaks_for_its_river_until_the_catchment_changes_by_half():
    assert river_verdicts(_gauges((2, False)), NETWORK).to_dict() == {1: False, 2: False, 3: False}


def test_a_gauge_does_not_speak_for_a_side_stream():
    assert 9 not in river_verdicts(_gauges((3, True)), NETWORK)


def test_the_gauge_with_the_closest_catchment_wins_and_a_river_keeps_its_own():
    assert river_verdicts(_gauges((1, True), (3, False)), NETWORK).to_dict() == {1: True, 2: True, 3: False}
    assert river_verdicts(_gauges((3, False), (1, True)), NETWORK).to_dict() == {1: True, 2: True, 3: False}


def test_a_gauge_on_an_unknown_river_is_an_error():
    with pytest.raises(ValueError, match="77"):
        river_verdicts(_gauges((77, True)), NETWORK)


@pytest.mark.parametrize("compression", [zipfile.ZIP_DEFLATED, zipfile.ZIP_STORED])
def test_one_file_is_read_from_a_remote_zip(serve, compression):
    body = io.BytesIO()
    with zipfile.ZipFile(body, "w", compression) as z:
        z.writestr("a.txt", "first " * 50)
        z.writestr("folder/b.txt", "second " * 50)
    url = serve(body.getvalue())
    info = zipfile.ZipFile(RemoteFile(url)).getinfo("folder/b.txt")

    assert read_member(url, info) == b"second " * 50

    info.CRC += 1
    with pytest.raises(zipfile.BadZipFile, match="b.txt"):
        read_member(url, info)
