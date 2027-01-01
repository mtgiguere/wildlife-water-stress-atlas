"""
test_engine_is_species_agnostic.py

Anything specific to one animal belongs in its file in config/species_plugins/.
These tests fail when an animal's name, icon or data file is written into code.
"""

import ast
import re
from pathlib import Path

import pytest

from wildlife_water_stress_atlas.config.species import SPECIES_CONFIG

ROOT = Path(__file__).parent.parent

# Old elephant-only tools. Nothing in the pipeline or either app runs them.
ELEPHANT_ONLY_SCRIPTS = {"check_count.py", "load_data.py", "plot_elephants.py"}

PYTHON_FILES = sorted(p for folder in ("src", "scripts", "apps") for p in (ROOT / folder).rglob("*.py") if p.name not in ELEPHANT_ONLY_SCRIPTS)

SPECIES_VALUES = {cfg[field].lower() for cfg in SPECIES_CONFIG.values() for field in ("scientific_name", "common_name", "icon_static_path", "gbif_cache_file")}


def _species_values_in(text: str) -> set[str]:
    return {value for value in SPECIES_VALUES if re.search(rf"\b{re.escape(value)}\b", text.lower())}


def _code_strings(source: str) -> list[str]:
    """Every string a Python file uses as a value: comments and docstrings don't count."""
    tree = ast.parse(source)
    prose = {id(node.value) for node in ast.walk(tree) if isinstance(node, ast.Expr)}
    return [node.value for node in ast.walk(tree) if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in prose]


def test_the_scan_sees_code_but_not_prose():
    source = '"""Loxodonta africana"""\n# Panthera leo\nx = "Equus quagga"\n'
    assert _code_strings(source) == ["Equus quagga"]
    assert _species_values_in("equus quagga") == {"equus quagga"}


@pytest.mark.parametrize("path", PYTHON_FILES, ids=lambda p: p.relative_to(ROOT).as_posix())
def test_python_code_names_no_species(path):
    found = {value for text in _code_strings(path.read_text(encoding="utf-8")) for value in _species_values_in(text)}
    assert not found, f"move to config/species_plugins/: {found}"


def test_mapbox_code_names_only_the_opening_species():
    lines = (ROOT / "apps/mapbox/js/app.js").read_text(encoding="utf-8").splitlines()
    found = [line.strip() for line in lines if not line.strip().startswith("//") and _species_values_in(line)]
    assert len(found) == 1 and found[0].startswith("let currentSpecies"), found
