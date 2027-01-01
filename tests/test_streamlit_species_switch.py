"""
test_streamlit_species_switch.py

Runs the real Streamlit page and switches species. Only the two data loaders are
replaced. It runs in its own process because other tests put a mock in
sys.modules["streamlit"].
"""

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).parent.parent

DRIVER = """
import sys
sys.path.insert(0, ".")
import geopandas as gpd
from shapely.geometry import Point
from streamlit.testing.v1 import AppTest
import apps.streamlit.components.cache as cache
from wildlife_water_stress_atlas.config.species import SPECIES_CONFIG

# Each species gets its own number of records, so the page shows whose data it used.
RECORDS = {species: n for n, species in enumerate(SPECIES_CONFIG, start=1)}

def load(species, year=None, **_):
    n = RECORDS[species]
    return gpd.GeoDataFrame({"year": [2019] + [2020] * n}, geometry=[Point(0, 0)] * (n + 1), crs="EPSG:4326")

cache.load_gbif_data = load
cache.load_water_layer_simplified = lambda: gpd.GeoDataFrame({"water_type": []}, geometry=[], crs="EPSG:4326")

def check(at):
    assert not at.exception, at.exception
    shown = at.sidebar.selectbox[0].value
    total = next(m.value for m in at.metric if m.label == "Total Records in Dataset")
    assert total == str(RECORDS[shown] + 1), f"{shown} is selected but the total is {total}"
    return shown

at = AppTest.from_file("apps/streamlit/streamlit_app.py", default_timeout=60).run()
opening = check(at)
for species in [s for s in SPECIES_CONFIG if s != opening][:2]:
    at.sidebar.selectbox[0].set_value(species).run()
    assert check(at) == species
"""


def test_the_page_shows_the_selected_species_data():
    result = subprocess.run([sys.executable, "-c", DRIVER], cwd=ROOT, capture_output=True, text=True, encoding="utf-8", timeout=110)
    assert result.returncode == 0, result.stderr[-1500:]
