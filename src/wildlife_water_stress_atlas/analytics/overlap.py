"""
overlap.py

Spatial analytics for species and water relationships.
"""

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely
from pyproj import Geod

_GEOD = Geod(ellps="WGS84")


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


def _nearest(points: gpd.GeoDataFrame, features: gpd.GeoDataFrame, label: str) -> tuple[np.ndarray, np.ndarray]:
    """
    Each point's distance in true metres to its nearest feature, and that feature's label.

    The search runs on a Web Mercator map with a spatial index, which scales to millions
    of features. That map stretches distances by 1 / cos(latitude), 20% at the Cape, so
    the distance itself is then measured on the globe. The choice of nearest is not
    affected in practice: the stretch is the same in every direction around a point.

    Returns:
        (distances, labels), one per point in order. NaN and None if there are no features.
    """
    distances = np.full(len(points), np.nan)
    labels = np.full(len(points), None, dtype=object)
    if len(points) == 0 or len(features) == 0:
        return distances, labels

    starts = points.geometry.to_crs(epsg=3857).to_numpy()
    shapes = features.geometry.to_crs(epsg=3857)
    which_point, which_feature = shapes.sindex.nearest(starts, return_all=False)
    links = gpd.GeoSeries(shapely.shortest_line(starts[which_point], shapes.to_numpy()[which_feature]), crs=3857).to_crs(epsg=4326)
    start, end = (shapely.get_coordinates(shapely.get_point(links.to_numpy(), i)) for i in (0, 1))

    distances[which_point] = _GEOD.inv(start[:, 0], start[:, 1], end[:, 0], end[:, 1])[2]
    labels[which_point] = features[label].to_numpy()[which_feature]
    return distances, labels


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
    """
    occurrences = occurrences.to_crs(epsg=4326)
    if type_weights is not None:
        distances, types = _best_usable_water(occurrences, water, type_weights)
    else:
        # Older water layers predate the water_type column, so its absence is not an error.
        typed = water if "water_type" in water.columns else water.assign(water_type=None)
        distances, types = _nearest(occurrences, typed, "water_type")
    return occurrences.assign(distance_to_water=distances, water_type=types)


def _best_usable_water(occurrences: gpd.GeoDataFrame, water: gpd.GeoDataFrame, type_weights: dict[str, float]) -> tuple[np.ndarray, np.ndarray]:
    """add_distance_to_water's type_weights branch: (distances, types)."""
    best_effective = np.full(len(occurrences), np.inf)
    best_distance = np.full(len(occurrences), np.nan)
    best_type = np.full(len(occurrences), None, dtype=object)

    for water_type, weight in type_weights.items():
        distance, _ = _nearest(occurrences, water[water["water_type"] == water_type], "water_type")
        better = distance / weight < best_effective  # False where there is none (NaN)
        best_effective[better] = distance[better] / weight
        best_distance[better] = distance[better]
        best_type[better] = water_type

    return best_distance, best_type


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
    """
    distances, classes = _nearest(occurrences, roads, "road_class")
    return occurrences.to_crs(epsg=4326).assign(distance_to_road_m=distances, road_class=classes)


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
    """
    distances, classes = _nearest(occurrences, settlements, "settlement_class")
    return occurrences.to_crs(epsg=4326).assign(distance_to_settlement_m=distances, settlement_class=classes)
