"""
test_fetch_river_gauges.py

Tests for scripts/fetch_river_gauges.py: tiny real zips served over real HTTP. An
integration test checks the live files still hold what we read.
"""

import io
import json
import zipfile

import geopandas as gpd
import pandas as pd
import pytest
from shapely.geometry import LineString, Point

from scripts.fetch_river_gauges import GIRES_STATIONS, GIRES_URL, GSIM_CATALOG, GSIM_CATALOG_URL, GSIM_MONTHLY_URL, fetch_river_gauges
from wildlife_water_stress_atlas.utils.remote_file import RemoteFile


def _zipped(files: dict) -> bytes:
    body = io.BytesIO()
    with zipfile.ZipFile(body, "w", zipfile.ZIP_DEFLATED) as z:
        for name, content in files.items():
            z.writestr(name, content)
    return body.getvalue()


def _monthly(flow: float) -> str:
    rows = [f"{1990 + y}-{m:02d}-28,\t{flow},\t0,\t30" for y in range(10) for m in range(1, 13)]
    return "\n".join(["# METADATA: a comment", '"date",\t"MIN7",\t"n.missing",\t"n.available"', *rows, "2000-01-31,\tNA,\t31,\t0"])


@pytest.fixture
def sources(tmp_path, serve):
    """Rivers 1-4. GIRES measured 1 (dry). GSIM has 1 again, 2 (flows), 3 (dry), and one with no monthly file."""
    rivers = tmp_path / "rivers.gpkg"
    lines = [LineString([(20 + i, -5), (20.5 + i, -5)]) for i in range(4)]
    gpd.GeoDataFrame({"HYRIV_ID": [1, 2, 3, 4], "UPLAND_SKM": [100.0, 200.0, 300.0, 400.0]}, geometry=lines, crs="EPSG:4326").to_file(rivers)

    shp = tmp_path / "stations.shp"
    stations = {"GRDC_NO": [None, "55"], "gsim_no": ["AA_1", None], "HYRIV_ID": [1, 999], "mDur": [40.0, 0.0], "totalyrin": [20, 20], "lastyrin": [2010.0, 2010.0]}
    gpd.GeoDataFrame(stations, geometry=[Point(20.2, -5), Point(100, 50)], crs="EPSG:4326").to_file(shp)

    catalog = pd.DataFrame({"gsim.no": ["AA_1", "AA_2", "AA_3", "AA_4"], "grdb.no": [None, None, None, None], "latitude": -5.0, "longitude": [20.2, 21.2, 22.2, 23.2], "area": [100, 200, 300, 400]})
    monthly = {f"GSIM_indices/TIMESERIES/monthly/{n}.mon": _monthly(flow) for n, flow in (("AA_1", 9.0), ("AA_2", 9.0), ("AA_3", 0.0))}
    return {
        "hydrorivers_path": rivers,
        "gires_url": serve(_zipped({GIRES_STATIONS: shp.with_suffix(".dbf").read_bytes()})),
        "catalog_url": serve(_zipped({GSIM_CATALOG: catalog.to_csv(index=False)})),
        "monthly_url": serve(_zipped(monthly)),
    }


def test_fetch_writes_one_verdict_per_gauged_river_and_records_the_sources(tmp_path, sources):
    out = tmp_path / "data" / "gauges.csv"

    fetch_river_gauges(out, **sources)

    table = pd.read_csv(out).set_index("HYRIV_ID")
    assert table["runs_dry"].to_dict() == {1: True, 2: False, 3: True}
    assert table["source"].to_dict() == {1: "GIRES", 2: "GSIM", 3: "GSIM"}
    assert table["last_year"].to_dict() == {1: 2010, 2: 1999, 3: 1999}
    source = json.loads(out.with_suffix(".source.json").read_text(encoding="utf-8"))
    assert source["rows"] == 3
    assert source["retrieved"]
    assert {source["gires_url"], source["catalog_url"], source["monthly_url"]} == {sources["gires_url"], sources["catalog_url"], sources["monthly_url"]}
    assert sorted(p.name for p in out.parent.iterdir()) == ["gauges.csv", "gauges.source.json"]


def test_a_broken_download_keeps_the_old_file(tmp_path, sources, serve):
    out = tmp_path / "gauges.csv"
    out.write_text("old")

    with pytest.raises(ValueError, match="monthly"):
        fetch_river_gauges(out, **{**sources, "monthly_url": serve(_zipped({"other.txt": "x"}))})

    assert out.read_text() == "old"


@pytest.mark.integration
def test_the_live_files_still_hold_the_gauges():
    assert GIRES_STATIONS in zipfile.ZipFile(RemoteFile(GIRES_URL)).namelist()
    assert GSIM_CATALOG in zipfile.ZipFile(io.BufferedReader(RemoteFile(GSIM_CATALOG_URL), 1 << 20)).namelist()
    names = zipfile.ZipFile(io.BufferedReader(RemoteFile(GSIM_MONTHLY_URL), 1 << 22)).namelist()
    assert sum("/monthly/ZA_" in n for n in names) > 100
