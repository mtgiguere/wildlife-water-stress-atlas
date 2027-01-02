"""
fetch_river_seasonality.py

Downloads the chance that each African river stops flowing for 30+ days a year, from
GIRES v1.0 (Messager et al. 2021, Nature, doi.org/10.1038/s41586-021-03565-5).

GIRES ids are HydroRIVERS ids (HYRIV_ID), so the two join directly. GIRES leaves out
rivers whose average flow is zero. The zip is 1.7 GB for the whole world; only Africa's
table (206 MB) is read from it, and only two columns are kept.

GIRES also has lowest-month flow (dis_m3_pmn). Checked on 26 well-known African rivers,
predprob30 was right for 25 and lowest-month flow for 18: it has the Limpopo and the
Shashe flowing all year.

USAGE:
------
    python scripts/fetch_river_seasonality.py
    python scripts/build_scoring_water.py     # then rebuild the scoring layer

OUTPUT (not committed):
-----------------------
    data/raw/water/rivers/river_seasonality.csv          HYRIV_ID, predprob30
    data/raw/water/rivers/river_seasonality.source.json  where it came from, and when
"""

import io
import json
import os
import shutil
import tempfile
import zipfile
from datetime import UTC, datetime
from pathlib import Path

import pyogrio

from wildlife_water_stress_atlas.utils.remote_file import RemoteFile

GIRES_URL = "https://ndownloader.figshare.com/files/28254582"  # GIRES_v10_shp.zip
MEMBER = "GIRES_v10_shp/GIRES_v10_rivers_af.dbf"
RIVER_SEASONALITY_PATH = Path("data/raw/water/rivers/river_seasonality.csv")
CHUNK_BYTES = 16 * 1024 * 1024


def fetch_river_seasonality(output_path: Path = RIVER_SEASONALITY_PATH, url: str = GIRES_URL) -> None:
    """
    Download the table and write the two columns, replacing any old file only on success.

    Raises:
        ValueError: if a probability is missing or outside 0-1.
    """
    with tempfile.TemporaryDirectory() as tmp:
        table_path = Path(tmp) / "rivers.dbf"
        with zipfile.ZipFile(io.BufferedReader(RemoteFile(url), CHUNK_BYTES)) as z, z.open(MEMBER) as source, open(table_path, "wb") as target:
            shutil.copyfileobj(source, target, CHUNK_BYTES)  # zipfile checks the CRC at the end
        table = pyogrio.read_dataframe(table_path, columns=["HYRIV_ID", "predprob30"], read_geometry=False)[["HYRIV_ID", "predprob30"]]

    if not table["predprob30"].between(0, 1).all():  # False for a missing value too
        raise ValueError("predprob30 has values that are missing or outside 0-1")

    output_path.parent.mkdir(parents=True, exist_ok=True)
    partial = output_path.with_suffix(".partial")
    table.to_csv(partial, index=False)
    os.replace(partial, output_path)
    source_info = {
        "dataset": "GIRES v1.0, Messager et al. 2021, doi.org/10.6084/m9.figshare.14633022",
        "url": url,
        "member": MEMBER,
        "rows": len(table),
        "retrieved": datetime.now(UTC).isoformat(timespec="seconds"),
    }
    output_path.with_suffix(".source.json").write_text(json.dumps(source_info, indent=2) + "\n", encoding="utf-8")
    print(f"  -> {output_path} ({len(table):,} rivers)")


if __name__ == "__main__":  # pragma: no cover
    fetch_river_seasonality()
