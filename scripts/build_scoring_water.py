"""
build_scoring_water.py

Builds the water layer that stress is SCORED against: the existing Africa water
layer plus the dense HydroRIVERS network, GLWD's lakes and reservoirs, and OpenStreetMap's year-round waterholes, with the
size measures species plugins can set minimums on (flow_m3s, area_km2).

The base layer has only 688 rivers. Scored against it alone, hippos and
crocodiles standing in a mapped-elsewhere river read as highly water-stressed.

The base is the FULL layer. water_africa_simplified.gpkg is what the apps draw:
it drops every wetland, floodplain, pan and saline lake and coarsens shapes.
The base cache has no freshwater lakes; river lines drawn through them hid that.

scripts/fetch_river_seasonality.py predicts which rivers run dry each year;
scripts/fetch_river_gauges.py overrules it where flow was measured.

USAGE:
------
    python scripts/fetch_river_seasonality.py   # once
    python scripts/fetch_river_gauges.py        # once
    python scripts/fetch_osm_water.py
    python scripts/build_scoring_water.py
    python scripts/load_postgis.py          # then load it for the POINTS export

OUTPUT:
-------
    data/processed/water_scoring.gpkg (not committed: large, and reproducible)
"""

import os
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd

from wildlife_water_stress_atlas.ingest.water import SCORING_WATER_PATH, GLWDWetlands, HydroRivers, OSMYearRoundWater

BASE_WATER_PATH = Path("data/processed/water_africa.gpkg")
HYDRORIVERS_PATH = Path("data/raw/water/rivers/HydroRIVERS_v10_af.gdb")
RIVER_SEASONALITY_PATH = Path("data/raw/water/rivers/river_seasonality.csv")
RIVER_GAUGES_PATH = Path("data/raw/water/rivers/river_gauges.csv")
OSM_WATER_PATH = Path("data/raw/water/osm/year_round_water.gpkg")
GLWD_PATH = Path("data/raw/water/glwd/GLWD_v2_0_main_class.tif")
LAKE_CLASSES = {1, 3}  # freshwater lake, reservoir

# Same box the cached base layer was clipped to (lon_min, lat_min, lon_max, lat_max).
AFRICA_BBOX = (-20, -40, 55, 40)


def _area_km2(layer: gpd.GeoDataFrame) -> pd.Series:
    """Area of each polygon; null for lines. Touching wetland classes are separate polygons."""
    polygons = layer.geometry[layer.geom_type.isin(["Polygon", "MultiPolygon"])]
    return (polygons.to_crs(epsg=6933).area / 1e6).reindex(layer.index)  # equal-area projection


def build_scoring_water(base: gpd.GeoDataFrame, rivers: gpd.GeoDataFrame, lakes: gpd.GeoDataFrame, waterholes: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    """
    Combine the base water layer with HydroRIVERS, the lakes and the waterholes. Pure transform, no I/O.

    Args:
        base       : Normalized water features (WaterSource schema).
        rivers     : Normalized HydroRIVERS features (HydroRivers.load()). Replaces any rivers in base.
        lakes      : Normalized GLWD lakes and reservoirs. Replaces any lakes in base.
        waterholes : Normalized OpenStreetMap year-round water (OSMYearRoundWater.load()).

    Raises:
        ValueError: if any input is empty. Scoring against a layer with a
                    missing source gives plausible but wrong stress.
    """
    for name, layer in (("base", base), ("rivers", rivers), ("lakes", lakes), ("waterholes", waterholes)):
        if layer.empty:
            raise ValueError(f"{name} water layer is empty")

    rivers = rivers.assign(source_id="hydrorivers_" + rivers["source_id"].astype(str), mechanism=rivers["mechanism"].astype(str))
    lakes = lakes.assign(source_id="glwd_" + lakes["source_id"].astype(str), mechanism=lakes["mechanism"].astype(str))

    waterholes = waterholes.assign(source_id="osm_" + waterholes["source_id"].astype(str), mechanism=waterholes["mechanism"].astype(str))

    # The base's own rivers (Natural Earth) all say year-round and would hide HydroRIVERS' seasonal ones.
    base = base[~base["water_type"].isin(["lake", "river"])].copy()
    # Bases cached before the salt_pan type call both kinds "pan"; only salt pans are seasonal.
    base.loc[(base["water_type"] == "pan") & (base["permanence"] == "seasonal"), "water_type"] = "salt_pan"

    combined = pd.concat([base, rivers, lakes, waterholes], ignore_index=True)
    combined["flow_m3s"] = combined["flow_m3s"].astype(float) if "flow_m3s" in combined else np.nan
    combined["area_km2"] = _area_km2(combined)
    return combined


def export_scoring_water(base_path: Path, hydrorivers_path: Path, seasonality_path: Path, gauges_path: Path, glwd_path: Path, osm_path: Path, output_path: Path) -> None:
    """Build the scoring layer and write it, replacing any existing one only on success."""
    lakes = GLWDWetlands(filepath=str(glwd_path), bbox=AFRICA_BBOX, region="africa", water_classes=LAKE_CLASSES).load()
    rivers = HydroRivers(filepath=str(hydrorivers_path), region="africa", seasonality_path=str(seasonality_path), gauges_path=str(gauges_path)).load()
    waterholes = OSMYearRoundWater(filepath=str(osm_path), region="africa").load()
    combined = build_scoring_water(gpd.read_file(base_path), rivers, lakes, waterholes)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    partial = output_path.with_name(f"{output_path.stem}.partial.gpkg")
    partial.unlink(missing_ok=True)
    combined.to_file(partial, driver="GPKG")
    os.replace(partial, output_path)
    print(f"  -> {output_path} ({len(combined):,} features)")


def main() -> None:
    export_scoring_water(BASE_WATER_PATH, HYDRORIVERS_PATH, RIVER_SEASONALITY_PATH, RIVER_GAUGES_PATH, GLWD_PATH, OSM_WATER_PATH, SCORING_WATER_PATH)


if __name__ == "__main__":  # pragma: no cover
    main()
