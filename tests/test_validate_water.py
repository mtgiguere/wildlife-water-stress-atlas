"""Tests for scripts/validate_water.py, on tiny files. The real data is public but large."""

import hashlib
import threading
from functools import partial
from http.server import HTTPServer, SimpleHTTPRequestHandler

import geopandas as gpd
import pytest
from shapely.geometry import Point

from scripts.validate_water import compare, download, dry_season_tracks, water_readings

CSV = """timestamp,location-long,location-lat,individual-local-identifier
2009-07-01 12:00:00.000,16.0,-19.0,A
2009-07-01 12:00:00.000,16.0,-19.0,A
2009-01-01 12:00:00.000,16.0,-19.0,A
2009-10-31 12:00:00.000,16.1,-19.0,B
"""


@pytest.fixture
def served(tmp_path):
    (tmp_path / "tracks.csv").write_text(CSV)
    handler = partial(SimpleHTTPRequestHandler, directory=tmp_path)
    handler.log_message = lambda *a: None
    server = HTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}/tracks.csv", hashlib.md5((tmp_path / "tracks.csv").read_bytes()).hexdigest()
    server.shutdown()
    server.server_close()


def test_download_keeps_only_the_file_it_expected(tmp_path, served):
    url, md5 = served
    download(url, md5, tmp_path / "ok.csv")
    assert (tmp_path / "ok.csv").read_text() == CSV

    with pytest.raises(ValueError, match="checksum"):
        download(url, "0" * 32, tmp_path / "bad.csv")
    assert not (tmp_path / "bad.csv").exists()


def test_tracks_are_dry_season_only_without_repeats(tmp_path):
    (tmp_path / "t.csv").write_text(CSV)
    tracks = dry_season_tracks(tmp_path / "t.csv")
    assert tracks["animal"].tolist() == ["A", "B"]
    assert tracks.crs.is_projected


def _node(number, **tags):
    return {"type": "node", "id": number, "lon": 16.0 + number / 100, "lat": -19.0, "tags": {"natural": "water", **tags}}


def test_readings_separate_what_we_count_from_what_we_do_not():
    water = gpd.GeoDataFrame({"months_water": [12, 12, 11], "source_id": ["glwd_1", "osm_node/4", "hydrorivers_1"]}, geometry=[Point(16, -19), Point(16.04, -19), Point(17, -19)], crs="EPSG:4326")
    elements = [_node(1, name="Named"), _node(2), _node(3, name="Dries", intermittent="yes"), _node(4, intermittent="no"), _node(5, name="Sewage", water="wastewater")]

    sizes = {name: len(shapes) for name, shapes in water_readings(water, elements).items()}

    # The first row is the real scoring layer; the rest start from it without its OpenStreetMap water.
    assert sizes == {"scoring layer": 2, "marked year-round only": 2, "+ small and named": 3, "+ all unmarked": 4, "+ marked as drying up": 5}


def test_compare_reports_each_reading_against_chance(tmp_path):
    (tmp_path / "t.csv").write_text("timestamp,location-long,location-lat,individual-local-identifier\n" + "".join(f"2009-07-0{d} {h:02}:00:00,16.0,-19.0,A\n" for d in range(1, 7) for h in range(24)))
    at, away = gpd.GeoSeries([Point(16, -19)], crs=4326), gpd.GeoSeries([Point(17, -19)], crs=4326)

    table = compare(dry_season_tracks(tmp_path / "t.csv"), {"at": at, "away": away}).set_index("water")

    assert table.loc["at", ["visits", "chance", "animals_better"]].tolist() == [1, 0, "1/1"]
    assert table.loc["away", ["visits", "chance", "animals_better"]].tolist() == [0, 0, "0/1"]
