"""
fetch_river_gauges.py

Downloads which African rivers were MEASURED to stop flowing, to overrule the predictions
in river_seasonality.csv where a gauge exists. Two sources:

    GIRES v1.0 stations : the gauges GIRES was trained on (Messager et al. 2021).
                          Dry means 30+ days without flow a year.
    GSIM                : other gauges, with monthly flow (Do et al. 2018, Gudmundsson et
                          al. 2018). CC BY-SA 3.0. Dry is defined in river_gauges.runs_dry.

Only Africa's files are read out of the zips (1.7 GB and 0.9 GB).

USAGE:
------
    python scripts/fetch_river_gauges.py      # needs HydroRIVERS
    python scripts/build_scoring_water.py     # then rebuild the scoring layer

OUTPUT (not committed):
-----------------------
    data/raw/water/rivers/river_gauges.csv          HYRIV_ID, runs_dry, years, last_year, gauge, source
    data/raw/water/rivers/river_gauges.source.json  where it came from, and when
"""

import io
import json
import os
import tempfile
import zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path

import geopandas as gpd
import pandas as pd
import pyogrio

from wildlife_water_stress_atlas.ingest.river_gauges import measured_months, place_gauges, runs_dry
from wildlife_water_stress_atlas.utils.remote_file import RemoteFile, read_member

GIRES_URL = "https://ndownloader.figshare.com/files/28254582"  # GIRES_v10_shp.zip
GIRES_STATIONS = "GIRES_v10_shp/GIRES_v10_stations.dbf"
GSIM_CATALOG_URL = "https://store.pangaea.de/Publications/DoH-etal_2018/GSIM_metadata.zip"
GSIM_CATALOG = "GSIM_metadata/GSIM_catalog/GSIM_metadata.csv"
GSIM_MONTHLY_URL = "https://store.pangaea.de/Publications/GudmundssonL-etal_2018/GSIM_indices.zip"
HYDRORIVERS_PATH = Path("data/raw/water/rivers/HydroRIVERS_v10_af.gdb")
RIVER_GAUGES_PATH = Path("data/raw/water/rivers/river_gauges.csv")
AFRICA_BBOX = (-20, -36, 55, 38)
MIN_CATCHMENT_KM2 = 20  # skips the many tiny streams, and the handful of gauges on them
GIRES_DRY_DAYS = 30
BUFFER_BYTES = 4 * 1024 * 1024
DOWNLOADS_AT_ONCE = 8


def _open_zip(url: str) -> zipfile.ZipFile:
    return zipfile.ZipFile(io.BufferedReader(RemoteFile(url), BUFFER_BYTES))


def _gires_gauges(url: str) -> pd.DataFrame:
    """Every GIRES gauge in the world; HYRIV_ID says which are African."""
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "stations.dbf"
        path.write_bytes(_open_zip(url).read(GIRES_STATIONS))
        stations = pyogrio.read_dataframe(path, read_geometry=False)
    if stations["mDur"].isna().any():
        raise ValueError("GIRES stations have no measured dry days (mDur)")
    return pd.DataFrame(
        {
            "HYRIV_ID": stations["HYRIV_ID"].astype("int64"),
            "runs_dry": stations["mDur"] >= GIRES_DRY_DAYS,
            "years": stations["totalyrin"].astype("Int64"),
            "last_year": stations["lastyrin"].astype("Int64"),
            "gauge": stations["gsim_no"].fillna(stations["GRDC_NO"]).astype(str),
            "source": "GIRES",
        }
    )


def _gsim_gauges(catalog_url: str, monthly_url: str, rivers: gpd.GeoDataFrame) -> pd.DataFrame:
    """GSIM's African gauges that sit on a river we have and were measured for long enough."""
    catalog = pd.read_csv(io.BytesIO(_open_zip(catalog_url).read(GSIM_CATALOG)), low_memory=False).set_index("gsim.no")
    west, south, east, north = AFRICA_BBOX
    catalog = catalog[catalog["longitude"].between(west, east) & catalog["latitude"].between(south, north)]
    points = gpd.GeoDataFrame(catalog[["area"]], geometry=gpd.points_from_xy(catalog["longitude"], catalog["latitude"]), crs="EPSG:4326")
    placed = place_gauges(points, rivers)

    members = {Path(m.filename).stem: m for m in _open_zip(monthly_url).infolist() if "/monthly/" in m.filename and m.filename.endswith(".mon")}
    found = [gauge for gauge in placed.index if gauge in members]
    if not found:
        raise ValueError(f"{monthly_url} has no monthly files for the gauges in the catalogue")

    def read(gauge: str) -> dict | None:
        text = read_member(monthly_url, members[gauge]).replace(b"\t", b"")  # columns are split by a comma and a tab
        monthly = pd.read_csv(io.BytesIO(text), comment="#")
        dry = runs_dry(monthly)
        if dry is None:
            return None
        years = measured_months(monthly)["year"]
        return {"HYRIV_ID": placed[gauge], "runs_dry": dry, "years": years.nunique(), "last_year": years.max(), "gauge": gauge, "source": "GSIM"}

    with ThreadPoolExecutor(DOWNLOADS_AT_ONCE) as pool:
        return pd.DataFrame([row for row in pool.map(read, found) if row])


def fetch_river_gauges(
    output_path: Path = RIVER_GAUGES_PATH,
    hydrorivers_path: Path = HYDRORIVERS_PATH,
    gires_url: str = GIRES_URL,
    catalog_url: str = GSIM_CATALOG_URL,
    monthly_url: str = GSIM_MONTHLY_URL,
) -> None:
    """
    Write one verdict per gauged river, replacing any old file only on success. Where a river
    has several gauges, GIRES wins (it counts dry days), then the longest record.
    """
    rivers = pyogrio.read_dataframe(hydrorivers_path, columns=["HYRIV_ID", "UPLAND_SKM"], where=f"UPLAND_SKM >= {MIN_CATCHMENT_KM2}", use_arrow=True)
    gires = _gires_gauges(gires_url)
    gires = gires[gires["HYRIV_ID"].isin(rivers["HYRIV_ID"])]
    gauges = pd.concat([gires, _gsim_gauges(catalog_url, monthly_url, rivers)], ignore_index=True)
    gauges = gauges.sort_values(["source", "years"], ascending=[True, False], kind="stable").drop_duplicates("HYRIV_ID").sort_values("HYRIV_ID")

    output_path.parent.mkdir(parents=True, exist_ok=True)
    partial = output_path.with_suffix(".partial")
    gauges.to_csv(partial, index=False)
    os.replace(partial, output_path)
    source_info = {
        "datasets": ["GIRES v1.0 stations, Messager et al. 2021", "GSIM, Do et al. 2018 and Gudmundsson et al. 2018, CC BY-SA 3.0"],
        "gires_url": gires_url,
        "catalog_url": catalog_url,
        "monthly_url": monthly_url,
        "rows": len(gauges),
        "retrieved": datetime.now(UTC).isoformat(timespec="seconds"),
    }
    output_path.with_suffix(".source.json").write_text(json.dumps(source_info, indent=2) + "\n", encoding="utf-8")
    print(f"  -> {output_path} ({len(gauges):,} gauged rivers, {gauges['runs_dry'].sum():,} run dry)")


if __name__ == "__main__":  # pragma: no cover
    fetch_river_gauges()
