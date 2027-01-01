"""
test_fetch_road_data.py

Tests for scripts/fetch_road_data.py

TESTING STRATEGY:
-----------------
Geofabrik downloads are mocked via requests.get — no live HTTP calls.
extract_roads_from_zip is tested with real in-memory zip+GPKG fixtures
because the zip/file logic is the hard part and deserves real coverage.

FUNCTION COVERAGE:
------------------
- get_geofabrik_url(country_slug)         — URL construction
- download_gpkg_zip(url)                  — HTTP download
- extract_roads_from_zip(zip_bytes)       — unzip + read lines layer

The per-country and all-country fetches are tested in test_fetch_osm_data.py.
"""

import io
import zipfile
from pathlib import Path
from unittest.mock import MagicMock

import geopandas as gpd
import pytest
from shapely.geometry import LineString

REQUESTS_GET = "scripts.fetch_road_data.requests.get"


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


def make_gpkg_zip(tmp_path: Path, highway_values: list[str]) -> bytes:
    """Build zip bytes containing a GPKG matching Geofabrik free format.

    Geofabrik free GPKGs use layer 'gis_osm_roads_free' with an 'fclass'
    column (not 'highway') — same values, different column name.
    """
    gdf = gpd.GeoDataFrame(
        {
            "fclass": highway_values,
            "name": [f"Road {i}" for i in range(len(highway_values))],
        },
        geometry=[LineString([(i, 0), (i + 1, 0)]) for i in range(len(highway_values))],
        crs="EPSG:4326",
    )
    gpkg_path = tmp_path / "country-latest.gpkg"
    gdf.to_file(gpkg_path, layer="gis_osm_roads_free", driver="GPKG")

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.write(gpkg_path, "country-latest.gpkg")
    return buf.getvalue()


def make_gpkg_zip_from_gdf(tmp_path: Path, gdf: gpd.GeoDataFrame) -> bytes:
    """Build zip bytes from an arbitrary GDF written as the roads layer.

    Lets tests construct edge-case layers (empty, or missing the fclass/
    highway column) that make_gpkg_zip cannot.
    """
    gpkg_path = tmp_path / "country-latest.gpkg"
    gdf.to_file(gpkg_path, layer="gis_osm_roads_free", driver="GPKG")

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.write(gpkg_path, "country-latest.gpkg")
    return buf.getvalue()


def mock_response(content: bytes, status_code: int = 200) -> MagicMock:
    resp = MagicMock()
    resp.status_code = status_code
    resp.content = content
    resp.headers = {"content-length": str(len(content))}
    resp.iter_content = lambda chunk_size: iter([content])
    resp.raise_for_status = MagicMock()
    if status_code >= 400:
        import requests

        resp.raise_for_status.side_effect = requests.HTTPError(f"{status_code}")
    return resp


# ---------------------------------------------------------------------------
# get_geofabrik_url
# ---------------------------------------------------------------------------


def test_get_geofabrik_url_uses_the_country_folder():
    """Geofabrik moved each country into its own folder, and the old path 404s. The
    integration test checks this against the real site."""
    from scripts.fetch_road_data import get_geofabrik_url

    assert get_geofabrik_url("kenya") == "https://download.geofabrik.de/africa/kenya/kenya-latest-free.gpkg.zip"


# ---------------------------------------------------------------------------
# download_gpkg_zip
# ---------------------------------------------------------------------------


def test_download_gpkg_zip_calls_requests_get(monkeypatch):
    from scripts.fetch_road_data import download_gpkg_zip

    captured = {}

    def mock_get(url, **kwargs):
        captured["url"] = url
        return mock_response(b"fake zip content")

    monkeypatch.setattr(REQUESTS_GET, mock_get)

    download_gpkg_zip("https://example.com/kenya.gpkg.zip")

    assert captured["url"] == "https://example.com/kenya.gpkg.zip"


def test_download_gpkg_zip_returns_bytes(monkeypatch):
    from scripts.fetch_road_data import download_gpkg_zip

    monkeypatch.setattr(REQUESTS_GET, lambda url, **kw: mock_response(b"zip content"))

    result = download_gpkg_zip("https://example.com/kenya.gpkg.zip")

    assert isinstance(result, bytes)
    assert len(result) > 0


