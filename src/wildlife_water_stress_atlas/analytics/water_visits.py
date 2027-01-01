"""
water_visits.py

Checks a water map against GPS-tracked animals. An animal that must drink every few days
has to reach water that often; if it never comes near water on the map, the map is
missing some. More water is easier to reach by luck, so always compare with chance.
"""

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely


def visit_share(tracks: gpd.GeoDataFrame, water: gpd.GeoSeries, radius_m: float, period_days: int = 3, min_hours: int = 24) -> pd.Series:
    """
    Share of periods in which each animal came within radius_m of water.

    Args:
        tracks      : one row per position, with animal, time and point geometry.
        water       : water shapes, in the same projection.
        radius_m    : how close counts as a visit.
        period_days : how long the animal is expected to go without drinking.
        min_hours   : periods with positions in fewer hours than this are not judged.

    Returns:
        Share (0-1) per animal. Animals with no period to judge are left out.

    Raises:
        ValueError: if the two are not in one projection measured in metres.
    """
    if tracks.crs != water.crs or tracks.crs is None or not tracks.crs.is_projected:
        raise ValueError("tracks and water must share a projection in metres")

    near = np.zeros(len(tracks), dtype=bool)
    if len(water) and len(tracks):
        near[shapely.STRtree(water.to_numpy()).query(tracks.geometry.to_numpy(), predicate="dwithin", distance=radius_m)[0]] = True

    period = (tracks["time"] - pd.Timestamp(0)).dt.days // period_days
    periods = pd.DataFrame({"animal": tracks["animal"], "period": period, "hour": tracks["time"].dt.floor("h"), "near": near}).groupby(["animal", "period"])
    judged = periods["near"].any()[periods["hour"].nunique() >= min_hours]
    return judged.groupby("animal").mean()


def chance_visit_share(tracks: gpd.GeoDataFrame, water: gpd.GeoSeries, radius_m: float, shift_m: float = 5_000, **kwargs) -> pd.Series:
    """
    visit_share expected by luck: the mean after sliding every track shift_m in eight
    directions. Movement stays realistic, but any link to the real water is broken.
    """
    angles = np.arange(8) * np.pi / 4
    x, y = tracks.geometry.x, tracks.geometry.y  # all at once: GeoSeries.translate moves points one by one
    moved = [tracks.set_geometry(gpd.points_from_xy(x + shift_m * np.cos(a), y + shift_m * np.sin(a), crs=tracks.crs)) for a in angles]
    return pd.concat([visit_share(m, water, radius_m, **kwargs) for m in moved], axis=1).mean(axis=1)
