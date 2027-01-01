"""
fetch_road_data.py

Downloads OSM road data for African countries from Geofabrik and saves
a merged GeoPackage for use by OSMRoads and export_road_threats.py.

USAGE:
------
    python scripts/fetch_road_data.py

Downloads .gpkg.zip files from Geofabrik — plain HTTPS, no API key,
no rate limits, designed for bulk download. Extracts the lines layer
from each, filters to KNOWN_ROAD_CLASSES, and merges into one GPKG.

Re-run to refresh the road network snapshot. If any country fails, the run stops
with an error and the existing files are kept.

NOTE ON HISTORICAL ACCURACY:
-----------------------------
This fetches the current OSM road network snapshot. Road infrastructure
in Africa has changed substantially since 2010 (Chinese BRI investment,
rural paving programs, urban expansion). Occurrence records pre-2015 may
be scored against roads that did not exist at the time of the record.
This is a known limitation — see docs/ for discussion.
"""

import io
import os
import tempfile
import time
import zipfile
from pathlib import Path

import geopandas as gpd
import pandas as pd
import requests

# Only fetch "major" roads — motorway through tertiary, plus their link ramps.
# Tracks and footpaths are ~90%+ of OSM linear volume in Africa yet contribute
# negligible threat under the current nearest-road model (and a zero-weight
# nearest path can even mask a real road). Excluding them keeps the continental
# dataset to <1GB and the export runnable on one machine. track/path remain
# supported in the threat model (KNOWN_ROAD_CLASSES) — they are simply not
# fetched. Revisit if path-level threat (e.g. amphibians) is ever modeled.
MAJOR_HIGHWAY_TAGS = {
    "motorway",
    "motorway_link",
    "trunk",
    "trunk_link",
    "primary",
    "primary_link",
    "secondary",
    "secondary_link",
    "tertiary",
    "tertiary_link",
}

# OSM `place` classes kept for the settlement pressure layer. Mirrors
# MAJOR_HIGHWAY_TAGS: only real settlements (dropping suburb subdivisions,
# localities, farms, islands, admin regions, etc. — see ingest.threats
# OSM_PLACE_MAP for the downstream normalization). national_capital is kept
# and folded into "city" downstream.
SETTLEMENT_PLACE_TAGS = {
    "city",
    "national_capital",
    "town",
    "village",
    "hamlet",
}

GEOFABRIK_BASE = "https://download.geofabrik.de/africa"
FETCH_ATTEMPTS = 3
RETRY_WAIT_S = 20

DEFAULT_OUTPUT_PATH = Path("data/raw/threats/africa_roads.gpkg")
DEFAULT_SETTLEMENTS_OUTPUT_PATH = Path("data/raw/threats/africa_settlements.gpkg")

# Every African country on our map, by Geofabrik slug (about 22 GB in all). One left
# out would read as having no roads, so an integration test checks this list against
# Geofabrik's index. Every one must download, or nothing is written — see
# fetch_all_osm_data.
TARGET_COUNTRIES = [
    "algeria",
    "angola",
    "benin",
    "botswana",
    "burkina-faso",
    "burundi",
    "cameroon",
    "central-african-republic",
    "chad",
    "comores",
    "congo-brazzaville",
    "congo-democratic-republic",
    "djibouti",
    "egypt",
    "equatorial-guinea",
    "eritrea",
    "ethiopia",
    "gabon",
    "ghana",
    "guinea",
    "guinea-bissau",
    "ivory-coast",
    "kenya",
    "lesotho",
    "liberia",
    "libya",
    "madagascar",
    "malawi",
    "mali",
    "mauritania",
    "morocco",
    "mozambique",
    "namibia",
    "niger",
    "nigeria",
    "rwanda",
    "sao-tome-and-principe",
    "senegal-and-gambia",
    "sierra-leone",
    "somalia",
    "south-africa",
    "south-sudan",
    "sudan",
    "swaziland",
    "tanzania",
    "togo",
    "tunisia",
    "uganda",
    "zambia",
    "zimbabwe",
]

# Geofabrik free GPKGs store roads in this layer with an 'fclass' column
# (not 'highway'). NOTE: the layer is 'gis_osm_roads_free' WITHOUT a numeric
# suffix — the '_1' suffix is the shapefile naming convention; the GPKG drops
# it. Verified against the real Africa sub-region downloads.
_ROADS_LAYER = "gis_osm_roads_free"
_PLACES_LAYER = "gis_osm_places_free"
_HIGHWAY_COL = "highway"
_PLACE_COL = "place"
_FCLASS_COL = "fclass"
# Geofabrik's places layer ships a populated 'name' for every settlement. It is
# captured here because it is otherwise unrecoverable without repeating the
# multi-GB continental download. ('population' is also present but unreliable —
# frequently 0 even for towns — so settlement_class remains the tiering signal.)
_NAME_COL = "name"


def get_geofabrik_url(country_slug: str) -> str:
    """Build the Geofabrik download URL for a country's GeoPackage."""
    return f"{GEOFABRIK_BASE}/{country_slug}/{country_slug}-latest-free.gpkg.zip"


