"""
export_stress_scores.py

Computes water stress scores for all species using PostGIS KNN nearest-neighbor
queries and exports enriched GeoJSON for the Mapbox app.

Replaces the slow in-memory GeoPandas nearest-neighbor approach with
PostGIS GIST-indexed spatial queries — 21,900 elephants in ~2.5 seconds
vs potentially hours with the old approach.

USAGE:
------
    python scripts/export_stress_scores.py

OUTPUT:
-------
    apps/mapbox/data/stress_scores_gbif_{species}.geojson
    Format: GeoJSON FeatureCollection with stress_score (0-1) and
            stress_level (low/moderate/high) properties per occurrence.
            Both, plus distance_m and water_type, are null where the
            occurrence lies outside the water layer's extent (no data).

ARCHITECTURE NOTE:
------------------
This script is part of the static pre-computation pipeline.
Stress scores are computed once and baked into GeoJSON — the frontend
reads pre-computed fields directly. No runtime database queries.
When GBIF data updates, re-run this script.

TODO Phase 2: Wrap in GitHub Actions cron job for automated updates.
"""

import os
from pathlib import Path

import geopandas as gpd
import pandas as pd
from sqlalchemy import create_engine

from wildlife_water_stress_atlas.analytics.scoring import classify_stress_level
from wildlife_water_stress_atlas.analytics.stress_engine import score_stressor
from wildlife_water_stress_atlas.analytics.stressors import FeatureProximity
from wildlife_water_stress_atlas.config.species import SPECIES_CONFIG
from wildlife_water_stress_atlas.ingest.gbif import OCCURRENCE_COLS
from wildlife_water_stress_atlas.utils.generic_threader import GenericThreader

DB_URL = os.environ.get(
    "WILDLIFE_ATLAS_DB_URL",
    "postgresql+psycopg2://postgres:atlas123@127.0.0.1:5433/wildlife_atlas",
)

# `covered` is the SQL form of overlap.within_layer_extent (an integration test
# holds the two together). LEFT JOIN so an empty water table yields uncovered
# occurrences rather than silently dropping every row.
KNN_QUERY = """
    WITH extent AS (
        SELECT ST_SetSRID(ST_Extent(geometry)::geometry, 4326) AS box
        FROM water_sources
    )
    SELECT
        o.species,
        o.year,
        o.month,
        o.geometry,
        w.water_type,
        COALESCE(ST_Intersects(o.geometry, extent.box), FALSE) AS covered,
        ST_Distance(
            o.geometry::geography,
            w.geometry::geography
        ) AS distance_m
    FROM {table} o
    CROSS JOIN extent
    LEFT JOIN LATERAL (
        SELECT geometry, water_type
        FROM water_sources
        ORDER BY o.geometry <-> geometry
        LIMIT 1
    ) w ON TRUE
"""


def score_water(occurrences: gpd.GeoDataFrame, scientific_name: str) -> gpd.GeoDataFrame:
    """
    Score KNN_QUERY rows for water stress. Pure computation, no database.

    Water is a RESOURCE, so an occurrence outside the water layer must not be
    scored: the distance to wherever the data stops would read as maximum
    scarcity. Those rows get null distance, type, score and level instead.

    Args:
        occurrences: Rows with distance_m, water_type and covered columns
        scientific_name: Species scientific name (must be in SPECIES_CONFIG)

    Returns:
        Copy of occurrences with stress_score and stress_level columns added
    """
    out = occurrences.copy()
    covered = out["covered"].astype(bool)
    out["distance_m"] = out["distance_m"].astype(float).where(covered)
    out["water_type"] = out["water_type"].astype(object).where(covered, None)

    scores = [score_stressor(scientific_name, "water", FeatureProximity(d, t) if c else None) for d, t, c in zip(out["distance_m"], out["water_type"], covered, strict=True)]
    out["stress_score"] = pd.Series(scores, index=out.index, dtype=float)
    out["stress_level"] = pd.Series([None if s is None else classify_stress_level(s) for s in scores], index=out.index, dtype=object)
    return out


def compute_stress_scores(engine, scientific_name: str) -> gpd.GeoDataFrame:
    """
    Run KNN nearest-neighbor query for one species and compute stress scores.

    Uses PostGIS GIST index for fast spatial lookup — orders of magnitude
    faster than in-memory GeoPandas nearest-neighbor.

    Args:
        engine: SQLAlchemy engine connected to PostGIS
        scientific_name: Species scientific name (must be in SPECIES_CONFIG)

    Returns:
        GeoDataFrame with distance_m, water_type, stress_score and stress_level
        columns (all null where the water layer has no coverage)
    """
    table = f"occurrences_{scientific_name.lower().replace(' ', '_')}"
    query = KNN_QUERY.format(table=table)

    gdf = gpd.read_postgis(query, engine, geom_col="geometry")

    return score_water(gdf, scientific_name)


def export_stress_scores(engine, scientific_name: str, output_path: Path) -> None:
    """
    Compute stress scores for one species and write enriched GeoJSON.

    Args:
        engine: SQLAlchemy engine connected to PostGIS
        scientific_name: Species scientific name
        output_path: Path to write the output GeoJSON file
    """
    output_path.parent.mkdir(parents=True, exist_ok=True)

    gdf = compute_stress_scores(engine, scientific_name)

    cols = [c for c in [*OCCURRENCE_COLS, "distance_m", "water_type", "stress_score", "stress_level"] if c in gdf.columns]
    gdf[cols + ["geometry"]].to_file(output_path, driver="GeoJSON")


def export_all_stress_scores(engine, output_dir: Path) -> None:
    """
    Compute and export stress scores for all species in SPECIES_CONFIG.
    Uses GenericThreader to fan out PostGIS queries in parallel —
    all 11 species run simultaneously since queries are I/O-bound.

    Args:
        engine: SQLAlchemy engine connected to PostGIS
        output_dir: Directory to write output GeoJSON files
    """
    # Build one job per species — (function, args, kwargs)
    jobs = []
    for scientific_name in SPECIES_CONFIG:
        slug = scientific_name.lower().replace(" ", "_")
        output_path = output_dir / f"stress_scores_gbif_{slug}.geojson"
        jobs.append((export_stress_scores, [engine, scientific_name, output_path], {}))

    # Fire all species queries in parallel — PostGIS handles concurrent connections
    threader = GenericThreader(jobs)
    results = threader.run()

    # Report results — surface any per-species errors without failing the whole run
    for scientific_name, result in zip(SPECIES_CONFIG.keys(), results, strict=False):
        if isinstance(result, Exception):
            print(f"  ERROR — {scientific_name}: {result}")
        else:
            slug = scientific_name.lower().replace(" ", "_")
            print(f"  → stress_scores_gbif_{slug}.geojson")


def main():
    engine = create_engine(DB_URL)
    export_all_stress_scores(
        engine=engine,
        output_dir=Path("apps/mapbox/data"),
    )


if __name__ == "__main__":  # pragma: no cover
    main()
