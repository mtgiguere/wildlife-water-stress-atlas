"""
osm_water.py

Reading water features from OpenStreetMap through the Overpass API: the query, which
features are water an animal could use, whether they last all year, and their shapes.
"""

import requests
import shapely
from shapely.geometry import LineString, Point, Polygon
from shapely.geometry.base import BaseGeometry

OVERPASS_URL = "https://overpass-api.de/api/interpreter"
_KIND_FILTERS = ('["natural"~"^(water|spring|waterhole)$"]', '["amenity"="watering_place"]', '["landuse"="reservoir"]')

# Values of the `water` tag an animal can drink from. None: the mapper did not say.
# Rivers come from HydroRIVERS. A lagoon may be sea water, a basin may be industrial.
USABLE_KINDS = {None, "pond", "lake", "reservoir", "pan", "oxbow", "natural"}


def query_water(bbox: tuple, url: str = OVERPASS_URL, only_marked: bool = False) -> dict:
    """
    Every water feature in the box, with its shape.

    Args:
        bbox        : (lon_min, lat_min, lon_max, lat_max).
        only_marked : only those tagged intermittent=no or seasonal=no. Needed for a
                      whole continent, where everything is far too much.

    Raises:
        requests.HTTPError: if the service refuses.
        ValueError: if it ran out of time or memory, which it reports in an otherwise
                    successful answer holding only part of the data.
    """
    lon_min, lat_min, lon_max, lat_max = bbox
    marks = ('["intermittent"="no"]', '["seasonal"="no"]') if only_marked else ("",)
    wanted = "".join(f"nwr{kind}{mark};" for kind in _KIND_FILTERS for mark in marks)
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