def test_download_gpkg_zip_raises_on_http_error(monkeypatch):
    import requests as req

    from scripts.fetch_road_data import download_gpkg_zip

    monkeypatch.setattr(REQUESTS_GET, lambda url, **kw: mock_response(b"", 404))

    with pytest.raises(req.HTTPError):
        download_gpkg_zip("https://example.com/notfound.gpkg.zip")


# ---------------------------------------------------------------------------
# extract_roads_from_zip
# ---------------------------------------------------------------------------


def test_extract_roads_from_zip_returns_geodataframe(tmp_path):
    from scripts.fetch_road_data import extract_roads_from_zip

    zip_bytes = make_gpkg_zip(tmp_path, ["motorway", "primary"])
    result = extract_roads_from_zip(zip_bytes)

    assert isinstance(result, gpd.GeoDataFrame)


def test_extract_roads_from_zip_reads_gis_osm_roads_layer(tmp_path):
    """Geofabrik free GPKGs use layer gis_osm_roads_free, not lines."""
    from scripts.fetch_road_data import extract_roads_from_zip

    zip_bytes = make_gpkg_zip(tmp_path, ["motorway", "primary"])
    result = extract_roads_from_zip(zip_bytes)

    assert len(result) == 2


def test_extract_roads_from_zip_renames_fclass_to_highway(tmp_path):
    """Geofabrik uses fclass instead of highway — must be renamed for the pipeline."""
    from scripts.fetch_road_data import extract_roads_from_zip

    zip_bytes = make_gpkg_zip(tmp_path, ["motorway"])
    result = extract_roads_from_zip(zip_bytes)

    assert "highway" in result.columns
    assert "fclass" not in result.columns


def test_extract_roads_from_zip_has_highway_column(tmp_path):
    from scripts.fetch_road_data import extract_roads_from_zip

    zip_bytes = make_gpkg_zip(tmp_path, ["motorway"])
    result = extract_roads_from_zip(zip_bytes)

    assert "highway" in result.columns


def test_extract_roads_from_zip_output_is_wgs84(tmp_path):
    from scripts.fetch_road_data import extract_roads_from_zip

    zip_bytes = make_gpkg_zip(tmp_path, ["primary"])
    result = extract_roads_from_zip(zip_bytes)

    assert result.crs.to_string() == "EPSG:4326"


def test_extract_roads_from_zip_returns_empty_when_layer_has_no_rows(tmp_path):
    """A roads layer that exists but contains zero features yields an empty GDF."""
    from scripts.fetch_road_data import extract_roads_from_zip

    empty_layer = gpd.GeoDataFrame({"fclass": []}, geometry=gpd.GeoSeries([], crs="EPSG:4326"))
    zip_bytes = make_gpkg_zip_from_gdf(tmp_path, empty_layer)

    result = extract_roads_from_zip(zip_bytes)

    assert isinstance(result, gpd.GeoDataFrame)
    assert len(result) == 0


def test_an_unreadable_download_is_an_error_not_an_empty_country():
    """It used to become zero roads, which then scored as zero threat."""
    from scripts.fetch_road_data import extract_roads_from_zip, extract_settlements_from_zip

    for extract in (extract_roads_from_zip, extract_settlements_from_zip):
        with pytest.raises(zipfile.BadZipFile):
            extract(b"this is not a zip file")


def test_a_zip_without_a_gpkg_is_an_error():
    from scripts.fetch_road_data import extract_roads_from_zip

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("README.txt", "no gpkg here")

    with pytest.raises(ValueError, match="gpkg"):
        extract_roads_from_zip(buf.getvalue())


def test_a_renamed_class_column_is_an_error(tmp_path):
    """Otherwise a format change upstream reads as a country with no roads."""
    from scripts.fetch_road_data import extract_roads_from_zip

    renamed = gpd.GeoDataFrame({"other": ["x"]}, geometry=[LineString([(0, 0), (1, 0)])], crs="EPSG:4326")

    with pytest.raises(ValueError, match="fclass"):
        extract_roads_from_zip(make_gpkg_zip_from_gdf(tmp_path, renamed))
