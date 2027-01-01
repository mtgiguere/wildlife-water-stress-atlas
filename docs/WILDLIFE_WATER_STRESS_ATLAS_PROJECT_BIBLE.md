> **⭐ Going forward, the project is being re-architected for extensibility.**
> This bible documents the Phase-1 prototype (current state + history). For the
> **target design** read [`ARCHITECTURE.md`](ARCHITECTURE.md); for **phased work
> + current status** read [`BACKLOG.md`](BACKLOG.md). Where this bible and
> ARCHITECTURE.md disagree, ARCHITECTURE.md wins (it reflects a corrected
> understanding of the code — e.g. water is a *resource* stressor, not the same
> shape as roads/settlements).

---

Source classes:
- `ShapefileRivers` — Natural Earth rivers (line geometries)
- `ShapefileLakes` — Natural Earth lakes (polygon geometries) — RETIRED, replaced by GLWD class 1
- `GLWDWetlands` — GLWD v2 raster, vectorizes requested classes
- `JRCGlobalSurfaceWater` — JRC GSW raster, vectorizes by occurrence threshold

Registry function: `load_all_water(config, bbox=None, month=None)`
- `bbox` is optional but warns loudly when absent — global rasters will exhaust RAM
- `month` is accepted by all sources but not yet implemented (Phase 2)

`WaterMechanism` enum: `PERMANENT_SURFACE`, `SEASONAL_SURFACE`, `GROUNDWATER`, `ARTIFICIAL`, `DERIVED`, `RAINFALL_DERIVED`

Convenience functions `load_rivers()` and `load_lakes()` preserved for simple single-source use.

**`analytics/overlap.py`**
Computes distance from each occurrence to nearest water source.
- `add_distance_to_water(occurrences, water)` → GeoDataFrame with `distance_to_water` column
- Finds the nearest feature on an EPSG:3857 map, then measures the distance on the globe; returns EPSG:4326

**`analytics/scoring.py`**
Stress scoring. Reads `water_threshold_m` from `SPECIES_CONFIG`.
- `water_stress_score(distance_meters, species)` → float 0–1
- `classify_stress_level(score)` → "low" | "moderate" | "high"

**`analytics/water_access.py`**
Species-specific filtering. Reads from `SPECIES_CONFIG`.
- `filter_accessible_water(water, species)` → filtered GeoDataFrame
- `get_water_type_weights(species)` → dict

**`analytics/apply.py`**
Clean dependency-injection pattern. No species names hardcoded. No changes needed.

**`analytics/spatial.py`**
Aggregates point-level stress scores into a grid.
- `aggregate_stress_to_grid(gdf, cell_size_meters)` → GeoDataFrame of grid cells

**`analytics/trends.py`**
Linear regression trend analysis for country-level occurrence counts.
- `compute_linear_regression(year_counts)` → `{slope, intercept, r2}`. Pure Python, no numpy/scipy dependency. Guards for empty input and single data point (returns zeros).
- `classify_trend(slope)` → `"increasing"` | `"stable"` | `"declining"`. Uses `STABLE_THRESHOLD = 0.5` records/year — heuristic placeholder, ecological validation needed in Phase 2.
- `get_country_time_series(data, iso_a3)` → list of records for one country, sorted by year ascending.
- `add_trends_to_country_counts(data)` → adds `slope`, `r2`, `trend` fields to every record. Called by `export_country_aggregates.py` to bake regression into GeoJSON at export time — not computed at runtime in the browser.

**`ingest/threats.py`** ← human pressure layer (Pressure Type 2)
Threat source ingestion, mirroring the `ingest/water.py` source-class pattern.
- `OSMRoads(filepath, bbox=None, region="africa")` — loads OSM-derived roads, maps the OSM `highway` tag to canonical road classes via `OSM_HIGHWAY_MAP`, drops unknown tags, clips to bbox. Normalized schema: `geometry`, `source_id`, `road_class`, `region` (EPSG:4326).
- `OSM_HIGHWAY_MAP` — folds `_link` ramps and minor footway variants into their parent class. Its values == `KNOWN_ROAD_CLASSES`.
- `load_all_threats(config, bbox=None)` — registry function mirroring `load_all_water()`; warns loudly when bbox is omitted.

**`analytics/threat_scoring.py`**
Road proximity scoring, structurally parallel to `water_stress_score`.
- `road_threat_score(distance_m, road_class, species)` → float 0–1.
  `score = road_sensitivity * road_class_weight * (1 - distance_m / road_threshold_m)`, clamped to [0,1], 0 at/beyond `road_threshold_m`. `road_sensitivity == 0.0` (flamingo) short-circuits to 0.
- Reads `road_sensitivity`, `road_threshold_m`, `road_class_weights` from `SPECIES_CONFIG`; raises `KeyError` for unknown species or road class.

**`analytics/overlap.py`** (road addition)
- `add_distance_to_road(occurrences, roads)` → adds `distance_to_road_m` + nearest road's `road_class`. Uses `sjoin_nearest` (STRtree) — required for the continental road network.