def download_gpkg_zip(url: str) -> bytes:
    """
    Download a Geofabrik .gpkg.zip file and return its bytes.

    Streams the download with progress reporting. Raises requests.HTTPError
    on non-2xx responses so callers can handle cleanly.

    Args:
        url: Geofabrik GPKG zip URL.

    Returns:
        Raw zip bytes.

    Raises:
        requests.HTTPError: On HTTP 4xx/5xx responses.
        requests.ConnectionError: On network failure.
    """
    response = requests.get(url, timeout=300, stream=True)
    response.raise_for_status()

    chunks = []
    total = int(response.headers.get("content-length", 0))
    downloaded = 0

    for chunk in response.iter_content(chunk_size=1024 * 1024):
        chunks.append(chunk)
        downloaded += len(chunk)
        if total:
            print(f"\r    {100 * downloaded // total}%", end="", flush=True)

    print()
    return b"".join(chunks)


def _read_layer_from_zip(zip_bytes: bytes, layer: str) -> gpd.GeoDataFrame:
    """
    Read one named layer from a Geofabrik GPKG zip.

    Geofabrik GPKGs contain multiple layers (gis_osm_roads_free,
    gis_osm_places_free, etc.). This unzips to a temp file and reads the
    requested layer in its native CRS.

    Args:
        zip_bytes : Raw bytes of the downloaded .gpkg.zip file.
        layer     : GPKG layer name to read.

    Returns:
        GeoDataFrame with all columns from the layer (native CRS), or an empty
        EPSG:4326 GeoDataFrame if the layer has no rows.

    Raises:
        Exception: If the zip, GPKG, layer or class column cannot be read. An
                   unreadable country must never look like one with no features.
    """
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
        gpkg_names = [n for n in zf.namelist() if n.endswith(".gpkg")]
        if not gpkg_names:
            raise ValueError(f"no .gpkg in the download, only {zf.namelist()}")

        with tempfile.NamedTemporaryFile(suffix=".gpkg", delete=False) as f:
            f.write(zf.read(gpkg_names[0]))
            temp_path = Path(f.name)

    try:
        gdf = gpd.read_file(temp_path, layer=layer)
    finally:
        temp_path.unlink(missing_ok=True)

    if gdf.empty:
        return _empty_gdf()
    if _FCLASS_COL not in gdf.columns:
        raise ValueError(f"layer {layer!r} has no {_FCLASS_COL!r} column, only {list(gdf.columns)}")
    return gdf


def extract_roads_from_zip(zip_bytes: bytes) -> gpd.GeoDataFrame:
    """
    Extract the roads layer from a Geofabrik GPKG zip.

    Reads the gis_osm_roads_free layer and renames its 'fclass' column to
    'highway' so the rest of the pipeline (OSM_HIGHWAY_MAP, fetch_country_osm)
    is transparent to the free vs full GPKG format difference.

    Args:
        zip_bytes: Raw bytes of the downloaded .gpkg.zip file.

    Returns:
        GeoDataFrame with all road columns in EPSG:4326, or an empty
        GeoDataFrame if extraction fails.
    """
    gdf = _read_layer_from_zip(zip_bytes, _ROADS_LAYER)
    if gdf.empty:
        return gdf

    if _FCLASS_COL in gdf.columns and _HIGHWAY_COL not in gdf.columns:
        gdf = gdf.rename(columns={_FCLASS_COL: _HIGHWAY_COL})

    return gdf.to_crs(epsg=4326)


def extract_settlements_from_zip(zip_bytes: bytes) -> gpd.GeoDataFrame:
    """
    Extract the places (settlements) layer from a Geofabrik GPKG zip.

    Reads the gis_osm_places_free layer and renames its 'fclass' column to
    'place' so downstream ingestion (OSM_PLACE_MAP) sees a consistent schema.

    Args:
        zip_bytes: Raw bytes of the downloaded .gpkg.zip file.

    Returns:
        GeoDataFrame with all place columns in EPSG:4326, or an empty
        GeoDataFrame if extraction fails.
    """
    gdf = _read_layer_from_zip(zip_bytes, _PLACES_LAYER)
    if gdf.empty:
        return gdf

    if _FCLASS_COL in gdf.columns and _PLACE_COL not in gdf.columns:
        gdf = gdf.rename(columns={_FCLASS_COL: _PLACE_COL})

    return gdf.to_crs(epsg=4326)


def _empty_gdf() -> gpd.GeoDataFrame:
    return gpd.GeoDataFrame(geometry=gpd.GeoSeries([], crs="EPSG:4326"))


