"""
fetch_osm_water.py

Downloads the waterholes, ponds, reservoirs and springs that OpenStreetMap says hold
water all year, across Africa. Parks such as Etosha and Hwange pump water through the
dry season; no other source we use has it.

Only water MARKED year-round counts (intermittent=no or seasonal=no). Most waterholes do
not say, and guessing that they do would give animals water that may not be there.
Wells are left out: many are on farms and in villages.

USAGE:
------
    python scripts/fetch_osm_water.py
    python scripts/build_scoring_water.py     # then rebuild the scoring layer

OUTPUT (not committed):
-----------------------
    data/raw/water/osm/year_round_water.gpkg         osm_id, name, salty, geometry
    data/raw/water/osm/year_round_water.source.json  where it came from, and when

Data (c) OpenStreetMap contributors, Open Database License: openstreetmap.org/copyright
"""

import json
import os
from datetime import UTC, datetime
from pathlib import Path

import geopandas as gpd
import requests
import shapely
from shapely.geometry import LineString, Point, Polygon
from shapely.geometry.base import BaseGeometry

OVERPASS_URL = "https://overpass-api.de/api/interpreter"
OSM_WATER_PATH = Path("data/raw/water/osm/year_round_water.gpkg")
AFRICA_BBOX = (-20, -36, 55, 38)  # lon_min, lat_min, lon_max, lat_max

# Values of the `water` tag an animal can drink from. None: the mapper did not say.
# Rivers come from HydroRIVERS. A lagoon may be sea water, a basin may be industrial.
USABLE_KINDS = {None, "pond", "lake", "reservoir", "pan", "oxbow", "natural"}


def query_overpass(url: str = OVERPASS_URL, bbox: tuple = AFRICA_BBOX) -> dict:
    """
    Every water feature in the box tagged intermittent=no or seasonal=no, with its shape.

    Raises:
        requests.HTTPError: if the service refuses.
        ValueError: if it ran out of time or memory, which it reports in an otherwise
                    successful answer holding only part of the data.
    """
    lon_min, lat_min, lon_max, lat_max = bbox
    kinds = ['["natural"~"^(water|spring|waterhole)$"]', '["amenity"="watering_place"]', '["landuse"="reservoir"]']
    wanted = "".join(f'nwr{kind}["{tag}"="no"];' for kind in kinds for tag in ("intermittent", "seasonal"))
    query = f"[out:json][timeout:120][bbox:{lat_min},{lon_min},{lat_max},{lon_max}];({wanted});out geom;"

    response = requests.post(url, data={"data": query}, headers={"User-Agent": "geodata-fetch/1.0"}, timeout=180)
    response.raise_for_status()
    answer = response.json()
    if "remark" in answer:
        raise ValueError(f"Overpass did not finish: {answer['remark']}")
    return answer


def is_year_round_water(tags: dict) -> bool:
    """Open water an animal could use, marked as lasting all year and nowhere contradicted."""
    lasts = [tags[t] for t in ("intermittent", "seasonal") if t in tags]
    return (
        (tags.get("natural") in {"water", "spring", "waterhole"} or tags.get("amenity") == "watering_place" or tags.get("landuse") == "reservoir")
        and bool(lasts)
        and all(value == "no" for value in lasts)
        and tags.get("water") in USABLE_KINDS
        and tags.get("disused", "no") == "no"
        and tags.get("abandoned", "no") == "no"
        and tags.get("access") not in {"private", "no"}
    )


def _shape(element: dict) -> BaseGeometry:
    """An Overpass element's geometry: a point, an area, or the shoreline if it does not close."""
    if element["type"] == "node":
        return Point(element["lon"], element["lat"])
    if element["type"] == "way":
        points = [(p["lon"], p["lat"]) for p in element["geometry"]]
        closed = len(points) > 3 and points[0] == points[-1]
        return shapely.make_valid(Polygon(points)) if closed else LineString(points)

    def lines(role: str) -> list[LineString]:
        ways = [m["geometry"] for m in element["members"] if m["type"] == "way" and (m["role"] or "outer") == role]
        return [LineString([(p["lon"], p["lat"]) for p in way]) for way in ways]

    shore = shapely.union_all(lines("outer"))
    area = shapely.union_all(shapely.get_parts(shapely.polygonize([shore])))
    if area.is_empty:
        return shore
    return area.difference(shapely.union_all(shapely.get_parts(shapely.polygonize(lines("inner")))))


def fetch_osm_water(output_path: Path = OSM_WATER_PATH, url: str = OVERPASS_URL) -> None:
    """
    Download and write the water, replacing any old file only on success.

    Raises:
        ValueError: if nothing usable came back, or the answer was incomplete.
    """
    answer = query_overpass(url)
    usable = [e for e in answer.get("elements", []) if is_year_round_water(e.get("tags", {}))]
    if not usable:
        raise ValueError("OpenStreetMap returned no year-round water")

    water = gpd.GeoDataFrame(
        {
            "osm_id": [f"{e['type']}/{e['id']}" for e in usable],
            "name": [e["tags"].get("name") for e in usable],
            "salty": [e["tags"].get("salt") == "yes" for e in usable],
        },
        geometry=[_shape(e) for e in usable],
        crs="EPSG:4326",
    )
    output_path.parent.mkdir(parents=True, exist_ok=True)
    partial = output_path.with_name(f"{output_path.stem}.partial.gpkg")
    partial.unlink(missing_ok=True)
    water.to_file(partial, driver="GPKG")
    os.replace(partial, output_path)
    source = {
        "dataset": "OpenStreetMap, water tagged intermittent=no or seasonal=no",
        "attribution": "(c) OpenStreetMap contributors, Open Database License, openstreetmap.org/copyright",
        "url": url,
        "osm_timestamp": answer["osm3s"]["timestamp_osm_base"],
        "features": len(water),
        "retrieved": datetime.now(UTC).isoformat(timespec="seconds"),
    }
    output_path.with_suffix(".source.json").write_text(json.dumps(source, indent=2) + "\n", encoding="utf-8")
    print(f"  -> {output_path} ({len(water):,} of {len(answer['elements']):,} features usable)")


if __name__ == "__main__":  # pragma: no cover
    fetch_osm_water()
