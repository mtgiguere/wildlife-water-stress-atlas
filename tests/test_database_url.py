"""
test_database_url.py

Tests for utils/database.py and the rule that no database password is committed.
"""

import re
import subprocess

import pytest

from wildlife_water_stress_atlas.utils.database import database_url


def test_database_url_comes_from_the_environment(monkeypatch):
    monkeypatch.setenv("WILDLIFE_ATLAS_DB_URL", "postgresql+psycopg2://someone@example/atlas")
    assert database_url() == "postgresql+psycopg2://someone@example/atlas"


@pytest.mark.parametrize("value", [None, ""])
def test_missing_database_url_says_what_to_set(monkeypatch, value):
    monkeypatch.delenv("WILDLIFE_ATLAS_DB_URL", raising=False)
    if value is not None:
        monkeypatch.setenv("WILDLIFE_ATLAS_DB_URL", value)
    with pytest.raises(RuntimeError, match="WILDLIFE_ATLAS_DB_URL"):
        database_url()


def test_no_python_file_contains_a_database_password():
    """This repo is public, and one was committed in two scripts."""
    files = subprocess.run(["git", "ls-files", "*.py"], capture_output=True, text=True, check=True).stdout.split()
    assert files
    found = [f for f in files if re.search(r"postgresql(\+\w+)?://(?!USER:PASSWORD@)[^\s:/@\"']+:[^\s/@\"']+@", open(f, encoding="utf-8").read())]
    assert found == []
