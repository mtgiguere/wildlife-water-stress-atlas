"""
test_fetch_road_data_integration.py

INTEGRATION test for scripts/fetch_road_data.py — hits the REAL Geofabrik
network endpoint. Marked @pytest.mark.integration, skipped in CI.

WHY THIS EXISTS (see docs/TDD_CONTRACT.md, road-threat addendum, Blind spot A):
------------------------------------------------------------------------------
The unit suite in test_fetch_road_data.py builds its own zip+GPKG fixtures and
names the layer 'gis_osm_roads_free' itself, then reads it back. That proves the
parser is self-consistent — nothing more. It CANNOT catch a wrong assumption
about Geofabrik's *external* format, which is exactly how the historical
'gis_osm_roads_free_1' bug shipped: every real download silently produced zero
roads while every unit test stayed green.

These tests pull one small real country (São Tomé and Príncipe — the smallest
Africa sub-region GPKG that still contains major roads) and assert against what
Geofabrik ACTUALLY ships. They read the real layer names off the downloaded
file rather than re-confirming our own constant, so a drift between our
_ROADS_LAYER assumption and reality fails loudly instead of returning empty.

Run with:
    pytest tests/test_fetch_road_data_integration.py -m integration --no-cov
"""

import io
import tempfile
import zipfile
from pathlib import Path

import geopandas as gpd
import pytest
import requests

from scripts.fetch_road_data import (
    _PLACES_LAYER,
    _ROADS_LAYER,
    MAJOR_HIGHWAY_TAGS,
    TARGET_COUNTRIES,
    download_gpkg_zip,
    extract_roads_from_zip,
    extract_settlements_from_zip,
    fetch_country_osm,
    get_geofabrik_url,
)

# Smallest Geofabrik Africa sub-region that reliably contains major roads
# (primary/secondary/tertiary + link ramps). ~3.8 MB download.
SLUG = "sao-tome-and-principe"


@pytest.fixture(scope="module")
def real_gpkg_zip() -> bytes:
    """Download the real São Tomé GPKG zip once for the whole module."""
    return download_gpkg_zip(get_geofabrik_url(SLUG))


@pytest.mark.integration
def test_real_geofabrik_gpkg_contains_the_layer_we_read(real_gpkg_zip):
    """The layer name our code reads (_ROADS_LAYER) must actually exist in the
    file Geofabrik ships. This is the direct guard against the historical
    'gis_osm_roads_free_1' assumption — it reads the real layer list off the
    download rather than trusting our own constant."""
    with zipfile.ZipFile(io.BytesIO(real_gpkg_zip)) as zf:
        gpkg_name = next(n for n in zf.namelist() if n.endswith(".gpkg"))
        with tempfile.NamedTemporaryFile(suffix=".gpkg", delete=False) as f:
            f.write(zf.read(gpkg_name))
            temp_path = Path(f.name)

    try:
        real_layers = list(gpd.list_layers(temp_path)["name"])
    finally:
        temp_path.unlink(missing_ok=True)

    assert _ROADS_LAYER in real_layers, f"Our code reads layer {_ROADS_LAYER!r}, but the real Geofabrik GPKG ships layers {real_layers}. The external format has drifted."
    # Same external-format guard for the settlements layer (Pressure Type 2).
    assert _PLACES_LAYER in real_layers, f"Our code reads layer {_PLACES_LAYER!r}, but the real Geofabrik GPKG ships layers {real_layers}. The external format has drifted."


@pytest.mark.integration
def test_extract_settlements_from_real_download_is_nonempty_wgs84(real_gpkg_zip):
    """extract_settlements_from_zip on a REAL download returns places (not empty),
    renames Geofabrik's 'fclass' to 'place', and reprojects to WGS84. Guards the
    settlement external-format assumption the same way the roads test does."""
    result = extract_settlements_from_zip(real_gpkg_zip)

    assert not result.empty, "Real download produced zero settlements — layer name or format drift"
    assert "place" in result.columns
    assert "fclass" not in result.columns
    assert result.crs.to_string() == "EPSG:4326"


@pytest.mark.integration
def test_real_geofabrik_places_layer_carries_a_name_column(real_gpkg_zip):
    """PREMISE GUARD for labelled settlements: the upstream places layer must
    actually ship a `name`.

    The whole labelled-settlements feature rests on this external fact. A
    self-authored fixture asserting `name` survives our pipeline proves only that
    our code is self-consistent — exactly the Blind spot A trap. This reads the
    real download instead. If Geofabrik ever stops shipping names, this fails
    loudly rather than silently exporting a map of unlabeled dots.
    """
    result = extract_settlements_from_zip(real_gpkg_zip)

    assert "name" in result.columns, f"Geofabrik places layer no longer ships 'name'; real columns are {list(result.columns)}"
    assert result["name"].notna().any(), "Real download produced places but zero non-null names"


@pytest.mark.integration
def test_extract_roads_from_real_download_is_nonempty_wgs84(real_gpkg_zip):
    """extract_roads_from_zip on a REAL download returns roads (not empty),
    renames Geofabrik's 'fclass' to 'highway', and reprojects to WGS84.

    If _ROADS_LAYER were wrong, gpd.read_file would raise inside extract and it
    would return an empty GDF — so a non-empty result also proves the layer
    name is correct against reality."""
    result = extract_roads_from_zip(real_gpkg_zip)

    assert not result.empty, "Real download produced zero roads — layer name or format drift"
    assert "highway" in result.columns
    assert "fclass" not in result.columns
    assert result.crs.to_string() == "EPSG:4326"


@pytest.mark.integration
def test_fetch_country_osm_end_to_end_returns_major_roads():
    """Full pipeline against the real endpoint: download → extract → filter.
    The result must be non-empty and contain only major highway classes."""
    result = fetch_country_osm(SLUG)["roads"]

    assert not result.empty, "Real fetch returned zero major roads"
    assert set(result.columns) >= {"geometry", "highway"}
    assert result.crs.to_string() == "EPSG:4326"
    assert set(result["highway"]).issubset(MAJOR_HIGHWAY_TAGS), f"Non-major classes leaked through: {set(result['highway']) - MAJOR_HIGHWAY_TAGS}"


@pytest.mark.integration
def test_every_african_country_geofabrik_offers_is_fetched():
    """A country left off the list reads as having no roads: 20 with sightings were."""
    index = requests.get("https://download.geofabrik.de/index-v1-nogeom.json", timeout=60).json()
    offered = {f["properties"]["id"] for f in index["features"] if f["properties"].get("parent") == "africa"}
    islands_off_our_map = {"canary-islands", "cape-verde", "mauritius", "saint-helena-ascension-and-tristan-da-cunha", "seychelles"}
    combined = {"south-africa-and-lesotho"}  # each is also listed on its own

    assert set(TARGET_COUNTRIES) == offered - islands_off_our_map - combined