**`analytics/apply.py`** (road addition)
- `apply_road_threat_score(gdf, scoring_func)` → adds a `road_threat_score` column (3-arg counterpart to `apply_water_stress_score`).

**`config/species.py`** (road fields)
Each species now also carries `road_sensitivity` (0–1; 0 = immune, e.g. flamingo), `road_threshold_m`, and `road_class_weights` (weight per class). Module-level `KNOWN_ROAD_CLASSES = {motorway, trunk, primary, secondary, tertiary, track, path}`. Values are heuristic placeholders pending ecological validation, same as the water weights. Amphibians are most road-sensitive (reed frog 1.0, path weight 0.0 by design); megafauna low (~0.3); flamingo 0.0.

**`utils/generic_threader.py`**
Generic parallel job runner using Python threading. I/O-bound tasks only (not CPU-bound).
- `GenericThreader(jobs)` — jobs is a list of `(func, args, kwargs)` tuples
- `run()` → list of results in job order. Exceptions are caught and stored as results, not raised.
- Used by `export_stress_scores.py` to fan out 11 PostGIS KNN queries in parallel.

**`scripts/plot_elephants.py`**
Developer visualization script. Uses `load_all_water()` with `WATER_CONFIG` dict. Species name in single `SPECIES` constant at top of file. Africa bbox `(-20, -40, 55, 40)` passed to all water sources.

**`scripts/prefetch_gbif.py`**
Bulk GBIF prefetch script. Loops through all species in `SPECIES_CONFIG` and pre-populates cache files in `data/processed/`. Run once after adding new species. Supports `--species` flag for single species fetch and `--force` flag to re-fetch existing cache files.

**`scripts/export_mapbox_data.py`**
Exports data for the Mapbox app:
- `export_water(input_path, output_path)` — water_africa_simplified.gpkg → water.geojson
- `export_occurrences(input_path, output_path)` — per-species gpkg → occurrences_gbif_{species}.geojson. Keeps only `species`, `year`, `geometry` columns.
- `export_species_config(output_path)` — SPECIES_CONFIG → species_config.json (sets serialized to lists)
- `export_all(data_dir, output_dir)` — orchestrates all three for all species
- Has `__main__` block — run as `python scripts/export_mapbox_data.py`

**`scripts/export_country_aggregates.py`**
Spatial join pipeline for the choropleth view:
- `load_countries(path)` — loads Natural Earth 110m country shapefile, keeps `NAME`, `ISO_A3`, `CONTINENT`, `geometry`
- `join_occurrences_to_countries(occurrences, countries)` — GeoPandas spatial join (within), left join so ocean points get null country
- `aggregate_by_country_year(joined)` — groups by NAME + ISO_A3 + year, counts records, filters to Africa only
- `export_country_counts(scientific_name, data_dir, output_dir, countries_path)` — orchestrates load → join → aggregate → add_trends → write JSON
- `export_all_country_counts(data_dir, output_dir, countries_path)` — loops all species in SPECIES_CONFIG
- Has `__main__` block — run as `python scripts/export_country_aggregates.py`

Output format: `[{NAME, ISO_A3, year, count, slope, r2, trend}, ...]` — trends baked in at export time.

**`scripts/export_stress_scores.py`**
PostGIS KNN stress score pipeline:
- `compute_stress_scores(engine, scientific_name)` — runs KNN query against PostGIS, adds `distance_m`, `stress_score` (0-1), `stress_level` (low/moderate/high)
- `export_stress_scores(engine, scientific_name, output_path)` — writes enriched GeoJSON
- `export_all_stress_scores(engine, output_dir)` — orchestrates all species using `GenericThreader` for parallel execution (~15 seconds for all 11 species)
- Output: `apps/mapbox/data/stress_scores_gbif_{species}.geojson`
- Has `__main__` block — run as `python scripts/export_stress_scores.py`

**`scripts/fetch_road_data.py`**
Downloads OSM road data for African countries from Geofabrik (free `.gpkg.zip`, no API key) and merges a single `data/raw/threats/africa_roads.gpkg`.
- `get_geofabrik_url(slug)`, `download_gpkg_zip(url)`, `extract_roads_from_zip(zip_bytes)` (reads the `gis_osm_roads_free` layer, renames `fclass`→`highway`), `fetch_country_osm(slug)`, `fetch_all_osm_data(roads_output_path, settlements_output_path, countries)`.
- Filters to `MAJOR_HIGHWAY_TAGS` (motorway/trunk/primary/secondary/tertiary + links) at fetch time — footpaths/tracks are ~90%+ of OSM volume and negligible threat under the nearest-road model. `TARGET_COUNTRIES` = 26 African nations covering the species ranges. Result: **435,446 major-road segments**.

