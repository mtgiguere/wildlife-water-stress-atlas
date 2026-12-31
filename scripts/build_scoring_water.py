"""
build_scoring_water.py

Builds the water layer that stress is SCORED against: the existing Africa water
layer plus the dense HydroRIVERS network.

The base layer has only 688 rivers. Scored against it alone, hippos and
crocodiles standing in a mapped-elsewhere river read as highly water-stressed.

The base is the FULL layer. water_africa_simplified.gpkg is what the apps draw:
it drops every wetland, floodplain, pan and saline lake and coarsens shapes.

USAGE:
------
    python scripts/build_scoring_water.py
    python scripts/load_postgis.py          # then load it for the POINTS export

OUTPUT:
-------
    data/processed/water_scoring.gpkg (not committed: large, and reproducible)
"""

import os
from pathlib import Path

import geopandas as gpd
import pandas as pd

from wildlife_water_stress_atlas.ingest.water import SCORING_WATER_PATH, HydroRivers

BASE_WATER_PATH = Path("data/processed/water_africa.gpkg")
HYDRORIVERS_PATH = Path("data/raw/water/rivers/HydroRIVERS_v10_af.gdb")


def build_scoring_water(base: gpd.GeoDataFrame, rivers: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    """
    Combine the base water layer with HydroRIVERS. Pure transform, no I/O.

    Args:
        base   : Normalized water features (WaterSource schema).
        rivers : Normalized HydroRIVERS features (HydroRivers.load()).

    Raises:
        ValueError: if either input is empty. Scoring against a layer with a
                    missing source gives plausible but wrong stress.
    """
    for name, layer in (("base", base), ("rivers", rivers)):
        if layer.empty:
            raise ValueError(f"{name} water layer is empty")

    # Both layers number their rivers from river_0.
    rivers = rivers.assign(source_id="hydrorivers_" + rivers["source_id"].astype(str), mechanism=rivers["mechanism"].astype(str))
    return pd.concat([base, rivers], ignore_index=True)


def export_scoring_water(base_path: Path, hydrorivers_path: Path, output_path: Path) -> None:
    """Build the scoring layer and write it, replacing any existing one only on success."""
    rivers = HydroRivers(filepath=str(hydrorivers_path), region="africa").load()
    combined = build_scoring_water(gpd.read_file(base_path), rivers)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    partial = output_path.with_name(f"{output_path.stem}.partial.gpkg")
    partial.unlink(missing_ok=True)
    combined.to_file(partial, driver="GPKG")
    os.replace(partial, output_path)
    print(f"  -> {output_path} ({len(combined):,} features)")


def main() -> None:
    export_scoring_water(BASE_WATER_PATH, HYDRORIVERS_PATH, SCORING_WATER_PATH)


if __name__ == "__main__":  # pragma: no cover
    main()
