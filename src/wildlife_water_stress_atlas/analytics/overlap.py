"""
overlap.py

Spatial analytics for species and water relationships.
"""

import geopandas as gpd
import numpy as np
import pandas as pd


def within_layer_extent(points: gpd.GeoDataFrame, layer: gpd.GeoDataFrame) -> pd.Series:
    """
    Which points fall inside the area a layer actually describes.

    Distance-to-nearest-feature always returns a number, so a point the layer
    does not cover still gets one — measured to whatever lies at the edge of
    the data. That number says where the dataset stops, not where the feature
    is, and feeding it to a scorer manufactures stress: occurrences outside
    Africa scored 0.660 mean aggregate against Africa-only hydrography purely
    because the nearest mapped river was thousands of km away.

    Coverage is the layer's bounding box (inclusive). Deliberately coarse — it
    cannot see holes *within* the box — but it is honest about the failure mode
    that actually bites: whole regions absent from a layer, like the settlements
    subset that covers only eastern/southern Africa. An empty layer covers
    nothing, so a file that failed to load cannot certify universal zero stress.

    Returns:
        Boolean Series aligned to `points.index`.
    """
    if len(points) == 0:
        return pd.Series([], dtype=bool, index=points.index)

    if len(layer) == 0:
        return pd.Series(False, index=points.index)

    min_x, min_y, max_x, max_y = layer.total_bounds
    x = points.geometry.x
    y = points.geometry.y
    return (x >= min_x) & (x <= max_x) & (y >= min_y) & (y <= max_y)


def add_distance_to_water(
    occurrences: gpd.GeoDataFrame,
    water: gpd.GeoDataFrame,
    type_weights: dict[str, float] | None = None,
) -> gpd.GeoDataFrame:
    """
    Add distance-to-water values for each occurrence point.

    Without type_weights this is the nearest source of any type. With them it is
    the best USABLE source: types missing from type_weights are ignored (the
    species cannot use them), and the rest compete on distance / weight, the
    effective distance ResourceStressor scores. Taking the raw nearest instead
    would let a nearby poor source mask a good one, so mapping more water could
    raise stress.

    Args:
        occurrences: GeoDataFrame of species occurrence points (any species).
        water: GeoDataFrame of water source geometries (any type — rivers,
               lakes, pans, wetlands, floodplains, etc.). The caller is
               responsible for passing all relevant water types combined,
               typically via combine_water_layers() from ingest/water.py.
               Needs a water_type column when type_weights is given.
        type_weights: {accessible water type: weight in (0, 1]}.

    Returns:
        GeoDataFrame with distance_to_water (meters, the real distance rather
        than the effective one) and water_type columns, EPSG:4326. Both are null
        if the layer holds no usable type.

    Note:
        Distance is computed in EPSG:3857 (Web Mercator) for metric accuracy,
        then the result is re-projected back to EPSG:4326 for consistency
        with the rest of the pipeline.

        Uses gpd.sjoin_nearest (STRtree spatial index) — ~O(points · log water)
        rather than the O(points · water) of a per-point brute-force scan. Same
        result as before, but it scales to dense hydrography (e.g. a full
        HydroRIVERS network) without exploding, mirroring add_distance_to_road.
    """
    occurrences_projected = occurrences.to_crs(epsg=3857)
    water_projected = water.to_crs(epsg=3857)

    if type_weights is not None:
        return _add_best_usable_water(occurrences_projected, water_projected, type_weights).to_crs(epsg=4326)

    # Carry the nearest source's type through, exactly as add_distance_to_road
    # carries road_class. Every species config sets expert `type_weights` over
    # water types (an elephant's pan is 0.4 against a river's 1.0); discarding
    # the type here is what made an ephemeral pan score like a permanent lake.
    # Older water layers predate the column, so its absence is not an error.
    if "water_type" in water_projected.columns:
        right = water_projected[["water_type", "geometry"]]
    else:
        right = water_projected[["geometry"]].assign(water_type=None)

    joined = gpd.sjoin_nearest(
        occurrences_projected,
        right,
        how="left",
        distance_col="distance_to_water",
    )

    # Equidistant water features produce duplicate rows for one occurrence — keep
    # the first match per original occurrence so the row count is preserved.
    joined = joined[~joined.index.duplicated(keep="first")]
    joined = joined.drop(columns="index_right", errors="ignore")
    if "distance_to_water" not in joined.columns:  # empty occurrences → no join rows
        joined["distance_to_water"] = []

    return joined.to_crs(epsg=4326)