**`scripts/export_road_threats.py`**
Road threat export pipeline (mirrors `export_stress_scores.py`):
- `compute_road_threats(occurrences, roads, scientific_name)` — `add_distance_to_road` → `apply_road_threat_score`.
- `export_road_threat(...)` / `export_all_road_threats(...)` — per-species GeoJSON `apps/mapbox/data/road_threats_gbif_{species}.geojson` (props: species, year, distance_to_road_m, road_class, road_threat_score).
- `build_backbone_roads(roads)` / `export_backbone_roads(...)` — simplified motorway/trunk/primary lines for the map layer → `apps/mapbox/data/roads_backbone.geojson` (137,560 segments). Display-only; scoring still uses all major roads.
- `main()` runs both exports. Score sanity from the real run: reed frog max 0.999, elephant ~0.29, flamingo 0.0.

TODO Phase 2: Wrap export scripts in GitHub Actions cron job. Frontend requires zero changes.

**`apps/streamlit/streamlit_app.py`**
Main Streamlit app. Intentionally thin — orchestrates components only.
Now includes:
- `load_water_layer_simplified()` — loads browser-optimized water layer
- `load_gbif_data(species, year)` — loads GBIF cache for any species in SPECIES_CONFIG
- `render_sidebar()` — species selector + year slider + stats, returns `(selected_species, selected_year)`
- `build_water_layer()` / `build_occurrences_layer(icon_path)` / `build_deck()` — PyDeck map
- `st.bar_chart(get_year_counts(all_occurrences))` — year distribution chart
- Stats row: Species Records, Total Records, Water Sources Mapped
- Data quality note + citations
- Dark theme + hero banner (elephants_waterhole.jpeg)
- `st.session_state` for species selection persistence across reruns

**`apps/mapbox/`** ← REFACTORED (was single index.html, now split)
Three-file structure:
- `index.html` — HTML structure only (~110 lines)
- `css/styles.css` — all styles (~310 lines)
- `js/app.js` — all JS logic (~370 lines)

Features:
- ⬤ POINTS view — circle layers with glow effect, year slider, autoplay (▶/⏸, Slow/Med/Fast)
- ▦ COUNTRIES view — choropleth using Natural Earth GeoJSON from GitHub CDN. Intensity interpolated 0→1 per year. Country click → trend chart draggable modal.
- Trend chart — pure Canvas 2D API (no library). Draws raw data line (cyan), trend line (dashed, color-coded by trend classification), grid lines, axis labels. Draggable modal.
- Tooltip — updates on mousemove across country borders (not just mouseenter), so switching from Tanzania to Kenya updates immediately.
- Fly-to-Africa on species switch — `map.flyTo({center:[20,0], zoom:3, duration:1200})`
- COVID-19 annotation panel — appears only when year === 2020
- Loading overlay with animated progress bar
- Icon clustering at low zoom — `cluster: true` on GeoJSON source, cluster circle styling with count labels ✅

### Current Data Sources
| Layer | File | Source | Format | Notes |
|---|---|---|---|---|
| Rivers | ne_10m_rivers_lake_centerlines_scale_rank.shp | Natural Earth | Shapefile | Line geometries — kept for distance calc accuracy |
| Countries | ne_110m_admin_0_countries.shp | Natural Earth | Shapefile | 110m scale, Africa filter in aggregate step |
| GLWD v2 | GLWD_v2_0_main_class.tif | HydroSHEDS | GeoTIFF | 33 classes, 500m resolution |
| JRC GSW | occurrence_*_v1_4_2021.tif | JRC / Google | GeoTIFF tiles | Africa tiles downloading |
| Species occurrences | GBIF API (live) | GBIF | API / GeoDataFrame | All species in SPECIES_CONFIG |
| Roads (human pressure) | africa_roads.gpkg | Geofabrik / OSM | GeoPackage | 435,446 major-road segments; fetched via fetch_road_data.py |

Natural Earth lakes retired — replaced by GLWD class 1 (freshwater lake).

### GBIF Credibility — Pinned Answer
**Why GBIF?** GBIF — the Global Biodiversity Information Facility — is government-funded intergovernmental infrastructure (same tier as UN). IUCN publishes Red List data through GBIF — our occurrence data and their Endangered/Vulnerable classifications come from the same ecosystem. More than 6 peer-reviewed papers per day cite GBIF data.

**The honest caveat:** Record counts increase over time not because animal populations are booming, but because data collection has grown. Spatial clustering bias persists even after cleaning — only 6.74% of the globe has been sampled, with disproportionately poor tropical coverage. Our platform treats data gaps as insights: the COVID-19 dip in 2020, funding cycles, and field access limits are all visible signals worth surfacing, not hiding. The r² value in the trend chart makes this bias explicit — r²=0.26 means year explains only 26% of the variance; the rest is observation effort.

**Talking point:** "We chose GBIF because it's the same data source IUCN uses for Red List assessments. But we're explicit about its limitations — record counts increase over time not because animal populations are booming, but because data collection has grown. Our platform treats data gaps as insights, not errors."