def _filter_major_roads(gdf: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    """Keep only major road classes (MAJOR_HIGHWAY_TAGS); return geometry + highway."""
    if gdf.empty or _HIGHWAY_COL not in gdf.columns:
        return _empty_gdf()
    gdf = gdf[gdf[_HIGHWAY_COL].isin(MAJOR_HIGHWAY_TAGS)].copy()
    if gdf.empty:
        return _empty_gdf()
    return gdf[["geometry", _HIGHWAY_COL]].copy().to_crs(epsg=4326)


def _filter_settlements(gdf: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    """Keep only real settlement classes (SETTLEMENT_PLACE_TAGS); return geometry + place + name."""
    if gdf.empty or _PLACE_COL not in gdf.columns:
        return _empty_gdf()
    gdf = gdf[gdf[_PLACE_COL].isin(SETTLEMENT_PLACE_TAGS)].copy()
    if gdf.empty:
        return _empty_gdf()
    cols = ["geometry", _PLACE_COL]
    if _NAME_COL in gdf.columns:
        cols.append(_NAME_COL)
    return gdf[cols].copy().to_crs(epsg=4326)


def fetch_country_osm(country_slug: str) -> dict:
    """
    Download one country's Geofabrik GPKG ONCE and extract both pressure layers.

    Roads and settlements live in the same GPKG, so a single download yields
    both — avoiding a second continental fetch just for settlements.

    Args:
        country_slug: Geofabrik Africa sub-region slug (e.g. "kenya").

    Returns:
        {"roads": <major roads GDF>, "settlements": <settlements GDF>}, each in
        EPSG:4326, each empty if nothing matched.

    Raises:
        Exception: If the download or extraction fails.
    """
    zip_bytes = download_gpkg_zip(get_geofabrik_url(country_slug))
    return {
        "roads": _filter_major_roads(extract_roads_from_zip(zip_bytes)),
        "settlements": _filter_settlements(extract_settlements_from_zip(zip_bytes)),
    }


def _fetch_country_with_retries(country_slug: str) -> dict:
    """
    fetch_country_osm, retried, and refusing a country with no roads or no settlements.

    Raises:
        RuntimeError: Naming the country, after FETCH_ATTEMPTS failures.
    """
    for attempt in range(1, FETCH_ATTEMPTS + 1):
        try:
            result = fetch_country_osm(country_slug)
            missing = [name for name, layer in result.items() if layer.empty]
            if missing:
                raise ValueError(f"no {' or '.join(missing)} in the download")
            return result
        except Exception as e:
            print(f"  {country_slug}: attempt {attempt} of {FETCH_ATTEMPTS} failed: {e}")
            if attempt == FETCH_ATTEMPTS:
                raise RuntimeError(f"Could not fetch {country_slug}, so nothing was written and the existing files are unchanged: {e}") from e
            time.sleep(RETRY_WAIT_S)


def _write_partial(layers: list, output_path: Path) -> Path:
    """Merge per-country layers into a file beside output_path, ready to replace it."""
    merged = pd.concat(layers, ignore_index=True)
    result = gpd.GeoDataFrame(merged, geometry="geometry", crs="EPSG:4326")

    output_path.parent.mkdir(parents=True, exist_ok=True)
    partial = output_path.with_name(f"{output_path.stem}.partial.gpkg")
    partial.unlink(missing_ok=True)
    result.to_file(partial, driver="GPKG")
    print(f"  -> {output_path} ({len(result):,} features)")
    return partial


def fetch_all_osm_data(
    roads_output_path: Path = DEFAULT_OUTPUT_PATH,
    settlements_output_path: Path = DEFAULT_SETTLEMENTS_OUTPUT_PATH,
    countries: list | None = None,
) -> None:
    """
    Download every target country ONCE and write both pressure layers.

    Each country's GPKG is fetched a single time; roads and settlements are
    extracted from the same download and merged into two output GeoPackages.
    One failed country stops the run with both existing files untouched: a layer
    missing a country would score every animal there as under no threat.

    Args:
        roads_output_path       : Path for the merged roads GeoPackage.
        settlements_output_path : Path for the merged settlements GeoPackage.
        countries               : Geofabrik slugs. Defaults to TARGET_COUNTRIES.

    Raises:
        RuntimeError: If a country cannot be fetched.
    """
    if countries is None:
        countries = TARGET_COUNTRIES

    road_layers = []
    settlement_layers = []

    for slug in countries:
        print(f"  {slug}...", end=" ", flush=True)
        result = _fetch_country_with_retries(slug)
        road_layers.append(result["roads"])
        settlement_layers.append(result["settlements"])
        print(f"-> {len(result['roads']):,} roads, {len(result['settlements']):,} settlements")

    # Write both before replacing either, so the two always come from one download.
    roads_partial = _write_partial(road_layers, roads_output_path)
    settlements_partial = _write_partial(settlement_layers, settlements_output_path)
    os.replace(roads_partial, roads_output_path)
    os.replace(settlements_partial, settlements_output_path)


def main() -> None:
    fetch_all_osm_data(
        roads_output_path=DEFAULT_OUTPUT_PATH,
        settlements_output_path=DEFAULT_SETTLEMENTS_OUTPUT_PATH,
        countries=TARGET_COUNTRIES,
    )


if __name__ == "__main__":  # pragma: no cover
    main()