def _add_best_usable_water(occurrences: gpd.GeoDataFrame, water: gpd.GeoDataFrame, type_weights: dict[str, float]) -> gpd.GeoDataFrame:
    """add_distance_to_water's type_weights branch; inputs already projected to meters."""
    points = occurrences[["geometry"]].reset_index(drop=True)
    best_effective = np.full(len(points), np.inf)
    best_distance = np.full(len(points), np.nan)
    best_type = np.full(len(points), None, dtype=object)

    for water_type, weight in type_weights.items():
        sources = water.loc[water["water_type"] == water_type, ["geometry"]]
        if sources.empty or points.empty:
            continue
        joined = gpd.sjoin_nearest(points, sources, how="left", distance_col="distance")
        distance = joined.loc[~joined.index.duplicated(keep="first"), "distance"].to_numpy()  # ties repeat a point
        better = distance / weight < best_effective
        best_effective[better] = distance[better] / weight
        best_distance[better] = distance[better]
        best_type[better] = water_type

    return occurrences.assign(distance_to_water=best_distance, water_type=best_type)


def add_distance_to_road(
    occurrences: gpd.GeoDataFrame,
    roads: gpd.GeoDataFrame,
) -> gpd.GeoDataFrame:
    """
    Add distance-to-nearest-road values and the nearest road's class.

    Args:
        occurrences: GeoDataFrame of species occurrence points (any species).
        roads: Normalized roads GeoDataFrame as produced by OSMRoads.load() —
               must carry a 'road_class' column.

    Returns:
        GeoDataFrame with two added columns:
            distance_to_road_m : meters to the nearest road
            road_class         : the class of that nearest road

    Note:
        Distance is computed in EPSG:3857 (Web Mercator) for metric accuracy,
        then the result is re-projected back to EPSG:4326 for consistency
        with the rest of the pipeline — mirrors add_distance_to_water().
    """
    occurrences_projected = occurrences.to_crs(epsg=3857)
    roads_projected = roads.to_crs(epsg=3857)

    # sjoin_nearest uses a spatial index (STRtree), so this is
    # ~O(points · log roads) rather than the O(points · roads) of a
    # per-point brute-force scan — essential for continental road networks.
    joined = gpd.sjoin_nearest(
        occurrences_projected,
        roads_projected[["road_class", "geometry"]],
        how="left",
        distance_col="distance_to_road_m",
    )

    # Equidistant roads produce duplicate rows for one occurrence — keep the
    # first match per original occurrence so the row count is preserved.
    joined = joined[~joined.index.duplicated(keep="first")]
    joined = joined.drop(columns="index_right", errors="ignore")

    return joined.to_crs(epsg=4326)


def add_distance_to_settlement(
    occurrences: gpd.GeoDataFrame,
    settlements: gpd.GeoDataFrame,
) -> gpd.GeoDataFrame:
    """
    Add distance-to-nearest-settlement values and the nearest settlement's class.

    Mirrors add_distance_to_road for the settlement human-pressure layer.

    Args:
        occurrences: GeoDataFrame of species occurrence points (any species).
        settlements: Normalized settlements GeoDataFrame as produced by
                     OSMSettlements.load() — must carry a 'settlement_class' column.

    Returns:
        GeoDataFrame with two added columns:
            distance_to_settlement_m : meters to the nearest settlement
            settlement_class         : the class of that nearest settlement

    Note:
        Distance is computed in EPSG:3857 (Web Mercator) for metric accuracy,
        then re-projected back to EPSG:4326 — mirrors add_distance_to_road().
    """
    occurrences_projected = occurrences.to_crs(epsg=3857)
    settlements_projected = settlements.to_crs(epsg=3857)

    joined = gpd.sjoin_nearest(
        occurrences_projected,
        settlements_projected[["settlement_class", "geometry"]],
        how="left",
        distance_col="distance_to_settlement_m",
    )

    # Equidistant settlements produce duplicate rows for one occurrence — keep
    # the first match per original occurrence so the row count is preserved.
    joined = joined[~joined.index.duplicated(keep="first")]
    joined = joined.drop(columns="index_right", errors="ignore")

    return joined.to_crs(epsg=4326)