### GLWD v2 Class Map
The full 33-class schema. Classes used by the pipeline:

| Class | Name | water_type | mechanism | permanence | reliability | months_water |
|---|---|---|---|---|---|---|
| 1 | Freshwater lake | lake | PERMANENT_SURFACE | permanent | 1.0 | 12 |
| 2 | Saline lake | saline_lake | PERMANENT_SURFACE | permanent | 0.4 | 12 |
| 4 | Large river | river | PERMANENT_SURFACE | permanent | 1.0 | 12 |
| 6 | Other permanent waterbody | permanent_water | PERMANENT_SURFACE | permanent | 0.9 | 12 |
| 8 | Lacustrine, forested | wetland | SEASONAL_SURFACE | seasonal | 0.7 | 8 |
| 9 | Lacustrine, non-forested | wetland | SEASONAL_SURFACE | seasonal | 0.6 | 6 |
| 10 | Riverine, regularly flooded, forested | floodplain | SEASONAL_SURFACE | seasonal | 0.8 | 8 |
| 11 | Riverine, regularly flooded, non-forested | floodplain | SEASONAL_SURFACE | seasonal | 0.8 | 8 |
| 12 | Riverine, seasonally flooded, forested | floodplain | SEASONAL_SURFACE | seasonal | 0.7 | 6 |
| 13 | Riverine, seasonally flooded, non-forested | floodplain | SEASONAL_SURFACE | seasonal | 0.7 | 6 |
| 16 | Palustrine, regularly flooded, forested | wetland | SEASONAL_SURFACE | seasonal | 0.7 | 8 |
| 17 | Palustrine, regularly flooded, non-forested | wetland | SEASONAL_SURFACE | seasonal | 0.7 | 8 |
| 18 | Palustrine, seasonally saturated, forested | wetland | SEASONAL_SURFACE | seasonal | 0.5 | 4 |
| 19 | Palustrine, seasonally saturated, non-forested | wetland | SEASONAL_SURFACE | seasonal | 0.5 | 4 |
| 21 | Ephemeral, non-forested | pan | SEASONAL_SURFACE | ephemeral | 0.3 | 2 |
| 32 | Salt pan, saline/brackish wetland | pan | SEASONAL_SURFACE | seasonal | 0.5 | 4 |

Default water classes for elephants: `{2, 6, 8, 9, 10, 11, 12, 13, 16, 17, 18, 19, 21, 32}`
Classes 1 and 4 excluded from defaults — covered by Natural Earth with better geometry types.

### Current Test Coverage
**445 unit tests, 100% coverage** (+ integration tests marked `@pytest.mark.integration`, skipped in CI)
**16 Playwright E2E tests (Streamlit) — 16 passing** ✅
**31 Playwright E2E tests (Mapbox) — 31 passing** ✅ (incl. 6 road-view tests)
TDD strictly enforced — tests written before implementation on every change.
Known TDD blind spots (see docs/TDD_CONTRACT.md addendum): external-format
assumptions and WebGL visual rendering are not covered by the unit/DOM suites —
see the two follow-up items under "Planned Refactoring / Next Steps".

Test files:
- `test_species_config.py` — registry structure, field constraints, validation error branches
- `test_water_sources.py` — vector source classes, load_all_water, convenience functions
- `test_water_sources_raster.py` — GLWDWetlands and JRCGlobalSurfaceWater, all 16 GLWD classes
- `test_accessible_water.py` — filter_accessible_water, get_water_type_weights
- `test_overlap.py`, `test_scoring.py`, `test_apply.py`, `test_spatial.py` — analytics layer
- `test_gbif.py`, `test_water.py` — ingest layer
- `test_cache.py` — dynamic species caching, _cache_dir injection pattern
- `test_map.py` — IconLayer type, icon_data embedded in records, water layers
- `test_sidebar.py` — pure data functions (get_year_range, get_record_count, get_year_counts)
- `test_stats.py` — get_water_threshold_display()
- `test_trends.py` — compute_linear_regression, classify_trend, get_country_time_series, add_trends_to_country_counts (14 tests)
- `test_export_mapbox_data.py` — export_water, export_occurrences, export_species_config, export_all (12 tests)
- `test_export_country_aggregates.py` — load_countries, join_occurrences_to_countries, aggregate_by_country_year, export_country_counts, export_all_country_counts (9 tests)
- `test_export_stress_scores.py` — compute_stress_scores, export_stress_scores, export_all_stress_scores, main (17 tests)
- `test_generic_threader.py` / `test_threader.py` — GenericThreader parallel execution, error handling
- `test_threat_scoring.py` — road_threat_score: boundaries, linear decay, class scaling, immune species, bounds, errors
- `test_threats_ingest.py` — OSMRoads.load, OSM_HIGHWAY_MAP, load_all_threats, normalized schema, bbox, CRS
- `test_fetch_road_data.py` — Geofabrik URL/download/extract, major-roads filter, per-country merge, main
- `test_export_road_threats.py` — compute_road_threats, export_road_threat(s), build/export_backbone_roads, main
- `test_water_real_data.py` — integration test, hits real filesystem, keep separated from CI fast runs

