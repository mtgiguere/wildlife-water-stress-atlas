"""
test_check_audit_ignores.py

Tests for scripts/check_audit_ignores.py and the ignore ledger it reads.

TESTING STRATEGY:
-----------------
Only the HTTP boundary (requests) is mocked. The drift guard reads the REAL
workflow files: an ignore added to a workflow but not the ledger would never be
re-checked, which is the forgetting this feature exists to prevent.

FUNCTION COVERAGE:
------------------
- load_ignores(path)
- latest_version(package)
- is_affected(package, version, vuln_id)
- find_fixed(ignores)
- main()
"""

import json
import re
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
import requests

from scripts.check_audit_ignores import LEDGER_PATH, find_fixed, is_affected, latest_version, load_ignores, main

WORKFLOWS = Path(__file__).parent.parent / ".github" / "workflows"
IGNORE = {"id": "CVE-2026-137940", "package": "pillow", "reason": "no fix yet"}
ADVISORY = {"id": "GHSA-rr9w-vmjp-9cg9", "aliases": ["CVE-2026-137940"]}


def _response(payload):
    return MagicMock(json=MagicMock(return_value=payload))


@pytest.fixture
def http():
    """Mock PyPI (GET) and OSV (POST); by default the latest pillow is still affected."""
    with patch("scripts.check_audit_ignores.requests") as mock:
        mock.get.return_value = _response({"info": {"version": "13.0.0"}})
        mock.post.return_value = _response({"vulns": [ADVISORY]})
        yield mock


@pytest.mark.parametrize("workflow", ["ci.yml", "qa.yml"])
def test_workflow_ignores_match_ledger(workflow):
    text = (WORKFLOWS / workflow).read_text(encoding="utf-8")
    assert set(re.findall(r"--ignore-vuln[ =]([\w-]+)", text)) == {entry["id"] for entry in load_ignores(LEDGER_PATH)}


def test_ledger_entries_are_complete():
    for entry in load_ignores(LEDGER_PATH):
        assert entry["id"] and entry["package"] and entry["reason"]


def test_latest_version_queries_pypi(http):
    assert latest_version("pillow") == "13.0.0"
    assert http.get.call_args.args[0] == "https://pypi.org/pypi/pillow/json"


def test_affected_when_id_is_an_alias(http):
    assert is_affected("pillow", "13.0.0", "CVE-2026-137940")
    assert http.post.call_args.kwargs["json"] == {"package": {"name": "pillow", "ecosystem": "PyPI"}, "version": "13.0.0"}


def test_affected_when_id_is_the_primary_id(http):
    assert is_affected("pillow", "13.0.0", "GHSA-rr9w-vmjp-9cg9")


def test_not_affected_when_only_other_advisories_apply(http):
    http.post.return_value = _response({"vulns": [{"id": "GHSA-other"}]})
    assert not is_affected("pillow", "13.0.1", "CVE-2026-137940")


def test_not_affected_when_osv_returns_nothing(http):
    http.post.return_value = _response({})
    assert not is_affected("pillow", "13.0.1", "CVE-2026-137940")


def test_find_fixed_empty_while_latest_is_affected(http):
    assert find_fixed([IGNORE]) == []


def test_find_fixed_reports_the_unaffected_version(http):
    http.get.return_value = _response({"info": {"version": "13.0.1"}})
    http.post.return_value = _response({})
    assert find_fixed([IGNORE]) == [{**IGNORE, "version": "13.0.1"}]


@pytest.mark.parametrize("method", ["get", "post"])
def test_http_errors_are_not_mistaken_for_a_result(http, method):
    """A failed lookup must fail the job, never read as 'fixed' or 'still waiting'."""
    getattr(http, method).return_value.raise_for_status.side_effect = requests.HTTPError("503")
    with pytest.raises(requests.HTTPError):
        find_fixed([IGNORE])


def test_main_is_silent_when_nothing_is_fixed(http, tmp_path, capsys):
    ledger = tmp_path / "ledger.json"
    ledger.write_text(json.dumps([IGNORE]))
    main(ledger)
    assert capsys.readouterr().out == ""  # the workflow opens an issue on ANY output


def test_main_prints_an_actionable_report(http, tmp_path, capsys):
    ledger = tmp_path / "ledger.json"
    ledger.write_text(json.dumps([IGNORE]))
    http.get.return_value = _response({"info": {"version": "13.0.1"}})
    http.post.return_value = _response({})
    main(ledger)
    out = capsys.readouterr().out
    for expected in ("CVE-2026-137940", "pillow", "13.0.1", "ci.yml", "qa.yml", "audit-ignores.json"):
        assert expected in out
