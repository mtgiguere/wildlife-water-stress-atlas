# Wildlife Stress Atlas — Backlog & Status

> **How to use this file:** phases are ordered — do them top-down. Each is
> independently shippable and follows strict TDD (RED first — see
> `docs/TDD_CONTRACT.md`). The target design is `docs/ARCHITECTURE.md`.
> **Update the "Current status" block and the checkboxes as you go**, so any
> future session can pick up cold.

---

## ⚠️ Current status — 2026-08 (data-honesty pass; **shipped data is now STALE**)

Branch `feat/settlement-names`. Five fixes landed, all RED-first, 829 tests /
99% coverage / lint clean. They came out of a review of whether it is valid to
score a historic occurrence against present-day layers — the answer turned up
several larger problems in the same family: **we were scoring things we had no
data for.**

1. **GBIF fetch restricted to Africa** (`continent=AFRICA`). The query was
   global while every layer is Africa-only. Also brings wide-ranging species
   under the offset cap: *Phoenicopterus roseus* is 554,418 records globally
   but 53,073 in Africa. `prefetch_gbif.py` and `ingest/gbif.py` now build
   queries through one shared `build_search_params`.
2. **Paging-wall truncation now raises** (`GBIFTruncationError`). GBIF refuses
   offsets ≥ 100,000, so both loops silently stopped there — this is how the
   flamingo cache froze at 99,900 (18%) while looking complete.
   `finalize_from_checkpoint` documented that workaround; it is now marked
   resume-after-interruption only.
3. **Out-of-extent occurrences are UNCOVERED, not scored** (`within_layer_extent`).
   Measured on the shipped layers: **water 81.7% covered** (flamingo 65.9%,
   clawed frog 32.1%), **settlements 50.9%** (buffalo 77.3%, elephant 87.4%,
   flamingo 7.7%). So roughly half of every `settlement_threat_score` ever
   exported was an invented zero, and the two non-endemic species' aggregates
   were driven by invented water scarcity.
4. **`month` carried through to the map layer.** GBIF ships it on ~all records
   and it was already in every cached gpkg; five export scripts each dropped it
   via their own hardcoded column list. Now one `OCCURRENCE_COLS` with a drift
   guard. This is the temporal key the seasonal-water work needs.
5. **Water scored by source dependability.** Every plugin already had expert
   `type_weights` (elephant: river 1.0, pan 0.4; frog inverts it — wetland 1.0,
   river 0.6), validated and read by `get_water_type_weights`, and consumed by
   nothing. Now `add_distance_to_water` carries `water_type` (as roads always
   carried `road_class`) and `ResourceStressor` shrinks the usable threshold:
   `min(dist / (weight × threshold), 1)`.

### 🔴 Blocking follow-ups (do these before trusting any number on the map)

- [ ] **Re-fetch GBIF** (`python scripts/prefetch_gbif.py --force`). Every cache
      predates the Africa filter AND the truncation guard. Expect flamingo to go
      99,900 → ~53k *complete* instead of 18% of a global slice, and clawed frog
      to shed its European/American invasive range.
- [ ] **Regenerate all exports + `stress_gbif_*`.** The committed GeoJSON was
      produced by the old pipeline and reflects NONE of the five fixes.
      Every published stress figure is currently stale.
- [x] **STRESS view renders uncovered occurrences as NO DATA grey** (branch
      `fix/stress-null-aggregate-grey`). It was worse than "would hit the
      interpolate": "Total" re-aggregates live, and `scenarioAggregate` /
      `scenarioAggExpr` coerced an all-null feature to **0 → painted green and
      tooltipped "NONE (0%)"** — the invented zero again, client-side. Colouring
      by a single stressor sent the null into `interpolate`, which errors and
      paints Mapbox's default **black** (≈ invisible). Now: `scenarioCoveredExpr`
      gates the ramp (any *enabled* stressor non-null; weight ignored — 0% is a
      measured, mitigated zero), `stressColorBy` gates on null, the total is
      `null` not 0, tooltip says NO DATA, legend has a No-data swatch.
      `NO_DATA_COLOR #8F9BA6` replaces the unused near-invisible slate.
      SwiftShader guards check grey vs green (chroma) AND grey vs black (luma).
- [x] **ROADS / SETTLEMENTS views no longer invent zeros for uncovered
      occurrences** (branch `fix/threat-exports-coverage`, stacked on the grey
      fix). `compute_road_threats` / `compute_settlement_threats` now apply
      `within_layer_extent`: out of extent, score + distance + class are all
      null (the distance only measured where the data stops). An EMPTY layer
      used to crash the export (`KeyError: nan` in the scorer); it now covers
      nothing. Frontend: both threat ramps reuse `stressColorBy`'s null gate
      (they were byte-identical to the stress ramp), tooltips say NO DATA
      instead of `|| 0` → NONE, both legends have the No-data swatch. Side
      effect: `build_stress_from_scores`' docstring claim ("identical to
      compute_species_stress") is now true for roads/settlements.
