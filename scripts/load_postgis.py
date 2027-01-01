"""
load_postgis.py

Loads the scoring water layer and every species' GBIF cache into PostGIS,
REPLACING water_sources and the occurrences_* tables.

USAGE:
------
    python scripts/load_postgis.py          # needs WILDLIFE_ATLAS_DB_URL
"""

from pathlib import Path

import geopandas as gpd
from sqlalchemy import create_engine, text

from wildlife_water_stress_atlas.analytics.water_access import usable_water_sql
from wildlife_water_stress_atlas.config.species import SPECIES_CONFIG
from wildlife_water_stress_atlas.ingest.water import SCORING_WATER_PATH
from wildlife_water_stress_atlas.utils.database import database_url

DATA_DIR = Path("data/processed")


def load_water(engine):
    print("Loading water layer...")
    gdf = gpd.read_file(SCORING_WATER_PATH)
    # One transaction: if the load fails, the existing table survives.
    with engine.begin() as connection:
        gdf.to_postgis("water_sources", connection, if_exists="replace", index=False, chunksize=50_000)
        # export_stress_scores searches one water type at a time. Index the types
        # species can use even when absent, or proving absence scans everything.
        # geography, not geometry: nearest in metres, where geometry means degrees.
        # Species minimums get their own indexes: changing one in a plugin still
        # scores correctly without a reload, just slower.
        conditions = {c for species in SPECIES_CONFIG for c in usable_water_sql(species).values()}
        conditions |= {f"water_type = '{t}'" for t in gdf["water_type"].unique()}
        for condition in sorted(conditions):
            connection.execute(text(f"CREATE INDEX ON water_sources USING GIST ((geometry::geography)) WHERE {condition}"))
        connection.execute(text("ANALYZE water_sources"))
    print(f"Done — {len(gdf)} features loaded")


def load_occurrences(engine):
    for scientific_name, cfg in SPECIES_CONFIG.items():
        print(f"Loading {cfg['common_name']}...")
        gdf = gpd.read_file(DATA_DIR / cfg["gbif_cache_file"])
        table = f"occurrences_{scientific_name.lower().replace(' ', '_')}"
        gdf.to_postgis(table, engine, if_exists="replace", index=False)
        print(f"  Done — {len(gdf)} records")


if __name__ == "__main__":
    engine = create_engine(database_url())
    load_water(engine)
    load_occurrences(engine)