Playwright configs:
- `playwright.config.ts` — Streamlit app, port 8501
- `playwright.mapbox.config.ts` — Mapbox app, port 3000
- Run Streamlit: `npx playwright test`
- Run Mapbox: `npx playwright test --config playwright.mapbox.config.ts`
- Streamlit spec: `tests/e2e/test_streamlit.spec.ts` (renamed from test_app.spec.ts)
- Mapbox spec: `tests/e2e/test_mapbox.spec.ts`

### Current Species Registry
All species in `SPECIES_CONFIG` with GBIF cache files:

| Species | Common Name | Emoji | Threshold | Dependency | Cache File | Records |
|---|---|---|---|---|---|---|
| Loxodonta africana | African Elephant | 🐘 | 300km | high | gbif_loxodonta_africana.gpkg | ~21,900 |
| Equus quagga | Plains Zebra | 🦓 | 150km | high | gbif_equus_quagga.gpkg | 22,235 |
| Giraffa camelopardalis | Giraffe | 🦒 | 80km | moderate | gbif_giraffa_camelopardalis.gpkg | 5,549 |
| Panthera leo | Lion | 🦁 | 200km | moderate | gbif_panthera_leo.gpkg | ~15,000 |
| Acinonyx jubatus | Cheetah | 🐆 | 250km | low | gbif_acinonyx_jubatus.gpkg | 8,508 |
| Crocodylus niloticus | Nile Crocodile | 🐊 | 10km | high | gbif_crocodylus_niloticus.gpkg | 9,134 |
| Phoenicopterus roseus | Greater Flamingo | 🦩 | 50km | high | gbif_phoenicopterus_roseus.gpkg | 99,900 |
| Hyperolius marmoratus | Painted Reed Frog | 🐸 | 2km | high | gbif_hyperolius_marmoratus.gpkg | ~TBC |
| Xenopus laevis | African Clawed Frog | 🐸 | 5km | high | gbif_xenopus_laevis.gpkg | ~TBC |
| Hippopotamus amphibius | Hippopotamus | 🦛 | 15km | high | gbif_hippopotamus_amphibius.gpkg | ~13,000 |
| Syncerus caffer | Cape Buffalo | 🐃 | 100km | high | gbif_syncerus_caffer.gpkg | ~17,369 |

### What the Mapbox App Shows Right Now
- Dark Mapbox basemap (dark-v11)
- ⬤ POINTS view: occurrence dots colored by water stress (green/yellow/red from stress_scores GeoJSON), glow, year slider (autoplay ▶/⏸), species selector, icon clustering at low zoom
- ▦ COUNTRIES view: Choropleth (cyan intensity by record count), year slider updates choropleth
- ⚠ ROADS view: occurrences colored by road_threat_score (green→red ramp; dim = no threat / far from roads), with the backbone road network drawn as amber lines (motorway/trunk/primary, faded at overview zoom so points stay legible). Dedicated legend + road-class/distance tooltip; year slider + autoplay. Reads road_threats_gbif_{species}.geojson + roads_backbone.geojson
- Trend chart: Click country → draggable modal with Canvas 2D line chart, trend line, slope/r²/classification badge
- Fly-to-Africa animation on species switch
- COVID-19 annotation (year 2020 only)
- Water network: rivers (lines) + wetlands/lakes/pans (polygons) from GLWD v2 + Natural Earth
- Road network: backbone (motorway/trunk/primary) amber lines in the ROADS view
- 11 species including Hippopotamus and Cape Buffalo

### Mapbox App — Deployed URLs
- **GitHub Pages (live):** https://mtgiguere.github.io/wildlife-water-stress-atlas/
- **Local dev:** `cd apps/mapbox && python -m http.server 3000` → http://localhost:3000
- **Mapbox token:** URL-restricted to GitHub Pages + localhost. Public scopes only. Safe to commit.

---

## 4. Known Bugs and Gaps

### Bug: Phantom Thirst — FIXED ✅
GLWD v2 integrated. Etosha Pan (class 2), Makgadikgadi/Sua Pan (class 32) now captured.

### Bug: Playwright Chart Tests — FIXED ✅
Tests moved inside `test.describe` block so they receive the `beforeEach` navigation hook.

### Gap: Water Quality Not Factored Into Stress Score
Current stress scoring uses distance + species threshold only. Water reliability and permanence fields (`reliability`, `permanence`, `months_water`) exist in the water layer schema but are NOT yet used in scoring. An elephant 1km from a salt pan scores "low stress" even though salt pans are unreliable. Phase 2 should incorporate `water_type_weights` into the actual stress score calculation, not just water source filtering.

### Gap: Performance — Raster Vectorization is Slow
Caching implemented. `@st.cache_data` working.