- [x] **POINTS (water) view no longer scores occurrences outside the water layer**
      (branch `fix/points-water-coverage`). For a RESOURCE the gap was worse than
      an invented zero: it inverted into *maximum scarcity*. `KNN_QUERY` now
      returns `covered` (SQL form of `within_layer_extent`; an integration test
      holds the two together), `water_type` and `month`; the pure `score_water`
      nulls uncovered rows and applies type weights.
      `rescore_water_with_added_source` keeps nulls null and weights by the nearer
      source's type. Frontend: null level → NO DATA grey (was cyan), tooltip and
      legend say so, and a 0 m distance reads "0.0 km" instead of "—".
      Measured share at high water stress, before → after (of covered):
      flamingo 41.2% → 14.7%, clawed frog 85.1% → 55.3%.
- [x] **HydroRIVERS is part of the scoring water layer** (branch
      `feat/hydrorivers-water-layer`). `scripts/build_scoring_water.py` writes
      `data/processed/water_scoring.gpkg` (base + 1.5M HydroRIVERS segments,
      gitignored); `load_postgis.py` and `export_stress.py` both read it, so POINTS
      and STRESS score against the same water. The 2026-07 HydroRIVERS run was a
      one-off no script reproduced; without it croc reads 54% high and hippo 51%.
      Scoring no longer reads `water_africa_simplified.gpkg` directly: that is the
      browser display layer. Measured with all fixes: croc and hippo 0.1% high,
      flamingo 12.1%, clawed frog 13.5%, reed frog 41.2%.
      Next: re-fetch GBIF, reload its tables, regenerate.
- [x] **Wetlands, floodplains, pans and saline lakes are scored** (branch
      `feat/scoring-seasonal-water`). The scoring layer now starts from the full
      `water_africa.gpkg` (2.4M features with HydroRIVERS). Each occurrence is
      scored on the best source its species can USE (smallest distance / weight
      over `accessible_types`), in both POINTS (SQL) and STRESS (GeoPandas); an
      integration test holds the two together and a Hypothesis property test pins
      "adding water never raises stress". Before, `accessible_types` was ignored
      and the raw nearest source won. Share at high water stress: reed frog
      41.2% → 18.9%, clawed frog 13.5% → 8.5%, flamingo 12.1% → 11.0%.

- [x] **Lakes restored, and species can set water minimums** (branch
      `feat/usable-water-limits`). Freshwater lakes and reservoirs (Victoria,
      Tanganyika, Malawi, Kariba…) were in no scoring layer: GLWD class 1 was left
      out for Natural Earth lakes that nothing loaded. Water params now take optional
      `min_flow_m3s`, `min_area_km2` and `min_months_water`; hippo and crocodile use
      0.1 m³/s as an unreviewed placeholder. GLWD class 32 is its own `salt_pan`
      type, so `pan` means fresh. `source` / `validated` are checked and shown in
      Streamlit. On a fixed sample of up to 1,500 records per species, mean stress moved: hippo
      0.056 → 0.099, crocodile 0.044 → 0.067, flamingo 0.182 → 0.137. Elephant did
      not move (0.004): see Phase D. The published map data is NOT regenerated.
- [ ] **Water salinity as a measured value** (`max_salinity`). Needs a dataset.
      Frogs are the main case: river mouths and mildly salty wetlands count as
      fresh today. Apply it as a hard cutoff ("a cliff, not a line").
- [x] **Seasonal rivers** (branch `feat/river-seasonality`). `HydroRivers` marks a
      river seasonal when GIRES (Messager et al. 2021) gives it a 50%+ chance of
      stopping for 30+ days a year, or when its average flow is zero. 63% of the
      segments GIRES covers are. The base layer's 688 Natural Earth rivers, all labelled
      year-round (the Limpopo too), are no longer scored. No species asks for year-round water yet, so no
      score changes until dry-season scoring.
- [ ] **Check HydroLAKES** for lake volume and depth.
- [x] **Geofabrik downloads work again.** Each country moved into its own folder, so
      every road and settlement download returned 404.
- [x] **CI covers the boundaries:** real PostGIS, Mapbox browser and visual tests,
      locked versions, a weekly run with live provider checks, a Ruff commit hook,
      and the eight rules in `CLAUDE.md`.
