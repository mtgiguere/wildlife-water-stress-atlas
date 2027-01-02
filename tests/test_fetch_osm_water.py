"""
test_fetch_osm_water.py

Tests for scripts/fetch_osm_water.py: real HTTP against a small local server that
answers in Overpass's format. An integration test checks the live service.
"""

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import geopandas as gpd
import pytest
from shapely.geometry import Point

from scripts.fetch_osm_water import fetch_osm_water
from wildlife_water_stress_atlas.ingest.osm_water import is_usable_water, lasts_all_year, query_water, year_round_evidence


@pytest.fixture
def serve():
    servers = []

    def start(answer: dict, status: int = 200) -> str:
        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                self.rfile.read(int(self.headers["Content-Length"]))
                body = json.dumps(answer).encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        server = HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        servers.append(server)
        return f"http://127.0.0.1:{server.server_port}/"

    yield start
    for server in servers:
        server.shutdown()
        server.server_close()


def _line(*coordinates):
    return [{"lon": x, "lat": y} for x, y in coordinates]


POND = {"natural": "water", "water": "pond", "intermittent": "no"}
ELEMENTS = [
    {"type": "node", "id": 1, "lon": 16.0, "lat": -19.0, "tags": {"natural": "spring", "intermittent": "no", "name": "Spring"}},
    {"type": "way", "id": 2, "geometry": _line((0, 0), (1, 0), (1, 1), (0, 1), (0, 0)), "tags": {**POND, "salt": "yes"}},
    # A lake whose shore is split over two ways, with an island.
    {
        "type": "relation",
        "id": 3,
        "tags": POND,
        "members": [
            {"type": "way", "role": "outer", "geometry": _line((10, 0), (14, 0), (14, 4))},
            {"type": "way", "role": "outer", "geometry": _line((14, 4), (10, 4), (10, 0))},
            {"type": "way", "role": "inner", "geometry": _line((11, 1), (12, 1), (12, 2), (11, 2), (11, 1))},
        ],
    },
    # Does not say how long it lasts: counted if it is small and has a name.
    {"type": "node", "id": 5, "lon": 18.0, "lat": -19.0, "tags": {"natural": "waterhole", "name": "Okaukuejo"}},
    {"type": "node", "id": 6, "lon": 18.1, "lat": -19.0, "tags": {"natural": "waterhole"}},
    {"type": "way", "id": 7, "geometry": _line((20, 0), (21, 0), (21, 1), (20, 1), (20, 0)), "tags": {"natural": "water", "name": "Lake Natron"}},
    {"type": "node", "id": 4, "lon": 17.0, "lat": -19.0, "tags": {**POND, "water": "wastewater"}},
]


def _answer(elements):
    return {"osm3s": {"timestamp_osm_base": "2027-01-01T00:00:00Z"}, "elements": elements}


def test_fetch_writes_usable_water_with_its_shape_and_source(tmp_path, serve):
    out = tmp_path / "osm" / "water.gpkg"
    fetch_osm_water(out, serve(_answer(ELEMENTS)))

    water = gpd.read_file(out).set_index("osm_id")
    assert water["salty"].to_dict() == {"node/1": False, "way/2": True, "relation/3": False, "node/5": False}
    assert water["evidence"].to_dict() == {"node/1": "marked", "way/2": "marked", "relation/3": "marked", "node/5": "named"}
    assert water.geometry["node/1"].equals(Point(16, -19))
    assert water.geometry["way/2"].area == pytest.approx(1)
    assert water.geometry["relation/3"].area == pytest.approx(16 - 1)
    source = json.loads(out.with_suffix(".source.json").read_text(encoding="utf-8"))
    assert source["osm_timestamp"] == "2027-01-01T00:00:00Z"
    assert source["features"] == 4
    assert "OpenStreetMap contributors" in source["attribution"]