### Water Stress Visualized — DONE ✅
The POINTS view colors each occurrence by `stress_level` (green/yellow/red) from `stress_scores_gbif_*.geojson`. The namesake feature is live.

### Road Threat / Human Pressure Layer — DONE ✅
Roadmap item #7 (Pressure Type 2). Roads AND settlements are DONE ✅ — full parallel pipelines: `ingest/threats.py` (`OSMRoads` + `OSMSettlements`), `analytics/threat_scoring.py` (`road_threat_score` + `settlement_threat_score`), overlap/apply, `scripts/fetch_road_data.py` (one download pass extracts both) + `export_road_threats.py` / `export_settlement_threats.py`, and the ⚠ ROADS and 🏘 SETTLEMENTS views in the Mapbox app. Settlements is a separate view for now; future work composes pressure layers. **Fences deferred** — no reliable continental fence dataset (OSM `barrier=fence` is sparse/inconsistent) and they change too often to model usefully now.

### Test Gaps — external-format + visual rendering (follow-ups tracked below)
Two bug classes escaped the green suites this session (see docs/TDD_CONTRACT.md addendum): a wrong Geofabrik layer name (unit fixture tested its own assumption) and an invisible 0.4px road layer (DOM tests passed, nothing rendered). Both gaps are now closed: the external-format gap by `tests/test_fetch_road_data_integration.py` (item 3 below, DONE ✅) and the visual-rendering gap by `tests/e2e/test_mapbox_visual.spec.ts` (item 4 below, DONE ✅). Both are reality-dependent and run on demand, not in CI.

### Gap: JRC GSW Multi-Tile Loading
JRCTileDirectory source class planned for multiple 10-degree tiles.

---

## 5. Planned Refactoring / Next Steps

### Non-Negotiable Development Rules
- **Strict TDD**: tests written before code, always
- **CI/CD pipeline**: unit tests + linting + vulnerability scans minimum on every push
- **Never hardcode species names** anywhere in library code

1. ~~**Water stress visualization**~~ — DONE ✅ (POINTS view colors by stress_level)
2. ~~**Human pressure layer (roads)**~~ — DONE ✅ (ROADS view)
2b. ~~**Human pressure layer (settlements)**~~ — DONE ✅ (🏘 SETTLEMENTS view; separate view, TDD, one-download fetch extracts roads+settlements together; fences deferred — no reliable data)
3. ~~**Integration test for the roads download**~~ — DONE ✅ (`tests/test_fetch_road_data_integration.py`) `@pytest.mark.integration` pulls one small real Geofabrik country (São Tomé) and asserts the roads layer loads from the *actual* shipped format — reading the real layer list off the download rather than re-confirming our own constant. Guards the external-format assumption class of bug (the `gis_osm_roads_free` layer-name miss). Verified RED by reintroducing the historical `_1` suffix.
4. ~~**Visual smoke test for the Mapbox app**~~ — DONE ✅ (`tests/e2e/test_mapbox_visual.spec.ts` + `playwright.visual.config.ts`) renders via software WebGL (SwiftShader) and asserts the road backbone actually paints. Metric is floor-immune: toggles only the backbone layer on/off and counts changed pixels (healthy ~51–54k, broken 0.4px ~15–21k; threshold 35k). Runs on demand, not in CI. Verified RED by reintroducing the 0.4px width. Guards invisible-render regressions (the 0.4px width miss).
5. **Multi-species overlay** — "Compare All Species" mode
6. **Auto-play in COUNTRIES view** — currently stops autoplay when switching to countries view; could animate choropleth
7. **JRC GSW multi-tile support** — `JRCTileDirectory` source class
8. **Data confidence layer** — `record_count` + `coordinate_precision` per grid cell
9. **Additional water sources** — springs, reservoirs, boreholes
10. **Human pressure — fences** (Pressure Type 2, remainder) — BLOCKED on data: no reliable continental fence dataset. ~~Settlements~~ DONE ✅ (item 2b)
11. **Road-threat model refinements** — nearest road *per class* (a nearby zero-weight footpath can currently mask a real road); optional path-level threat for amphibians; coordinate-precision rounding to shrink the committed GeoJSON
12. **Phase 2 — Predict**: CHIRPS rainfall as reliability modifier; CMIP6 climate projections; monthly water layer (JRC GSW monthly recurrence)
13. **Phase 3 — Prescribe**: WDPA protected areas; intervention zones; refuge viability

---

## 6. Data Sources — Full Inventory

### Currently Ingested
| Dataset | Type | Coverage | Key Use |
|---|---|---|---|
| Natural Earth rivers | Shapefile | Global | River network (line geometries) |
| Natural Earth countries | Shapefile | Global | Country boundaries for choropleth |
| GLWD v2 | GeoTIFF | Global | Wetlands, pans, floodplains, saline lakes |
| JRC Global Surface Water | GeoTIFF tiles | Global | Seasonal/ephemeral surface water |
| GBIF API | REST API | Global | Species occurrences — 11 species cached |
| Geofabrik / OSM roads | GeoPackage (`.gpkg.zip`) | Africa (26 countries) | Human pressure layer — major roads for road-threat scoring |

