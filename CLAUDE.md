# Wildlife Water Stress Atlas — Claude Context

## What This Project Is

A geospatial decision-support platform mapping environmental stress for 11 African species (elephant, zebra, giraffe, lion, cheetah, crocodile, flamingo, painted reed frog, clawed frog, hippo, buffalo). Computes distance from GBIF occurrence records to nearest accessible water (and to roads/settlements) scored against species-specific thresholds.

**Three-phase roadmap:**
- Phase 1 — Describe (current water stress) ✅ working
- Phase 2 — Predict (climate modeling) 🔲 planned
- Phase 3 — Prescribe (conservation interventions) 🔲 planned

---

## ⭐ Direction: v2 Extensible Architecture (design agreed 2026-07-15, build not started)

The project is being re-architected from this fixed prototype into an
**extensible wildlife stress atlas**: ecologists add **species AND stressor
types** as plugin files (incl. **marine** realms), stressors aggregate into one
comparable stress score per animal, and the compute layer is designed to move to
AWS later behind a stable seam. End goal: hand it to a conservation org (TNC/WWF).

- **Target design → [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md)** — read before touching `config/species.py`, `analytics/scoring.py`, or any threat/stressor module.
- **Phased work + current status → [`docs/BACKLOG.md`](docs/BACKLOG.md)** — next work starts at **Phase A (species-as-plugins)**.
- **Decided & locked (do not re-litigate; see ARCHITECTURE.md for why):** stressor **kinds** — hazard / resource / ambient (water is a RESOURCE, inverted from roads/settlements; ambient = climate/pollution with no distance); aggregation = **noisy-OR** `1−∏(1−sᵢ)` (one house formula for comparability; experts set per-stressor weights); scores carry **coverage** so no-data ≠ no-stress.

---

## TDD Is Non-Negotiable

**Read `docs/TDD_CONTRACT.md` before writing any code.**

This document contains real bugs from a prior project that were caused by writing tests after implementation. Every new function, every bug fix, every edge case follows the same sequence:

1. Write the test. Run it. **Confirm RED.**
2. Write the minimum implementation. Run it. **Confirm GREEN.**
3. Refactor if needed. Reconfirm GREEN.
4. Then and only then commit or open a PR.

The RED step is not optional. Skipping it means you are doing TAD, not TDD.

## The Eight Rules

Each one comes from a mistake this project made several times (see the last
addendum of `docs/TDD_CONTRACT.md`).

1. **Fix the pattern.** Every bug fix includes a search for the same bug elsewhere, listed in the PR.
2. **No mock-only boundaries.** SQL, file formats and APIs each need one test against the real thing, run in CI.
3. **Wired or deleted.** Every config field needs a test showing that changing it changes the output.
4. **One rule, one implementation.** If two are unavoidable, a test must compare them.
5. **Missing is never a number.** Every new data path gets a "no data" test, from source to map.
6. **Shipped data comes from a committed script,** and records its inputs and date.
7. **Versions are locked** in `requirements-dev.txt` and `package-lock.json`, and CI runs weekly on `main`.
8. **Docs change in the same PR,** and no hand-typed test counts.

---

## Architecture

```
src/wildlife_water_stress_atlas/   # Core library
├── config/species.py              # Single source of truth: all 11 species params
│                                  #   (water, road-threat AND settlement-threat fields;
│                                  #   KNOWN_ROAD_CLASSES, KNOWN_SETTLEMENT_CLASSES)
├── analytics/                     # overlap, scoring, spatial, water_access, trends,
│                                  #   apply, threat_scoring (road + settlement proximity)
├── ingest/                        # gbif.py, water.py, threats.py (OSMRoads + OSMSettlements)
├── visualization/maps.py
└── utils/generic_threader.py

apps/
├── streamlit/                     # Python/PyDeck interactive app
└── mapbox/                        # Vanilla JS + static GeoJSON (no server required)
                                   #   Views: POINTS (stress), COUNTRIES, ROADS (road threat),
                                   #   SETTLEMENTS (settlement threat)

scripts/                           # Data processing and export (run once)
                                   #   fetch_road_data.py (downloads roads + settlements in one
                                   #   pass), export_road_threats.py, export_settlement_threats.py
tests/                             # unit test files + e2e/ (Playwright)
docs/TDD_CONTRACT.md               # Read this before coding (has a road-threat addendum)
```

---

## Key Conventions

- **`config/species.py`** is the single source of truth for all species parameters. Never hardcode species data elsewhere.
- **Water source types** use a normalized schema across all ingest paths.
- **Integration tests** are marked `@pytest.mark.integration` and need local data files, the loaded database or the network. CI runs the network ones weekly.
- **Database tests** are marked `@pytest.mark.postgis`. They load a tiny dataset into an empty PostGIS and run in CI on every PR. They replace tables, so they only accept a database named `*_test`.
- **No database password in the repo.** Scripts read `WILDLIFE_ATLAS_DB_URL` (`utils/database.py`).
- **Mathematical/algorithmic functions** use Hypothesis property-based tests, not seed-based assertions.

---

## Commands

```bash
# Set up: locked versions, then the Ruff commit hook
pip install -r requirements-dev.txt && pip install --no-deps -e .
pre-commit install

# After changing dependencies in pyproject.toml
uv pip compile pyproject.toml --extra dev --universal --python-version 3.12 -o requirements-dev.txt

# Database tests, against a throwaway container (command in tests/test_postgis.py)
pytest -m postgis --no-cov

# Unit tests
pytest

# Unit tests with coverage
pytest --cov=wildlife_water_stress_atlas --cov-report=term-missing

# Lint
ruff check .
ruff format .

# E2E tests (Streamlit)
npx playwright test --config=playwright.config.ts

# E2E tests (Mapbox — DOM). Starts its own static server. Add --shard=1/3 etc. to split.
npx playwright test --config=playwright.mapbox.config.ts

# Visual guards (Mapbox — SwiftShader/WebGL). Also starts its own server.
npx playwright test --config=playwright.visual.config.ts
```

---

## Tech Stack

| Layer | Tools |
|-------|-------|
| Core | Python 3.12, GeoPandas, Rasterio, Shapely, PyProj, PyOGRIO |
| Frontend (interactive) | Streamlit, PyDeck |
| Frontend (static) | Mapbox GL JS, vanilla JS |
| Testing | pytest, pytest-cov, Hypothesis, Playwright |
| Lint | Ruff (line-length 200, Py312 target) |
| CI | GitHub Actions — lint, unit, PostGIS, browser and pip-audit on push/PR to main; weekly run adds live GBIF, Geofabrik, GIRES and OpenStreetMap checks |
| Optional DB | PostgreSQL + PostGIS via SQLAlchemy + GeoAlchemy2 |
