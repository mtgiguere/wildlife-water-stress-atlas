"""
water_access.py

Species-specific filtering and weighting of water sources.

WHY THIS FILE CHANGED:
----------------------
Previously this module maintained its own copies of species configuration:
    SPECIES_ACCESSIBLE_WATER_TYPES = {"Loxodonta africana": {"river", "lake"}}
    WATER_TYPE_WEIGHTS = {"Loxodonta africana": {"river": 1.0, "lake": 1.0}}

That was a maintenance hazard — adding a new water type (e.g. "pan") meant
editing both this file AND config/species.py. The two could silently drift
out of sync.

Now both functions read directly from SPECIES_CONFIG in config/species.py,
which is the single source of truth for all species configuration. Adding
a new water type to the elephant config there is all that's needed — no
changes required here.

This is also what makes the phantom thirst fix straightforward: once "pan",
"wetland", and "floodplain" are registered in SPECIES_CONFIG and their
source classes exist in water.py, they will automatically flow through
filter_accessible_water() and into the distance calculation.
"""

import geopandas as gpd

from wildlife_water_stress_atlas.config.species import WATER_MINIMUMS, get_stressor_params


def filter_accessible_water(
    water: gpd.GeoDataFrame,
    species: str,
    params: dict | None = None,
) -> gpd.GeoDataFrame:
    """
    Filter water sources to only those accessible to a given species.

    Reads accessible water types directly from the species config registry.
    Adding a new water type to SPECIES_CONFIG is all that's needed to make
    it visible to this filter — no changes required here.

    Also drops sources smaller than the species' optional minimums
    (WATER_MINIMUMS). A source with no value for a measure passes it: a lake has
    no flow, and an unmeasured river is not known to be too small.

    usable_water_sql() is the same rule for PostGIS; keep them in step.

    Args:
        water   : GeoDataFrame with a 'type' column describing each water
                  source type (e.g. "river", "lake", "pan").
        species : Scientific name of the species (must exist in SPECIES_CONFIG).
        params  : Water params to use instead of the species' year-round ones,
                  e.g. get_dry_season_water_params(species).

    Returns:
        Filtered GeoDataFrame containing only accessible water source types.
        Returns an empty GeoDataFrame if no features match — never raises
        on an empty result.

    Raises:
        KeyError: If species is not found in SPECIES_CONFIG.
        ValueError: If the species sets a minimum the layer has no column for.
    """
    # Reads the water stressor's accessible_types from the species' stressors
    # list. Raises KeyError if the species (or its water stressor) is unknown.
    params = params or get_stressor_params(species, "water")
    usable = water["water_type"].isin(params["accessible_types"])

    for param, column in WATER_MINIMUMS.items():
        if param not in params:
            continue
        if column not in water.columns:
            raise ValueError(f"{species} sets {param}, but the water layer has no {column} column. Rebuild it with scripts/build_scoring_water.py")
        size = water[column].astype(float)
        usable &= size.isna() | (size >= params[param])

    return water[usable].copy()


def usable_water_sql(species: str) -> dict[str, str]:
    """
    filter_accessible_water as SQL: one water_sources condition per accessible type.

    load_postgis builds its partial indexes from these exact strings, so the
    planner can match them to knn_query's.

    Returns:
        {water_type: condition}, e.g. {"river": "water_type = 'river' AND ..."}.
    """
    params = get_stressor_params(species, "water")
    minimums = "".join(f" AND ({column} IS NULL OR {column} >= {float(params[param])})" for param, column in WATER_MINIMUMS.items() if param in params)
    return {t: f"water_type = '{t.replace(chr(39), chr(39) * 2)}'{minimums}" for t in params["accessible_types"]}


def get_water_type_weights(species: str) -> dict[str, float]:
    """
    Return species-specific reliability weights for each accessible water type.

    Reads directly from the species config registry. Weights reflect how
    reliably each water type provides accessible water for the species —
    1.0 means fully reliable year-round, lower values indicate seasonal
    or less dependable sources.

    Args:
        species : Scientific name of the species (must exist in SPECIES_CONFIG).

    Returns:
        Dict mapping water type strings to float weights (0.0, 1.0].

    Raises:
        KeyError: If species is not found in SPECIES_CONFIG.
    """
    return get_stressor_params(species, "water")["type_weights"]