- [x] **Failures no longer look like missing threats** (branch
      `fix/incomplete-downloads`). A country that cannot be downloaded or read stops
      `fetch_road_data.py` and keeps the old files; the four export scripts and
      `prefetch_gbif.py` finish the other species, then fail naming the ones that did
      not work. `prefetch_gbif.py --force` keeps the old sightings until the new ones
      are complete.
- [ ] **21 African countries with sightings have almost no road data**, so 8,863 of
      127,479 sightings (7%) are measured against roads in other countries, mostly
      reading "no threat". Benin (5,360) is the largest. Cameroon is in
      `TARGET_COUNTRIES` but its download was silently lost; the other 20 were not listed
      until `feat/all-african-countries`. `within_layer_extent` is a bounding box and
      cannot see these holes. Closes when the layers are re-fetched (about 22 GB). Settlements currently cover 6 countries
      (33,771 sightings without).
- [x] **Animal values live only in the animal files** (branch
      `fix/species-values-in-config`). Scoring already read every number from the
      plugins. The map's group labels moved into a required `group` field, the
      elephant defaults left the Streamlit code, and `tests/test_engine_is_species_agnostic.py`
      fails if a species name, icon or data file is written into code. Also fixed:
      Streamlit showed the previous species' totals and chart under the one just
      selected, and `species_config.json` had fallen behind the plugins.
- [ ] **Settings nothing uses:** `daily_range_m` and `icon_url` are required and
      checked in every animal file, but no code reads them. Use or remove.
- [ ] **Three old elephant-only scripts** (`load_data.py`, `plot_elephants.py`,
      `check_count.py`) are outside the pipeline. `plot_elephants.py` ignores the water
      type weights, so its scores differ from the map's. Remove or make general.
- [ ] **`AFRICA_BBOX` is written out six times with two different values** (south edge
      -35 or -40, north 38 or 40). Keep one.
- [ ] **Streamlit browser tests are out of date.** They expect the old elephant-only
      app; it now opens on Cheetah. Update them, then decide whether CI runs them (they
      need the Git LFS data files).
- [ ] **One scoring path.** POINTS (SQL) and STRESS (GeoPandas) still implement the
      water rule twice; `tests/test_postgis.py` compares them until they merge.

### 🟡 Open expert decision (do not guess — see ResourceStressor docstring)

Water reliability is applied as **effective distance**, not as a **floor**.
Measured both against the real layer: the floor form `1 − w(1 − scarcity)` makes
zero water stress *unreachable*, because 74% of nearest sources are class
`permanent_water` at weight 0.8 — every elephant, including one standing in a
lake, would carry ≥ 0.2 stress and the mean moves 0.100 → 0.233. The shipped
form moves it 0.100 → 0.120 and keeps the zero-stress share at 0.1%.
**Floor semantics genuinely do fit an EPHEMERAL source**, but the honest input
for that is the per-feature `permanence` / `months_water` the water schema
already carries (and still does not use), not a per-type weight that also
encodes suitability. An ecologist should decide.

**⚠️ Tiny HydroRIVERS segments still count as water for nine species.** 45% of
them average under 0.1 m³/s and 10% have zero mean discharge. Only hippo and
crocodile set `min_flow_m3s`; an ecologist should set it for the rest.

### Also worth knowing

- **Seasonality is unused but nearly free.** `permanence`, `reliability` and
  `months_water` are ingested into the water schema (GLWD classes are coded
  12/8/6/4/2 months) and never reach a scorer. `month` is accepted by every
  water source class and does nothing (`water.py:40-43`). With #4 done, both
  halves of the seasonal join now exist.
- **Pseudo-replication in the aggregates.** Unique-coordinate share: clawed frog
  28.6%, flamingo 33.4% (one location repeated 1,164×), giraffe 56.9%; elephant
  is fine at 96.7%. The map is unaffected (co-located dots overplot) but any
  "% of population under high stress" statistic is dominated by a few
  well-birded ponds. Fix is to summarise over unique locations, not raw records.
- **Sampling bias.** 85% of elephant records are iNaturalist research-grade —
  i.e. tourists with phones, on roads, in parks. Distance-to-road is partly
  measuring where observers went.
- **Anachronism is real but small.** Pre-2000 records: elephant 0%, croc 2.0%,
  lion 4.5% — but painted reed frog 16.9% and clawed frog 19.6%. Historical
  layers are worth pulling for the *trend* story (Phase E / "Predict"), not to
  correct the past. Note GHSL gives settlements 1975→ in 5-year epochs and JRC
  Global Surface Water gives monthly water 1984–2021; **roads have no usable
  African history** (GRIP is a single ~2018 snapshot).

---