### Planned — Water Layers
| Dataset | Type | Coverage | Key Use | URL |
|---|---|---|---|---|
| Africa Groundwater Atlas | Shapefile | Africa | Springs, aquifer zones | africagroundwateratlas.org |
| Global Dam Watch (GDW) | Shapefile | Global | Reservoirs, dams | globaldamwatch.org |
| HydroRIVERS | Shapefile | Global | Improved river network | hydrosheds.org |
| OpenStreetMap | API / extract | Global | Boreholes, waterholes | overpass-api.de |

---

## 7. Architecture Roadmap

### Phase 1 — Now (current state)
- **Ingest**: `prefetch_gbif.py` run manually + raw shapefiles (GLWD, NE, JRC)
- **Store**: `.gpkg` files locally (git-LFS) + PostGIS local (port 5433)
- **Compute**: PostGIS KNN queries via `export_stress_scores.py`, ~15s for all 11 species
- **Export**: `export_mapbox_data.py` + `export_country_aggregates.py` + `export_stress_scores.py`, run manually
- **Frontend**: GitHub Pages + Mapbox GL JS, static GeoJSON with stress scores baked in

### Phase 2 — Next
- **Ingest**: AWS Lambda nightly GBIF fetch, triggered by GitHub Actions cron
- **Store**: PostGIS local → AWS RDS PostGIS
- **Compute**: Same PostGIS KNN — just point connection string at RDS
- **Export**: GitHub Actions cron automates full pipeline. Frontend requires zero changes.
- **Frontend**: GitHub Pages (unchanged) + water quality weighting in stress scores + human pressure layer

### Phase 3 — Future
- **Ingest**: Streaming ingest — CHIRPS rainfall, CMIP6 climate projections, WDPA protected areas
- **Store**: AWS RDS PostGIS (managed, scalable)
- **Compute**: AWS Lambda on-demand scoring + climate modeling
- **Export**: API + static hybrid — live queries for recent data, cached static for historical
- **Frontend**: GitHub Pages (unchanged) + climate predict layer + prescribe/intervention layer

### Key architectural decisions (pinned)
- **GitHub Pages stays forever** — zero cost, zero ops, perfect for static Mapbox app. Never needs EC2.
- **EC2 is never needed** — serverless all the way (Lambda for compute, S3/CloudFront if outgrown)
- **PostGIS is the performance unlock** — GIST index KNN, ~15s for 231K records across 11 species
- **AWS Lambda enters in Phase 2** for scheduled GBIF ingest only — pennies per month
- **Static pre-computation philosophy never changes** — bake everything at export time, no runtime server compute
- **Credentials never hardcoded** — `WILDLIFE_ATLAS_DB_URL` env var, AWS Secrets Manager in Phase 3

### PostGIS local setup
```bash
# PostgreSQL installs on port 5433 (Docker occupies 5432)
# Connect via pgAdmin or psql -p 5433

# Create DB and enable PostGIS
createdb wildlife_atlas
psql -p 5433 wildlife_atlas -c "CREATE EXTENSION postgis;"

# Load all species (uses load_postgis.py)
python scripts/load_postgis.py

# Build GIST indexes (run in pgAdmin)
CREATE INDEX ON water_sources USING GIST ((geometry::geography));  -- load_postgis.py makes one per water type
CREATE INDEX ON occurrences_loxodonta_africana USING GIST(geometry);
-- ... repeat for all 11 species

# Export stress scores
python scripts/export_stress_scores.py
```

---

## 11. Notes for Future Claude Sessions