@pytest.mark.parametrize(
    "tags,usable",
    [
        ({"natural": "water", "intermittent": "no"}, True),
        ({"natural": "waterhole", "seasonal": "no"}, True),
        ({"amenity": "watering_place", "intermittent": "no"}, True),
        ({"landuse": "reservoir", "intermittent": "no"}, True),
        ({"natural": "water"}, False),  # does not say: unknown is not year-round
        ({"natural": "water", "intermittent": "no", "seasonal": "wet_season"}, False),
        ({"natural": "water", "intermittent": "yes", "seasonal": "no"}, False),
        ({**POND, "disused": "yes"}, False),
        ({**POND, "abandoned": "yes"}, False),
        ({**POND, "access": "private"}, False),
        ({**POND, "access": "yes"}, True),
        *[({**POND, "water": kind}, False) for kind in ("wastewater", "basin", "river", "canal", "fountain", "lagoon", "something_new")],
        *[({**POND, "water": kind}, True) for kind in ("lake", "reservoir", "pan", "oxbow")],
        ({"man_made": "water_well", "intermittent": "no"}, False),
    ],
)
def test_only_open_water_marked_year_round_counts(tags, usable):
    assert bool(is_usable_water(tags) and lasts_all_year(tags)) is usable


@pytest.mark.parametrize(
    "tags,area_km2,evidence",
    [
        ({"natural": "water", "name": "Guvalala Pan"}, 0.01, "named"),
        ({"natural": "water", "name": "Guvalala Pan"}, 1.0, "named"),
        ({"natural": "water", "name": "Lake Eyasi"}, 1.01, None),  # lakes come from GLWD, which knows salty from fresh
        ({"natural": "water"}, 0.01, None),
        ({"natural": "water", "name": " "}, 0.01, None),
        ({"natural": "water", "name": "Big", "intermittent": "no"}, 500, "marked"),
        ({"natural": "water", "name": "Moringa", "intermittent": "yes"}, 0.01, None),
        ({"natural": "spring", "name": "Aus"}, 0, None),  # springs were not tested against real animals
        ({"natural": "spring", "intermittent": "no"}, 0, "marked"),
        ({"natural": "water", "water": "wastewater", "name": "Works"}, 0.01, None),
        *[
            ({"natural": "water", "name": n}, 0.5, None)
            for n in ("Sebkhet Fares", "سبخة قربة", "Chott El Frain", "Kauroko Salt Pan", "Dry Lake Salt Bed", "Salinas", "Oued Tenanet", "وادي الرمل", "Umsindusi River")
        ],
        *[({"natural": "water", "name": n}, 0.5, "named") for n in ("Sand River Dam", "Barrage Oued Rmel", "Presa del Salto del Perro", "Two Rivers Dam", "Saltpetre Dam")],
    ],
)
def test_unmarked_water_counts_only_if_small_and_named(tags, area_km2, evidence):
    assert year_round_evidence(tags, area_km2) == evidence


@pytest.mark.parametrize(
    "answer,status",
    [
        ({**_answer(ELEMENTS), "remark": "runtime error: Query timed out"}, 200),  # partial data, sent as a success
        (_answer([]), 200),
        ({}, 504),
    ],
)
def test_an_incomplete_answer_keeps_the_old_file(tmp_path, serve, answer, status):
    out = tmp_path / "water.gpkg"
    out.write_text("old")
    with pytest.raises((OSError, ValueError)):
        fetch_osm_water(out, serve(answer, status))
    assert out.read_text() == "old"


def test_water_that_does_not_say_is_told_apart_from_water_that_dries_up():
    assert lasts_all_year({"natural": "water"}) is None
    assert lasts_all_year({"natural": "water", "intermittent": "yes"}) is False


@pytest.mark.integration
def test_the_live_service_knows_etosha_waterholes():
    elements = query_water((15.5, -19.3, 17.2, -18.4))["elements"]
    usable = [e["tags"] for e in elements if is_usable_water(e.get("tags", {}))]
    assert sum(lasts_all_year(t) is True for t in usable) >= 10
    assert sum(lasts_all_year(t) is None and "name" in t for t in usable) >= 10