## Current status — 2026-07 (Phase C essentially done; cutover complete)

**All merged to `main`:** Phase-1 prototype (11 species; water/road/settlement;
Mapbox + Streamlit), the settlements feature (#24), the dependabot bumps, **Phase
A** (species = JSON plugins, #26), **Phase B** (generic kind-aware scoring engine,
#27), and Phase C C1–C5 (stressors-list config, generic export, STRESS view +
per-stressor toggle with a permanent SwiftShader visual guard, stressor-TYPE
plugins). `main` is green with the full extensible engine.

- **Phase C — scoring CUTOVER complete** on branch `feat/cutover-unify-scoring`
  (off `main`; open for review): the generic engine is now the **sole scoring
  path**. Deleted `analytics/threat_scoring.py` and `scoring.water_stress_score`
  (kept `classify_stress_level`); the export scripts + `water_access` + streamlit
  `stats` all score via `score_stressor` / read params via `get_stressor_params`.
  Removed the `_flatten_stressors` bridge — the **`stressors` list is the single
  config shape** (no flat water_*/road_*/settlement_* keys). The golden
  "reproduces the original scores" guarantee is preserved by a frozen test-only
  oracle (`tests/_scoring_oracle.py`). Config validation was re-pointed to the
  stressors list, preserving all prior guards (incl. class-weight completeness).
  746 tests, 99% coverage, lint clean.
- **Scenario toggles + reweight SHIPPED** (branches merged). Scoring cutover +
  Pages deploy + a mutation audit (with validation-boundary hardening) also merged.
- **Phase C-UI — Mapbox UX overhaul: UI-1…UI-5 DONE** on branch `feat/ui-overhaul`
  (open for review): view-toggle wrap; 0=green dots (grey reserved for no-data);
  time-scrubber overlay defaulting to the last full year of data; searchable,
  realm-grouped species selector; data-driven stressor controls (generated from the
  species' stressor list). `species_config.json` refreshed to the post-cutover shape.
  **UI-6 (settlement backbone-tiering + names) remains — gated on the settlement
  data re-fetch (current data has no names).** See "Phase C-UI" below.
  **Remaining Phase C feature:** species compare mode (gated on a 2nd species' data).
- **Deferred: realm gating** — blocked on marine stressor *types* that don't
  exist yet, and redundant with current validation for the existing (all
  terrestrial/freshwater) species. Revisit when a marine species/stressor lands.
- **STRESS view LIT UP** (branch `feat/stress-data`): committed `stress_gbif_*`
  for all 11 species, built by `build_stress_from_scores` (noisy-OR of the
  committed per-stressor exports — fast, no distance recompute). **Continental on
  water + roads, REGIONAL on settlements** (settlement data still a subset of
  eastern/southern Africa).
- **Water accuracy — HydroRIVERS integrated** (branch `feat/hydrorivers-regen`):
  `add_distance_to_water` indexed (`sjoin_nearest`), `HydroRivers` source (1.5M
  Africa segments), and all water stress regenerated via
  `rescore_water_with_added_source` (new dist = min(old, HydroRIVERS)). Fixed the
  obligate-aquatic false-red: hippo water-HIGH 53%→3.5%, croc 54.5%→0.2%; water-
  independent species unchanged (their stress is real). Residual frog stress is a
  real small-wetland data gap, not an artifact.
- **Data caveat:** the committed settlement GeoJSON is a SUBSET; run the full
  continental fetch + export, then **regenerate `stress_gbif_*`** so its settlement
  dimension is complete (ties to UI-6). (Water is now continental via HydroRIVERS.)
- **Deploy:** a GitHub Pages workflow (`ci/pages-mapbox-deploy`) publishes the
  static Mapbox app; requires Settings → Pages → Source = "GitHub Actions".

**Design decided and locked (do not re-litigate):** stressor **kinds**
(hazard/resource/ambient); **noisy-OR** aggregation `1−∏(1−sᵢ)` as the single
house formula; scores carry **coverage** (no-data ≠ no-stress); plugins are
**JSON**; the scoring engine is **query-shaped**. Rationale in `docs/ARCHITECTURE.md`.

---

## Phase A — Species become plugins  ✅ DONE

Goal: one file per species; dynamic discovery; adding a species = adding a file.
Kept the registry OUTPUT shape identical so scoring/export/frontend didn't change.

- [x] Loader `config/species_loader.py`: discover `species_plugins/*.json`, key by
      `scientific_name`, validate each independently, **skip + log** a malformed
      one (don't crash), reject duplicate names, `transform` hook for coercion.
      (`test_species_loader.py`, 12 tests)
- [x] Plugins are **JSON, not Python** — inert data (safe from contributors),
      machine-generatable (future submission form), portable (frontend/DB/API).
      Ecological rationale promoted from code comments to a `rationale` data field.
- [x] `species_plugins/_template.json` + `README.md` field docs for a non-maintainer
- [x] Migrated all 11 species into `species_plugins/*.json` (rationale preserved)
- [x] Wired `config/species.py` to build `SPECIES_CONFIG` via the loader
      (1021 → 251 lines); public import surface unchanged
- [x] Closed the validation gap: road/settlement fields now validated
      (`_validate_proximity_stressor`); `test_species_config.py` extended
- [x] Golden regression test: loaded registry deep-equals a frozen pre-migration
      snapshot (`test_species_migration.py` + `tests/_species_config_snapshot.py`)
- [ ] `SpeciesConfig` dataclass + `Realm` enum → **moved to Phase B** (see note above)

## Phase B — Stressors become plugins + generic scoring engine  ✅ CORE DONE

Goal: stressor types are kind-aware; the engine aggregates a species' stressors.
Built ADDITIVELY — the engine reads the existing flat config via a builder and
reproduces today's scores; the legacy pipeline (scoring/threat_scoring) is
untouched. All in `analytics/stressors.py` + `analytics/stress_engine.py`.

- [x] `StressorKind` enum (hazard / resource / ambient)
- [x] Reference stressor types: `HazardStressor`, `ResourceStressor`,
      `AmbientStressor` (each owns its kind's math; `score()→Score`)
- [x] `Measurement` abstraction (`FeatureProximity` / `FieldSample`)
- [x] `StressorConfig` (sensitivity, params, `source`, `validated`)
- [x] `Score(value, covered)` + `aggregate_stress` = noisy-OR over covered
      (cumulative, no-data honest) (`test_stress_aggregation.py`, 12)
- [x] Generic engine `score_species_stress(species, measurements)` →
      per-stressor breakdown + noisy-OR aggregate + coverage (`stress_engine.py`)
- [x] **Engine is QUERY-shaped** (per species×location), not batch `export_all()`
- [x] `Realm` enum + `realm` on all 11 plugins + validated (`species.py`)
- [x] **GOLDEN**: engine reproduces road/settlement/water scores EXACTLY for all
      11 species × every class (`test_stress_engine.py`, 148 tests)
- [x] Per-kind behavior tests (hazard decays, resource inverts, ambient ignores
      distance) (`test_stressor_types.py`, 43)

Deferred to Phase C (need the generic path to be the consumer first):
- [ ] `realm` GATING of required stressors — needs the plugin config to move from
      flat fields to a `stressors` list (a marine species then omits road fields).
      Realm is added + validated now; gating lands with that restructure.
- [ ] Migrate consumers (export scripts, frontend) onto the engine, then retire
      the flat fields / legacy scoring functions.

## Phase C — Genericize export + frontend  🟡 IN PROGRESS

Goal: views/legends/export driven by which stressors exist, not hardcoded.
Branch `feat/stressors-list-config`.

- [x] **C1** — plugins → `stressors` list (source of truth); `_flatten_stressors`
      bridge keeps legacy consumers green; engine reads the list.
      (`test_stressors_list_config.py`; golden guards hold)
- [x] **C2** — `compute_species_stress` composes overlap + engine over occurrences
      → per-stressor breakdown + noisy-OR aggregate; golden-verified vs legacy
      pipelines (`scripts/export_stress.py`, `test_export_stress.py`)
- [x] **C3** — generic file-writing export: `export_species_stress` /
      `export_all_stress` write one `stress_gbif_<slug>.geojson` per species with
      per-stressor + aggregate columns (`scripts/export_stress.py`,
      `test_export_stress.py`). (Retiring the special-case export scripts happens
      at cutover, once the frontend reads the generic output.)
- [x] **C4** — stressor-driven map views + legends. ⚑ STRESS view colors
      occurrences by `stress_aggregate` (cumulative noisy-OR) with a per-stressor
      breakdown in the hover tooltip, **plus a "colour by" toggle** to recolor by
      any single stressor's contribution (Total / Water / Roads / Settlements) —
      the map-layer form of the breakdown. DOM e2e tests; **permanent SwiftShader
      visual guards** (aggregate paints + toggle recolors) fed by an INLINE stress
      fixture, so they need no gitignored data file — RED-verified by zeroing the
      dot radii. (`test_mapbox_visual.spec.ts`)
- [x] **C5** — stressor TYPES are plugins: JSON declarations {stressor_id, kind}
      referencing hazard/resource/ambient scorers; `stressor_type_loader.py`
      discovers them (skip+log malformed) and the engine builds STRESSOR_TYPES
      from `config/stressor_plugins/`. Adding a stressor type of an existing kind
      is now one JSON file, no code (demonstrated with a `fences` drop-in). Closes
      the retro gap; golden reproduction holds. (`test_stressor_type_loader.py`, 8)
- [x] **CUTOVER** — the generic engine is the SOLE scoring path. Added
      `score_stressor` (single scalar via the engine); routed the road/settlement/
      water export scripts + `water_access` + streamlit `stats` through it; deleted
      `threat_scoring.py`, `scoring.water_stress_score`, and the `_flatten_stressors`
      bridge; the `stressors` list is now the single config shape (no flat keys) with
      validation re-pointed to it. Golden reproduction preserved by a frozen test
      oracle (`tests/_scoring_oracle.py`). (branch `feat/cutover-unify-scoring`)
- [ ] Species compare mode (Savannah vs Forest elephant)
- [x] **Scenario toggles** — STRESS view "Include" control excludes a stressor and
      re-aggregates the cumulative noisy-OR LIVE (client-side Mapbox expression over
      the enabled per-stressor props; legend + tooltip annotate exclusions). DOM
      e2e + a SwiftShader visual guard (RED-verified). Raised the stress visual
      threshold above the render-noise floor. (branch `feat/scenario-toggles`)
- [x] **Scenario reweight** — per-stressor weight slider (0–100%, default 100)
      beside each include/exclude button; the cumulative total is noisy-OR over
      weightᵢ·stressᵢ, recomputed live (0% == excluded). Models partial mitigation.
      DOM e2e + visual guard; hardened the stress visual guards against SwiftShader
      basemap-dither noise (dense fixtures, glow-hidden dot layer, higher per-pixel
      + footprint thresholds; RED-verified). (branch `feat/scenario-reweight`)

## Phase C-UI — Mapbox UX overhaul  🟡 PLANNED (branch `feat/ui-overhaul`)

Grounded in a review of the live UI (see the discussion 2026-07). Ordering is
flexible; do the quick wins first. **All items are Mapbox-frontend → SwiftShader
visual-guard + DOM-test territory (RED first; measure signal vs noise for pixel
guards — see docs/TDD_CONTRACT.md "Green ≠ Verified").**

- [x] **UI-1 (quick win) — view toggle overflows.** The 5th button (STRESS) is
      clipped off the panel: `#view-toggle` is `display:flex` with **no
      `flex-wrap`**. Add `flex-wrap: wrap`. A primary feature is nearly unreachable
      → highest priority. (DOM test: STRESS button visible/clickable.)
- [x] **UI-2 (quick win) — occurrence dots invisible at 0 stress.** The ramp starts
      at dim slate (`#2A4050`) so a 0-stress animal ≈ invisible on the dark basemap.
      Fix: **0 = green** (green→yellow→red, animal always visible). Keep the honesty
      we built: grey should mean **no-data / uncovered**, NOT zero-stress. Add a
      minimum dot opacity/size floor. **Do NOT steepen the gradient** (that distorts
      the scale) — visibility ≠ steepness; consider a perceptually-uniform ramp.
- [x] **UI-3 — time control is below the fold.** A temporal map hides its time
      slider → the whole temporal story (COVID dip, "data gaps are insights") is
      invisible until you scroll. Lift it out to a **map-overlay scrubber**
      (play + year + slider), top-center (legend owns bottom-left). Frees panel
      height (helps UI-5). **Default year = last FULL year of data =
      `min(latest year present in data, currentYear − 1)`** (data-driven, not the
      current hardcoded 2020 — which is the anomalous COVID-dip year, the worst
      default). Browser `new Date()` is fine here (only workflow scripts are barred).
- [x] **UI-4 — species selector doesn't scale.** Species are plugin-configurable →
      could be hundreds; the grid is already data-driven (`buildSpeciesGrid`) but a
      flat list (left OR right panel) hits a hard ceiling. Build a **search/filter
      box + grouping** (collapse by `realm` or tier — data already present). Cheap at
      11, scales to ~100; virtualization / "browse" modal only at true scale (search
      + group is their foundation, not throwaway). This **replaces** the earlier
      "compact rows / move to right panel" idea (both were flat lists → same wall).
- [x] **UI-5 — stressor controls are hardcoded.** Scenario / colour-by / legend are
      literal `Water/Roads/Settlements` buttons + a fixed `STRESSOR_PROPS` array in
      `index.html`/`app.js`; a 4th stressor plugin silently won't appear. **Generate
      them from the selected species' stressor list** — finishes the Phase-C
      "stressor-driven frontend" goal. Per-species stressor count is BOUNDED (~5–15,
      not hundreds) → dynamic rendering, no search needed. (The global stressor
      catalog, potentially hundreds, is an *authoring* surface — Phase G plugin
      flow — NOT a map-panel concern. Per-stressor *views* like ROADS/SETTLEMENTS
      also needn't multiply: the STRESS view + colour-by already subsumes them.)
- [ ] **UI-6 — settlements are an unlabeled purple blob.** Current data
      (`settlements_points.geojson`, 1351 pts) carries **only `settlement_class` —
      no names** → no name tooltip. Two parts:
      (a) treat like the roads *backbone* — show only cities/towns, size/opacity by
      class so majors anchor and small recede; (b) hover-label / label majors,
      which needs names in the data — see the corrected diagnosis below.
  - [x] **UI-6b code path — names now survive ingestion (2026-07-30).**
        ⚠️ **The earlier premise here was WRONG.** This item claimed names were
        unavailable without a re-fetch, implying the upstream source lacked them.
        It does not: Geofabrik's `gis_osm_places_free` ships **`name` (100%
        populated — 5271/5271 in Lesotho, 393/393 in São Tomé) and `population`**.
        **We were discarding it ourselves, at three independent prune sites:**
        `_filter_settlements` (fetch), `OSMSettlements.load` (ingest normalize),
        and `build_settlement_points` (display subset) — each keeping a hardcoded
        2-column list. A test even *pinned the bug* (`test_osm_settlements_drops_
        non_schema_columns` asserted `name not in columns`); it was deliberately
        rewritten. `name` is now part of the settlements normalized schema
        (null-safe when the source omits it, so the current gpkg still loads).
        Guarded by 9 tests incl. a cross-seam contract test through a real
        GeoPackage and an `@pytest.mark.integration` test pinning the *external*
        Geofabrik fact (TDD_CONTRACT Blind spot A — a self-authored fixture could
        never have caught this). Verified end-to-end on a real download: 8/8
        display settlements labeled, Unicode intact ("São Tomé", "Santo António").
  - [ ] **UI-6b data — re-fetch to populate names.** Still required, but now it is
        **purely a data refresh, no code work**: the persisted
        `africa_settlements.gpkg` was written before name capture (its columns are
        just `[place, geometry]`), so names only appear after re-running the fetch.
        ⚠️ **Cost + risk, measured:** per-country Geofabrik extracts are far bigger
        than the filtered output suggests (Lesotho alone = **302 MB**; 26 countries
        in `TARGET_COUNTRIES`) → multi-GB and hours. `fetch_all_osm_data` writes
        **both** outputs, so it would **overwrite the good 345 MB
        `africa_roads.gpkg`** as well; a partial failure (which is how settlements
        ended up regional in the first place — current bounds are lon 16.5–41.9,
        lat −46.9–4.6, i.e. eastern/southern only, missing Nigeria/Ghana/Ivory
        Coast/Cameroon/CAR/Chad/Sudan/South Sudan/Somalia/Ethiopia) could leave the
        repo worse off than today. **Fetch to a temp path and swap on success, or
        back both gpkgs up first.** Then re-run the settlement export **and
        regenerate `stress_gbif_*`** (ties to the continental data caveat above).
  - Note: `population` is also available upstream if class-based tiering proves too
    coarse for (a) — but it is unreliable (frequently 0 even for real towns), so
    `settlement_class` stays the tiering signal. Not carried through (JIT scope).

## Phase D — Range + grid scoring

**Settled 2026-12-31.** Per animal, in its file: dry-season water limit (elephant
50 km), range distance around sightings (elephant 25 km), optional expert range map. An
animal without a value gets an error or "no data", never another animal's number. Shared:
10 km equal-area grid, which rivers hold water in the driest month, coverage by country.
The map opens on the dry season, with sightings as an overlay.

**Why the dry season comes first:** every river segment is labelled year-round, so a grid
alone changes nothing. Median elephant-range distance to water is 1.0 km counting
everything, 5.9 km with year-round types and rivers >= 1 m3/s, 23.4 km with no rivers
(4,000 random 10 km squares within 50 km of a sighting). The 300 km limit hides the rest.

- [x] River seasonality. GIRES `predprob30`, joined on `HYRIV_ID`, instead of
      RiverATLAS lowest-month flow: on 26 well-known rivers (chosen by us) it was right
      for 25, lowest-month flow for 18. Too kind: see Kruger's rivers below.
- [x] Dry-season scoring (branch `feat/dry-season-scoring`): `dry_season_threshold_m` in
      the animal's file gives `stress_water_dry` in the STRESS export, outside the total.
      Elephant only. On 1,500 random sightings its mean goes from 0.004 (year-round) to
      0.306, median distance from 1.0 to 8.9 km.
- [x] True distances (branch `fix/true-distances`). Water, road and settlement distances
      came off a Web Mercator map, too long by 1/cos(latitude): 6% at Etosha, 10% at
      Kruger, 20% at the Cape. The SQL path measured correctly but picked the nearest
      water in degrees. The test comparing the two only ran at the equator; it now
      includes 34 S. Every published score predates this.
- [ ] Dry-season limits for the other ten species (an ecologist's call; no score until then)
- [ ] Show the dry-season score on the map (needs the exports regenerated)
- [x] Park waterholes (branch `feat/osm-year-round-water`): 2,243 features OpenStreetMap
      marks year-round. Decided 2027-01-01: unmarked water does not count, wells are out.
      Elephant dry-season stress: Etosha 0.94 → 0.41, Hwange 0.65 → 0.31, Kruger 0.29 →
      0.28 (every sighting in each park); 0.306 → 0.263 over the 1,500-sighting sample.
- [x] Checked against GPS-collared elephants (branch `feat/gps-validation`, see
      `docs/VALIDATION.md`). Our rule explains 20% of dry-season drinking periods in
      Etosha and 12% in Kruger; adding unmarked waterholes that have a name, 68% and 52%.
- [x] Small named waterholes count too (branch `feat/count-named-waterholes`, decided
      2027-01-01): 12,597 in all. Elephant dry-season stress: Etosha 0.41 → 0.22, Hwange
      0.31 → 0.17, Kruger 0.28 → 0.12; 0.263 → 0.204 over the 1,500-sighting sample.
- [ ] Test that rule on collared elephants in a third place
- [ ] Unmarked springs (6,700): too few near the tracked elephants to judge
- [x] Rivers wrongly called seasonal (branch `feat/river-gauges`). Measured flow overrules
      GIRES on and near 675 gauged rivers: 1,449 segments became year-round, 612 seasonal.
      Elephant dry-season stress: Kruger 0.12 → 0.10; 0.204 → 0.197 over the sample.
      GIRES is right at about 70% of African gauges it was not trained on.
- [ ] Letaba, Olifants and the Sabie at Skukuza: need South Africa's own flow records
      (dws.gov.za refuses scripted downloads; ask them for the data)
- [ ] Show where unmarked waterholes could change the answer. In Kruger, counting all not
      marked dry would take the elephant from 0.12 to roughly 0.08
- [ ] A file of known pumped waterholes, each with a source. OpenStreetMap marks some as
      drying up that we believe are pumped (Gemsbokvlakte, Olifantsbad)
- [ ] Seasonal water by month (later)
- [ ] Review `type_weights` for the dry season: they partly discount unreliable sources,
      which dry-season scoring has already removed
- [ ] Range per species: derive-from-points default + optional IUCN polygon override
- [ ] Score a grid/surface over the range (not just occurrence points)
- [ ] Surface the confidence/coverage layer on the map (no-data ≠ no-stress, visibly)

## Phase E — Temporal

- [ ] Time-series measurements; per-year stress
- [ ] Trend-based stressors (score from rate-of-change, e.g. rainfall decline) —
      the bridge into the 3-phase roadmap's "Predict"
- [ ] Fix the "current snapshot stamped onto all years" limitation

## Phase F — Infra: render / delivery

- [ ] Mapbox GL JS → MapLibre GL JS (+ an open basemap style; drop the token)
- [ ] Static GeoJSON → PMTiles (rework client filtering to tile attrs / feature-state)

## Phase G — Infra: compute layer  *(gated)*

- [ ] FastAPI + AWS Lambda + PostGIS behind seam 3
- [ ] Plugin submission flow — **REQUIRES a design conversation first**
      (`docs/ARCHITECTURE.md` §11)

---

## Cross-cutting (every phase)

- **TDD**: RED first; golden regression tests at every seam. Field-name drift
  between loader → registry → scoring is the documented bug class this repo was
  burned by — write the contract test before the implementation.
- **Keep the authoring loop fast** (edit file → see it on the map). "Ultimate
  power" for an ecologist is only real if the cycle is seconds, not a 30-minute
  continental re-fetch.
- **Provenance**: every expert value carries `source` + `validated`.
- **JIT scope**: build the seam, implement the local version, don't gold-plate a
  future phase.

## Housekeeping (not blocking the phases)

- [ ] Merge the settlements branch (decide: before or alongside architecture work)
- [ ] Run the full continental fetch + export before shipping settlement data
- [ ] Merge the 4 kosher dependabot PRs
