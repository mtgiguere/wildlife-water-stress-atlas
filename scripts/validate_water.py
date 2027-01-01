"""
validate_water.py

Checks our year-round water against GPS-collared elephants in Etosha and Kruger: in the
dry season, how often do they come near water on our map, compared with luck? Results
and their limits are in docs/VALIDATION.md.

USAGE:
------
    python scripts/validate_water.py        # needs data/processed/water_scoring.gpkg

INPUTS (public domain, CC0; downloaded on first use to data/raw/tracks/):
-----------------------------------------------------------------------
    Etosha: Getz et al. 2018, doi.org/10.5441/001/1.3nj3qj45
    Kruger: Slotow et al. 2019, doi.org/10.5441/001/1.403h24q5

Prints summary shares only. Do not publish positions or the places animals return to:
that helps poachers.
"""

import hashlib
import os
from pathlib import Path

import geopandas as gpd
import pandas as pd
import requests

from wildlife_water_stress_atlas.analytics.water_visits import chance_visit_share, visit_share
from wildlife_water_stress_atlas.ingest.osm_water import element_areas_km2, element_shape, is_usable_water, lasts_all_year, query_water, year_round_evidence
from wildlife_water_stress_atlas.ingest.water import SCORING_WATER_PATH

_FILES = "https://datarepository.movebank.org/server/api/core/bitstreams"
TRACKS = {  # park: (file, MD5 published by the repository)
    "etosha": (f"{_FILES}/f81ed124-dbe3-4319-9e7b-c41792073785/content", "4e609fd42cf1f9d6092135f3a9a28f15"),
    "kruger": (f"{_FILES}/10240da1-0a99-42bf-a34f-eff15883bbfb/content", "970ea06b9de69f1cc0d9f733d7f7e463"),
}
TRACKS_DIR = Path("data/raw/tracks")
DRY_MONTHS = range(6, 11)  # June to October, in both parks
RADIUS_M = 1_000
MARGIN_DEGREES = 0.1  # room for the 5 km shifts that measure chance


def download(url: str, md5: str, path: Path) -> None:
    """Fetch a file, keeping it only if its checksum is the published one."""
    response = requests.get(url, headers={"User-Agent": "geodata-fetch/1.0"}, timeout=120)
    response.raise_for_status()
    if hashlib.md5(response.content).hexdigest() != md5:
        raise ValueError(f"{url} does not match its published checksum")
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_suffix(".partial")
    partial.write_bytes(response.content)
    os.replace(partial, path)


def dry_season_tracks(path: Path) -> gpd.GeoDataFrame:
    """Dry-season positions from a Movebank file: animal, time, and geometry in metres."""
    table = pd.read_csv(path, usecols=["timestamp", "location-long", "location-lat", "individual-local-identifier"], parse_dates=["timestamp"])
    table = table.rename(columns={"timestamp": "time", "individual-local-identifier": "animal"}).drop_duplicates(["animal", "time"])
    table = table[table["time"].dt.month.isin(DRY_MONTHS)].reset_index(drop=True)
    tracks = gpd.GeoDataFrame(table[["animal", "time"]], geometry=gpd.points_from_xy(table["location-long"], table["location-lat"]), crs="EPSG:4326")
    return tracks.to_crs(tracks.estimate_utm_crs())


def water_readings(water: gpd.GeoDataFrame, elements: list[dict]) -> dict[str, gpd.GeoSeries]:
    """
    What could count as dry-season water: the layer we score, then from strict to everything.

    Args:
        water    : the scoring layer (months_water and source_id columns).
        elements : OpenStreetMap water for the same area (query_water).
    """
    usable = [(e, lasts_all_year(e["tags"]), year_round_evidence(e["tags"], area)) for e, area in zip(elements, element_areas_km2(elements), strict=True) if is_usable_water(e.get("tags", {}))]
    marked = [e for e, lasts, _ in usable if lasts]
    unmarked = [e for e, lasts, _ in usable if lasts is None]
    groups = {
        "marked year-round only": marked,
        "+ small and named": [e for e, _, evidence in usable if evidence],
        "+ all unmarked": marked + unmarked,
        "+ marked as drying up": [e for e, _, _ in usable],
    }
    counted = water[water["months_water"] == 12]
    without_osm = counted.geometry[~counted["source_id"].str.startswith("osm_")]
    readings = {"scoring layer": counted.geometry}
    for name, group in groups.items():
        readings[name] = pd.concat([without_osm, gpd.GeoSeries([element_shape(e) for e in group], crs="EPSG:4326")], ignore_index=True)
    return readings


def compare(tracks: gpd.GeoDataFrame, readings: dict[str, gpd.GeoSeries]) -> pd.DataFrame:
    """Share of 3-day periods with a visit, by chance, and for how many animals we beat chance."""
    rows = []
    for name, shapes in readings.items():
        shapes = shapes.to_crs(tracks.crs)
        visits, chance = visit_share(tracks, shapes, RADIUS_M), chance_visit_share(tracks, shapes, RADIUS_M)
        rows.append({"water": name, "sources": len(shapes), "visits": visits.mean(), "chance": chance.mean(), "animals_better": f"{(visits > chance).sum()}/{len(visits)}"})
    return pd.DataFrame(rows)


def main() -> None:
    for park, (url, md5) in TRACKS.items():
        path = TRACKS_DIR / f"{park}.csv"
        if not path.exists():
            download(url, md5, path)
        tracks = dry_season_tracks(path)
        lon_min, lat_min, lon_max, lat_max = tracks.to_crs(epsg=4326).total_bounds
        box = (lon_min - MARGIN_DEGREES, lat_min - MARGIN_DEGREES, lon_max + MARGIN_DEGREES, lat_max + MARGIN_DEGREES)
        table = compare(tracks, water_readings(gpd.read_file(SCORING_WATER_PATH, bbox=box), query_water(box)["elements"]))
        print(f"\n{park}: {tracks['animal'].nunique()} animals\n{table.round(2).to_string(index=False)}", flush=True)


if __name__ == "__main__":  # pragma: no cover
    main()
