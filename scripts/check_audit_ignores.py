"""
check_audit_ignores.py

Reports pip-audit ignores that are no longer needed because a fix has shipped.

.github/audit-ignores.json lists every CVE we tell pip-audit to ignore. For each,
this asks OSV whether the package's latest PyPI release is still affected. That
works even when the advisory never names a fixed version.

Prints a Markdown report if any ignore can go, and nothing otherwise: the
audit-ignores workflow opens a GitHub issue whenever there is output.

Usage:
    python scripts/check_audit_ignores.py
"""

import json
from pathlib import Path

import requests

LEDGER_PATH = Path(__file__).parent.parent / ".github" / "audit-ignores.json"
TIMEOUT_SECONDS = 30


def load_ignores(path: Path) -> list[dict]:
    """Read the ledger: a list of {id, package, reason}."""
    return json.loads(path.read_text(encoding="utf-8"))


def latest_version(package: str) -> str:
    """Return the latest release of a package on PyPI."""
    response = requests.get(f"https://pypi.org/pypi/{package}/json", timeout=TIMEOUT_SECONDS)
    response.raise_for_status()
    return response.json()["info"]["version"]


def is_affected(package: str, version: str, vuln_id: str) -> bool:
    """Return whether OSV lists vuln_id (as an ID or alias) against this version."""
    query = {"package": {"name": package, "ecosystem": "PyPI"}, "version": version}
    response = requests.post("https://api.osv.dev/v1/query", json=query, timeout=TIMEOUT_SECONDS)
    response.raise_for_status()
    return any(vuln_id in (vuln["id"], *vuln.get("aliases", [])) for vuln in response.json().get("vulns", []))


def find_fixed(ignores: list[dict]) -> list[dict]:
    """Return the ignores whose package's latest release is unaffected, with that version."""
    fixed = []
    for ignore in ignores:
        version = latest_version(ignore["package"])
        if not is_affected(ignore["package"], version, ignore["id"]):
            fixed.append({**ignore, "version": version})
    return fixed


def main(ledger_path: Path = LEDGER_PATH) -> None:
    fixed = find_fixed(load_ignores(ledger_path))
    if not fixed:
        return
    print("These ignored vulnerabilities no longer affect the latest release:\n")
    for entry in fixed:
        print(f"- **{entry['id']}**: `{entry['package']}` {entry['version']} is not affected")
    print("\nTo close this out, make sure CI installs that version, then remove the ID from")
    print("`.github/audit-ignores.json`, `.github/workflows/ci.yml` and `.github/workflows/qa.yml`.")


if __name__ == "__main__":
    main()
