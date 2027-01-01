"""
export_stress_scores.py

Computes water stress scores for all species using PostGIS KNN nearest-neighbor
queries and exports enriched GeoJSON for the Mapbox app.

Gives the same distances as the in-memory GeoPandas path (analytics/overlap.py);
tests/test_postgis.py holds the two together.
After updating, re-run load_postgis.py first: this needs its geography indexes to be fast.

USAGE:
------
    python scripts/export_stress_scores.py          # needs WILDLIFE_ATLAS_DB_URL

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

from pathlib import Path

import geopandas as gpd
import pandas as pd
from sqlalchemy import create_engine

from wildlife_water_stress_atlas.analytics.scoring import classify_stress_level
from wildlife_water_stress_atlas.analytics.stress_engine import score_stressor
from wildlife_water_stress_atlas.analytics.stressors import FeatureProximity
from wildlife_water_stress_atlas.analytics.water_access import get_water_type_weights, usable_water_sql
from wildlife_water_stress_atlas.config.species import SPECIES_CONFIG
from wildlife_water_stress_atlas.ingest.gbif import OCCURRENCE_COLS
from wildlife_water_stress_atlas.utils.database import database_url
from wildlife_water_stress_atlas.utils.generic_threader import GenericThreader


def knn_query(scientific_name: str) -> str:
    """
    SQL returning each occurrence with its best USABLE water source.

    Best is the smallest distance / weight over the types the species can access,
    the same rule as overlap.add_distance_to_water(type_weights=...); an
    integration test holds the two together. Each type is its own literal
    subquery so Postgres can use that type's partial index (load_postgis).
    Casting to geography makes "nearest" mean metres; on geometry it means degrees.
    usable_water_sql also rules out sources below the species' minimums.

    `covered` is the SQL form of overlap.within_layer_extent. LEFT JOIN so an
    empty water table yields uncovered occurrences rather than dropping them.
    """
    table = f"occurrences_{scientific_name.lower().replace(' ', '_')}"
    weights = get_water_type_weights(scientific_name)
    nearest_per_type = "\n        UNION ALL\n".join(
        f"""        (SELECT water_type, geometry, {float(weights[water_type])} AS weight FROM water_sources
         WHERE {condition} ORDER BY o.geometry::geography <-> geometry::geography LIMIT 1)"""
        for water_type, condition in usable_water_sql(scientific_name).items()
    )
    return f"""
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
        w.distance_m
    FROM {table} o
    CROSS JOIN extent
    LEFT JOIN LATERAL (
        SELECT water_type, distance_m
        FROM (
            SELECT water_type, weight, ST_Distance(o.geometry::geography, geometry::geography) AS distance_m
            FROM (
{nearest_per_type}
            ) nearest
        ) measured
        ORDER BY distance_m / weight
        LIMIT 1
    ) w ON TRUE"""


def score_water(occurrences: gpd.GeoDataFrame, scientific_name: str) -> gpd.GeoDataFrame:
    """
    Score knn_query rows for water stress. Pure computation, no database.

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
    # A covered occurrence can still lack a usable source type: also no measurement.
    covered = out["covered"].astype(bool) & out["distance_m"].notna()
    out["distance_m"] = out["distance_m"].astype(float).where(covered)
    out["water_type"] = out["water_type"].astype(object).where(covered, None)

    scores = [score_stressor(scientific_name, "water", FeatureProximity(d, t) if c else None) for d, t, c in zip(out["distance_m"], out["water_type"], covered, strict=True)]
    out["stress_score"] = pd.Series(scores, index=out.index, dtype=float)
    out["stress_level"] = pd.Series([None if s is None else classify_stress_level(s) for s in scores], index=out.index, dtype=object)
    return out


def compute_stress_scores(engine, scientific_name: str) -> gpd.GeoDataFrame:
    """
    Run KNN nearest-neighbor query for one species and compute stress scores.

    Args:
        engine: SQLAlchemy engine connected to PostGIS
        scientific_name: Species scientific name (must be in SPECIES_CONFIG)

    Returns:
        GeoDataFrame with distance_m, water_type, stress_score and stress_level
        columns (all null where the water layer has no coverage)
    """
    gdf = gpd.read_postgis(knn_query(scientific_name), engine, geom_col="geometry")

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

    # Report every result, then fail if any species did
    failed = []
    for scientific_name, result in zip(SPECIES_CONFIG.keys(), results, strict=False):
        if isinstance(result, Exception):
            print(f"  ERROR — {scientific_name}: {result}")
            failed.append(scientific_name)
        else:
            slug = scientific_name.lower().replace(" ", "_")
            print(f"  → stress_scores_gbif_{slug}.geojson")

    if failed:
        raise RuntimeError(f"Not exported, so their old files are out of date: {', '.join(failed)}")


def main():
    engine = create_engine(database_url())
    export_all_stress_scores(
        engine=engine,
        output_dir=Path("apps/mapbox/data"),
    )


if __name__ == "__main__":  # pragma: no cover
    main()
