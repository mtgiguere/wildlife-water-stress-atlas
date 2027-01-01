"""
osm_water.py

Reading water features from OpenStreetMap through the Overpass API: the query, which
features are water an animal could use, whether they last all year, and their shapes.
"""

import re

import geopandas as gpd
import requests
import shapely
from shapely.geometry import LineString, Point, Polygon
from shapely.geometry.base import BaseGeometry

OVERPASS_URL = "https://overpass-api.de/api/interpreter"
_KIND_FILTERS = ('["natural"~"^(water|spring|waterhole)$"]', '["amenity"="watering_place"]', '["landuse"="reservoir"]')

# Values of the `water` tag an animal can drink from. None: the mapper did not say.
# Rivers come from HydroRIVERS. A lagoon may be sea water, a basin may be industrial.
USABLE_KINDS = {None, "pond", "lake", "reservoir", "pan", "oxbow", "natural"}


# Small, named waterholes count even when nobody says how long they last: collared
# elephants in Etosha and Kruger use them in the dry season (docs/VALIDATION.md).
# Larger water comes from GLWD, which knows salty lakes from fresh ones.
MAX_NAMED_KM2 = 1.0
# Names that say salt flat, dry lake or riverbed.
_NOT_WATER_NAMES = re.compile(r"sebkh|sabkh|سبخة|\bchott\b|^شط|\bsalt\b|\bsalinas?\b|\bdry\b|^(oued|wadi|وادي)\b|\b(river|stream)$", re.IGNORECASE)


def query_water(bbox: tuple, url: str = OVERPASS_URL, only_countable: bool = False) -> dict:
    """
    Every water feature in the box, with its shape.

    Args:
        bbox           : (lon_min, lat_min, lon_max, lat_max).
        only_countable : only what year_round_evidence could accept. Needed for a
                         whole continent, where everything is far too much.

    Raises:
        requests.HTTPError: if the service refuses.
        ValueError: if it ran out of time or memory, which it reports in an otherwise
                    successful answer holding only part of the data.
    """
    lon_min, lat_min, lon_max, lat_max = bbox
    if only_countable:
        # Named water as nodes and ways only: relations are nearly all big lakes, and huge.
        filters = [("nwr", '["intermittent"="no"]'), ("nwr", '["seasonal"="no"]'), ("nw", '["name"][!"intermittent"][!"seasonal"]')]
    else:
        filters = [("nwr", "")]
    wanted = "".join(f"{types}{kind}{mark};" for kind in _KIND_FILTERS for types, mark in filters)
    query = f"[out:json][timeout:120][bbox:{lat_min},{lon_min},{lat_max},{lon_max}];({wanted});out geom;"

    response = requests.post(url, data={"data": query}, headers={"User-Agent": "geodata-fetch/1.0"}, timeout=180)
    response.raise_for_status()
    answer = response.json()
    if "remark" in answer:
        raise ValueError(f"Overpass did not finish: {answer['remark']}")
    return answer


def is_usable_water(tags: dict) -> bool:
    """Open water an animal could use, whether or not it lasts all year."""
    return (
        (tags.get("natural") in {"water", "spring", "waterhole"} or tags.get("amenity") == "watering_place" or tags.get("landuse") == "reservoir")
        and tags.get("water") in USABLE_KINDS
        and tags.get("disused", "no") == "no"
        and tags.get("abandoned", "no") == "no"
        and tags.get("access") not in {"private", "no"}
    )


def lasts_all_year(tags: dict) -> bool | None:
    """True if marked as lasting all year and nowhere contradicted, False if not, None if it does not say."""
    marks = [tags[t] for t in ("intermittent", "seasonal") if t in tags]
    return all(mark == "no" for mark in marks) if marks else None


def year_round_evidence(tags: dict, area_km2: float) -> str | None:
    """
    Why water counts as lasting all year: "marked" if OpenStreetMap says so, "named" if it
    does not say but is a small waterhole with a name. None if it does not count.

    Springs must be marked: too few were near the tracked elephants to test them.
    """
    if not is_usable_water(tags):
        return None
    lasts = lasts_all_year(tags)
    if lasts is not None:
        return "marked" if lasts else None
    name = tags.get("name", "").strip()
    named = name and not _NOT_WATER_NAMES.search(name) and tags.get("natural") != "spring" and area_km2 <= MAX_NAMED_KM2
    return "named" if named else None


def element_areas_km2(elements: list[dict]) -> list[float]:
    """Each element's area; 0 for a point."""
    return (gpd.GeoSeries([element_shape(e) for e in elements], crs="EPSG:4326").to_crs(epsg=6933).area / 1e6).tolist()


def element_shape(element: dict) -> BaseGeometry:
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
