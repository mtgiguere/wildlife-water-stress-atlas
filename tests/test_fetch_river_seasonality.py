"""
test_fetch_river_seasonality.py

Tests for scripts/fetch_river_seasonality.py: a tiny real zip holding a real .dbf,
served over real HTTP with range requests. An integration test checks the live file.
"""

import json
import threading
import zipfile
from http.server import BaseHTTPRequestHandler, HTTPServer

import geopandas as gpd
import pandas as pd
import pytest
from shapely.geometry import Point

from scripts.fetch_river_seasonality import GIRES_URL, MEMBER, RemoteFile, fetch_river_seasonality


@pytest.fixture
def serve():
    """Serve bytes at a local URL. ranges=False ignores Range, as some hosts do."""
    servers = []

    def start(body: bytes, ranges: bool = True) -> str:
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                if ranges:
                    first, last = self.headers["Range"].removeprefix("bytes=").split("-")
                    part = body[int(first) : int(last) + 1]
                    self.send_response(206)
                    self.send_header("Content-Range", f"bytes {first}-{last}/{len(body)}")
                else:
                    part = body
                    self.send_response(200)
                self.send_header("Content-Length", str(len(part)))
                self.end_headers()
                self.wfile.write(part)

            def log_message(self, *args):
                pass

        server = HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        servers.append(server)
        return f"http://127.0.0.1:{server.server_port}/rivers.zip"

    yield start
    for server in servers:
        server.shutdown()
        server.server_close()


def _zip(tmp_path, probabilities) -> bytes:
    shp = tmp_path / "rivers.shp"
    table = {"HYRIV_ID": range(10000001, 10000001 + len(probabilities)), "predprob30": probabilities, "unused": 1}
    gpd.GeoDataFrame(table, geometry=[Point(0, 0)] * len(probabilities), crs="EPSG:4326").to_file(shp)
    path = tmp_path / "rivers.zip"
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.write(shp.with_suffix(".dbf"), MEMBER)
    return path.read_bytes()


def test_fetch_keeps_the_id_and_probability_and_records_the_source(tmp_path, serve):
    url, out = serve(_zip(tmp_path, [0.9, 0.1])), tmp_path / "data" / "seasonality.csv"

    fetch_river_seasonality(out, url)

    assert pd.read_csv(out).to_dict("list") == {"HYRIV_ID": [10000001, 10000002], "predprob30": [0.9, 0.1]}
    source = json.loads(out.with_suffix(".source.json").read_text(encoding="utf-8"))
    assert source["url"] == url
    assert source["rows"] == 2
    assert source["retrieved"]
    assert sorted(p.name for p in out.parent.iterdir()) == ["seasonality.csv", "seasonality.source.json"]


@pytest.mark.parametrize("bad", [None, 1.5, -0.1])
def test_a_missing_or_impossible_probability_keeps_the_old_file(tmp_path, serve, bad):
    out = tmp_path / "seasonality.csv"
    out.write_text("old")

    with pytest.raises(ValueError, match="predprob30"):
        fetch_river_seasonality(out, serve(_zip(tmp_path, [0.5, bad])))

    assert out.read_text() == "old"


def test_a_server_that_ignores_ranges_is_an_error(serve):
    """Otherwise each small read would pull the whole 1.7 GB file."""
    with pytest.raises(OSError, match="range"):
        RemoteFile(serve(b"x" * 100, ranges=False))


@pytest.mark.integration
def test_the_live_file_still_holds_the_africa_table():
    with zipfile.ZipFile(RemoteFile(GIRES_URL)) as z:
        assert z.getinfo(MEMBER).file_size > 1_000_000_000
