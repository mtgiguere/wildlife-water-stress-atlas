"""
fetch_osm_water.py

Downloads the waterholes, ponds, reservoirs and springs that OpenStreetMap says hold
water all year, across Africa. Parks such as Etosha and Hwange pump water through the
dry season; no other source we use has it.

Water counts if it is MARKED year-round (intermittent=no or seasonal=no), or if it does
not say but is a small waterhole with a name: collared elephants use those in the dry
season (docs/VALIDATION.md). Wells are left out: many are on farms and in villages.

USAGE:
------
    python scripts/fetch_osm_water.py
    python scripts/build_scoring_water.py     # then rebuild the scoring layer

OUTPUT (not committed):
-----------------------
    data/raw/water/osm/year_round_water.gpkg         osm_id, name, evidence, salty, geometry
    data/raw/water/osm/year_round_water.source.json  where it came from, and when

Data (c) OpenStreetMap contributors, Open Database License: openstreetmap.org/copyright
"""

import json
import os
from datetime import UTC, datetime
from pathlib import Path

import geopandas as gpd

from wildlife_water_stress_atlas.ingest.osm_water import OVERPASS_URL, element_areas_km2, element_shape, query_water, year_round_evidence

OSM_WATER_PATH = Path("data/raw/water/osm/year_round_water.gpkg")
AFRICA_BBOX = (-20, -36, 55, 38)  # lon_min, lat_min, lon_max, lat_max


def fetch_osm_water(output_path: Path = OSM_WATER_PATH, url: str = OVERPASS_URL) -> None:
    """
    Download and write the water, replacing any old file only on success.

    Raises:
        ValueError: if nothing usable came back, or the answer was incomplete.
    """
    answer = query_water(AFRICA_BBOX, url, only_countable=True)
    elements = answer.get("elements", [])
    evidence = [year_round_evidence(e.get("tags", {}), area) for e, area in zip(elements, element_areas_km2(elements), strict=True)]
    usable = [e for e, why in zip(elements, evidence, strict=True) if why]
    if not usable:
        raise ValueError("OpenStreetMap returned no year-round water")

    water = gpd.GeoDataFrame(
        {
            "osm_id": [f"{e['type']}/{e['id']}" for e in usable],
            "name": [e["tags"].get("name") for e in usable],
            "evidence": [why for why in evidence if why],
            "salty": [e["tags"].get("salt") == "yes" for e in usable],
        },
        geometry=[element_shape(e) for e in usable],
        crs="EPSG:4326",
    )
    output_path.parent.mkdir(parents=True, exist_ok=True)
    partial = output_path.with_name(f"{output_path.stem}.partial.gpkg")
    partial.unlink(missing_ok=True)
    water.to_file(partial, driver="GPKG")
    os.replace(partial, output_path)
    source = {
        "dataset": "OpenStreetMap: water tagged year-round, and small named waterholes that do not say",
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