- The developer uses **strict TDD** — always write tests before implementation. Non-negotiable.
- **Never hardcode species names** in library code. Always use `SPECIES_CONFIG` from `config/species.py`.
- The project is in **Python 3.12**, packaged with `pyproject.toml`, installed as editable (`pip install -e .`).
- Data files live in `data/raw/` and are **not committed to git** (too large). Exception: `apps/mapbox/data/*.geojson` ARE committed (small enough, needed for GitHub Pages).
- `scripts/plot_elephants.py` is a **developer visualization script**, not part of the library.
- `test_water_real_data.py` hits the **real filesystem** — keep separated from unit tests in CI.
- **The phantom thirst bug is fixed** — GLWD v2 with correct class mapping now captures Etosha Pan (class 2, saline lake), Makgadikgadi/Sua Pan (class 32, salt pan).
- **GLWD v2 has 33 classes**, not 12. The old v1 mapping `{4, 7, 9}` is wrong.
- **Water type column is `water_type`**, not `type`.
- **Natural Earth lakes are retired** — replaced by GLWD class 1. Natural Earth rivers kept for lines. Natural Earth countries added for choropleth.
- **Data quality gaps are intentional insights**, not bugs to fix.
- **`month` parameter** exists on all source classes by design — not yet implemented. Phase 2.
- **`RAINFALL_DERIVED`** in `WaterMechanism` enum — placeholder for Phase 2.
- **Streamlit deployed URL** — `https://wildlife-water-stress-atlas-ngvdrwg2yhzekplfeq6nvd.streamlit.app`
- **Mapbox app deployed URL** — `https://mtgiguere.github.io/wildlife-water-stress-atlas/`
- **Git LFS** — tracking `data/processed/*.gpkg`. `apps/mapbox/data/*.geojson` are regular git (small enough).
- **`requirements.txt`** — minimal runtime deps only, no pinned versions for rasterio.
- **`sys.path` insert** in `streamlit_app.py` — required for Streamlit Cloud.
- **`runtime.txt`** — contains `3.12`, no `python-` prefix.
- **Standalone PowerShell** for Playwright (Node v22), VS Code terminal for everything else.
- **`st.session_state`** used for species selection persistence in `streamlit_app.py`.
- **`_cache_dir` parameter** in `load_gbif_data()` — underscore prefix tells `@st.cache_data` not to hash it.
- **`icon_static_path`** in SPECIES_CONFIG — served from Streamlit static folder at `apps/streamlit/static/`. Same-origin, no CORS.
- **`gbif_cache_file`** in SPECIES_CONFIG — format `gbif_{genus}_{species}.gpkg`.
- **Mapbox token** — public scopes only, URL-restricted to GitHub Pages + localhost. Safe to commit.
- **`pyproject.toml` setuptools config** — `package-dir = {"" = "src", "apps" = "apps", "scripts" = "scripts"}`, `packages.find where = ["src"]`. The `conftest.py` at root adds scripts to sys.path for pytest.
- **`conftest.py`** at repo root — adds project root to `sys.path` so `scripts` package is importable in tests.
- **`STABLE_THRESHOLD = 0.5`** in `trends.py` — heuristic, ecological validation needed in Phase 2.
- **Country choropleth** uses Natural Earth GeoJSON fetched from GitHub CDN (`nvkelso/natural-earth-vector`) at runtime. The country count data (`country_counts_gbif_*.geojson`) is pre-exported and committed.
- **Trend chart** is pure Canvas 2D API — no chart library dependency. Draws raw data line, trend line (dashed, color-coded), grid, axis labels. Draggable modal.
- **Flamingo has 99,900 GBIF records** — global distribution including Europe (escaped lab specimens). Intentionally preserved as data quality story.
- **Mali desert elephants** (~17°N in Niger/Mali) appear in GBIF data — real, not data errors. World's northernmost elephant population.
- **Giraffe records are sparse** (~5,549) — scientifically meaningful (Vulnerable IUCN, population -40% in 30 years).
- **Two frog species share the same Streamlit icon** — tooltip distinguishes them.
- **Hippo icon** — `Creative-Tail-Animal-hippo.svg.png` in `apps/streamlit/static/`
- **Buffalo icon** — `Creative-Tail-Animal-buffalo.svg.png` in `apps/streamlit/static/`
- **Developer is planning a decade of digital nomad travel** — Africa leg includes Chobe National Park (highest elephant concentration on Earth). Puerto Vallarta is the dream remote work destination. Full circle with this project. 🐘
- **Mapbox app file structure** — refactored from single 1500-line `index.html` to `index.html` + `css/styles.css` + `js/app.js`. Always run server from `apps/mapbox/` directory.
- **Browser cache** — always test in incognito when debugging data changes. Regular browser caches `species_config.json` aggressively.

### Session End State (June 30, 2026)
- 445 unit tests, 100% coverage ✅
- 16 Playwright E2E tests (Streamlit) ✅
- 31 Playwright E2E tests (Mapbox, incl. 6 road-view) ✅
- Water stress visualized in POINTS view ✅
- **Road threat / human pressure layer built end to end** ✅ (ingest → scoring → export → ⚠ ROADS view)
- 435,446 major-road segments fetched (Geofabrik); per-species road-threat GeoJSON + backbone road layer exported ✅
- On branch `feat/road-threat-pressure-layer` (pushed; PR pending merge)
- TDD retro captured in docs/TDD_CONTRACT.md addendum ✅

Prior session (May 18, 2026): Mapbox app live + 3-file refactor, country choropleth + trend chart, linear regression analytics, 11 species (Hippo + Cape Buffalo), icon clustering — all merged to main.

Next session priorities:
1. ~~Integration test for the roads download + SwiftShader visual smoke test (close the two TDD blind spots)~~ — DONE ✅ (both merged/landed)
2. ~~Settlements pressure layer~~ — DONE ✅ (🏘 SETTLEMENTS view, full TDD pipeline)
3. Multi-species overlay ("Compare All Species"); composable pressure layers (roads + settlements together)
4. Human pressure — fences (blocked on data); road-model refinements (nearest-per-class)
