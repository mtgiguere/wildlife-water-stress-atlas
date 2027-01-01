"""
test_ci_config.py

Guards the tool setup itself: versions drifting between machines broke CI four times.
"""

import re
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
LOCKED = dict(re.findall(r"^([a-z0-9][a-z0-9._-]*)==(\S+)", (ROOT / "requirements-dev.txt").read_text(encoding="utf-8"), re.M))
PROJECT = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]


@pytest.mark.parametrize("package", PROJECT["dependencies"] + PROJECT["optional-dependencies"]["dev"])
def test_every_dependency_is_locked(package):
    assert package in LOCKED, "run: uv pip compile pyproject.toml --extra dev --universal --python-version 3.12 -o requirements-dev.txt"


@pytest.mark.parametrize("workflow", ["ci.yml", "qa.yml"])
def test_workflows_install_only_locked_python_packages(workflow):
    installs = re.findall(r"pip install .*", (ROOT / ".github" / "workflows" / workflow).read_text(encoding="utf-8"))
    assert installs
    assert all("-r requirements-dev.txt" in line for line in installs), installs
    assert all("--no-deps -e ." in line for line in installs), installs
