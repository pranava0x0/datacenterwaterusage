# Error Log

Errors encountered during development, scraping, and testing. Each entry includes the date, module, description, and resolution status.

Format:
```
### [2026-12-25] Empty monitor responses replaced usable baselines
- **Module:** `scrapers/monitors/base_monitor.py`.
- **Root cause:** Code bug. A blank HTTP response or script-only HTML normalized to an empty string, which was fingerprinted as a successful observation and replaced the last usable snapshot.
- **Resolution:** Fixed. Empty normalized URL-watch responses enter the existing failure path before state changes. API-backed watches retain valid empty search results. Regression tests cover first observations, existing baselines, persisted CLI state, and recovery. No assertion is made about nonempty error pages.

### [YYYY-MM-DD] Short description
- **Module**: which scraper/extractor/module
- **Error**: error message or traceback summary
- **Context**: what was happening when the error occurred
- **Root cause**: code bug | test bug | infrastructure issue
- **Resolution**: open | fixed (with description of fix)
```

---

### [2026-11-22] VA waterworks reporting monitor watched the Virginia State Bar's Town Hall page
- **Module:** `data/reference/legislation.json` monitor block for "VA DEQ waterworks data-center reporting regulations"; `scrapers/monitors`.
- **Error:** No exception. Weekly sweeps reported "changed" hits whose excerpts mentioned the Virginia State Bar.
- **Root cause:** Data bug. The monitor key used `BoardID=125` (Virginia State Bar). The State Water Control Board is `BoardID=103`.
- **Resolution:** Fixed. The key now points at the 9VAC25-200 chapter page (`chapterid=1911`). The next sweep records a new baseline for that key.

### [2026-11-03] Water supply language selected the industrial sewer reading
- **Module:** Project checker, `refdata/taxonomies.py`.
- **Root cause:** Code bug in the trigger vocabulary. Buying reclaimed municipal wastewater selected the sewer discharge facet, while “discharges to sewer” missed it.
- **Resolution:** Use sewer destination phrases instead of the supply phrase. An external review also found that longer destinations (“goes to the wastewater treatment plant”) were lost between tokens. Python and the browser now share a destination pattern. Coverage includes reclaimed supply, on-site treatment, storm sewers and affirmative sewer discharges.

### [2026-09-26] `_instrument_movement_date` reported movement dated after `today`
- **Module**: dashboard.py `_instrument_movement_date` (used by the States tab's what's-new and the new Overview feed)
- **Error**: `tests/test_overview.py::TestOverviewFeed::test_a_different_today_moves_the_window` — with `today=2026-07-01` the feed listed instruments "moved" on 2026-09-26.
- **Context**: Writing the Overview tab's 30-day feed with a frozen-date test (DESIGN.md §5 requires time-windowed builders to take `today`).
- **Root cause**: Code bug, latent since the function was written. When no timeline event had happened as of `today`, it fell back to `last_verified` without checking that date against `today`, so a re-verification after `today` counted as movement. Invisible in production because builds always pass the real date, which is never before a record's `last_verified`.
- **Fix**: The fallback now applies only when `last_verified <= today`; otherwise the instrument has no movement as of `today`. Code fix; the new Overview test is the regression.
- **Resolution**: Fixed (this session's Overview commit).

### [2026-09-26] Research agent mislabeled the Fort Wayne Phase 3 approval as a §401 certification
- **Module**: research deliverable → `data/reference/cwa_investigations.json` (`Google-FortWayneIN-isolated-wetland-permit-2025`)
- **Error**: The movement-sweep agent described IDEM's 2026-09-10 approval as "a further Section 401 Water Quality Certification".
- **Context**: Integrating the agent's `updates` list. A §401 certification implies a federal §404 nexus, which would have contradicted the case's whole point (isolated wetlands outside post-Sackett federal jurisdiction).
- **Root cause**: Data error in agent output, caught by the main-session re-check (one WebSearch): coverage says a state permit for "forested, isolated wetlands".
- **Fix**: Recorded as a state isolated-wetland permit; `test_september_26_corrections_hold` asserts "401" never enters the case's summary.
- **Resolution**: Fixed before integration.

### [2026-09-21] URL spot-check loop used zsh's read-only `status` name
- **Module**: source-URL verification command
- **Error**: `zsh: read-only variable: status`
- **Context**: Expected one HTTP code per newly added source; the loop stopped before fetching any URL.
- **Root cause**: Verification-command bug — `status` is a reserved zsh parameter, not a project-code or data failure.
- **Resolution**: Fixed in the next command by using the task-specific name `http_code`; use that pattern in future zsh loops.

### [2026-08-24] Incoming research records violated three legislation.json schema gates
- **Module**: tests/test_dashboard.py::TestLegislationTracker, data/reference/legislation.json
- **Error**: `test_enacted_bills_are_verified` (US NDAA FY2026 Sec. 1531, VA DEQ Eastern Virginia groundwater study — `status: enacted` with `verified: false`), `test_timeline_entries_dated_and_labeled` (WRDA 2026 timeline used month-only `2026-07` dates), `test_public_sentiment_is_nontrivial_paragraph` (NDAA Sec. 1531, US H.R. 2940, SC S. 724 under the 80-character floor).
- **Context**: Merging the Spec D state/local research sweep's seven new policy instruments. The research agent had flagged all three records as medium-confidence, so the failures were the schema gates doing their job rather than a code fault.
- **Root cause**: Data bug in the incoming payload — the corpus's fail-closed rule is that nothing may be recorded as enacted without primary-source verification, timelines carry full `YYYY-MM-DD` dates, and `public_sentiment` is a paragraph rather than "Not yet characterized".
- **Fix**: Verified all three against primary/near-primary sources rather than downgrading the records. Sec. 1531 confirmed via CRS IF13197 and P.L. 119-60 (enacted 2025-12-18); WRDA 2026's H.R. 9497 confirmed ordered reported by the House T&I Committee 66-0 on 2026-07-14 (committee press release); the VA DEQ study confirmed via Virginia Mercury and WAVY, including its 2024 statutory mandate and the per-region sustainable maxima. Each record's `status_detail` now names what remains unread (enrolled-bill text, committee-report language, the DEQ report PDF — deq.virginia.gov is WAF-blocked). Short sentiment paragraphs were rewritten with what the sourcing actually supports.
- **Resolution**: Fixed. 726 tests green before the States & Localities work began.

### [2026-02-26] test_pdf_extractor failures — broken cryptography/pdfminer chain in dev environment
- **Module**: tests/test_pdf_extractor.py
- **Error**: `pyo3_runtime.PanicException: Python API call failed` inside `cryptography/exceptions.py`, triggered by `pdfminer → pdfplumber` import chain. Stderr shows `ModuleNotFoundError: No module named '_cffi_backend'`.
- **Context**: Discovered when running full test suite after adding new scrapers (2026-02-26). All 4 failing tests call `pdfplumber` which imports `pdfminer` which imports `cryptography`, which panics due to conflicting `cffi`/Rust bindings between system and pip-installed packages.
- **Root cause**: Infrastructure issue — `pip install pdfplumber` installed a newer version of `cryptography` that conflicts with the system's `python3-cryptography` package. The Rust extension `_cffi_backend` cannot load because `cffi` is missing from the pip environment.
- **Affected tests**: `test_extract_text_nonexistent_file`, `test_extract_text_empty_file`, `test_extract_tables_nonexistent_file`, `test_extract_tables_returns_list`.
- **Not a regression**: These tests were already failing before the 2026-02-26 changes. All 140 other tests pass cleanly.
- **Resolution**: Open. Fix by creating a virtualenv with consistent package versions (`pip install -r requirements.txt` in a fresh venv), or use `--ignore=tests/test_pdf_extractor.py` in CI until the environment is resolved.

### [2026-02-26] BaseScraper.run() used `url` as doc_id — wrong for multi-doc page scrapers
- **Module**: scrapers/base.py, scrapers/virginia/fairfax_water.py, scrapers/virginia/loudoun_acfr.py
- **Error**: `AssertionError: assert 1 == 0` in `test_fairfax_water.py::test_run_skips_already_fetched`. The scraper returned 1 result despite the record being pre-marked as fetched.
- **Context**: BaseScraper.run() used `meta.get("url") or meta.get("id", "")` as the state key. For page-based scrapers (Loudoun ACFR, Fairfax Water), `url` is the listing page URL (same for all records from that page). When 10 annual reports come from one page, all would share the same doc_id and only the first would be scraped on re-runs.
- **Root cause**: Code bug in `scrapers/base.py` — priority order wrong. The `id` field is always more specific than the page `url`.
- **Fix**: Changed to `doc_id = meta.get("id") or meta.get("url") or ""`. One-line change; `id` (specific per document) now takes priority over `url` (page-level).
- **Commit**: See 2026-02-26 commit.
- **Resolution**: Fixed.

### [2026-02-26] `_YEAR_RE` with `\b` didn't match year in `ACFR2024Final.pdf` style filenames
- **Module**: scrapers/virginia/loudoun_acfr.py, scrapers/virginia/fairfax_water.py
- **Error**: `AssertionError: assert None == '2024'` in `test_loudoun_acfr.py::test_year_from_url_path`.
- **Context**: The regex `r"\b(20\d{2})\b"` requires word boundaries. In `"ACFR2024Final"`, the year `2024` is flanked by letters (`R` and `F`) which are word characters, so `\b` does not fire.
- **Root cause**: Test bug masked a code issue. The regex was too strict for realistic filenames where years are concatenated with text.
- **Fix**: Changed regex to `r"(20\d{2})(?!\d)"` — no leading boundary required, negative lookahead prevents matching inside larger numbers. Applied to both scrapers.
- **Resolution**: Fixed.

### [2026-02-23] test_gpd_match failed — "cooling operations" not in cooling keyword group
- **Module**: tests/test_keyword_matcher.py
- **Error**: `AssertionError: assert 'cooling' in {'water_volume': ['gallons per day']}` — test expected "cooling operations" to match the `cooling` keyword group, but the group only contains "cooling tower", "evaporative cooling", and "chiller".
- **Context**: Initial test run after building the keyword matcher. The test text said "cooling operations" but no keyword pattern matches the generic word "cooling" alone.
- **Root cause**: Test bug — the test used an input ("cooling operations") that doesn't match any keyword pattern. The production code was correct.
- **Resolution**: Fixed — changed test text from "cooling operations" to "cooling tower operations" which correctly matches the `cooling` keyword group. 34/34 tests now pass.

### [2026-02-23] Python 3.9 TypeError with `str | None` union syntax
- **Module**: storage/state_manager.py, scrapers/base.py, utils/browser.py, and 12 other files
- **Error**: `TypeError: unsupported operand type(s) for |: 'type' and 'NoneType'` — Python 3.9 does not support the `X | Y` type union syntax introduced in Python 3.10.
- **Context**: Running `python main.py --help` on macOS with system Python 3.9.6. The `str | None` annotations in function signatures caused import-time failures.
- **Root cause**: Code bug — used Python 3.10+ type syntax without ensuring compatibility with the project's Python 3.9 runtime.
- **Resolution**: Fixed — added `from __future__ import annotations` to all 15 affected files. This makes all annotations strings (PEP 563) and avoids runtime evaluation of the `|` operator. CLI and all 34 tests pass.

### [2026-02-23] False positive company name matching — substring "AWS" found in "LAWSON"
- **Module**: scrapers/virginia/deq_arcgis.py, scrapers/virginia/deq_vpdes_excel.py
- **Error**: ArcGIS scraper returned 5 false positives (e.g., "LAWSON INDUSTRIES" matched "AWS", "METALSMITH CO" matched "META") because the matching used `company in fac_upper` substring checking.
- **Context**: First live pipeline run with `--limit 5` on `va_deq_arcgis`. All 5 returned records were false positives.
- **Root cause**: Code bug — naive substring matching (`company in fac_upper`) has no word boundary awareness.
- **Resolution**: Fixed — created `utils/matching.py` with word-boundary regex (`\bAWS\b`) via `is_facility_match()`. Updated both `deq_arcgis.py` and `deq_vpdes_excel.py` to use it. Also added "Vadata", "Vadata Inc" to known_companies in config.py. Regression tests added in `tests/test_matching.py`.

### [2026-02-24] DEQ VPDES page returns 403 — IP rate-limited by WAF
- **Module**: scrapers/virginia/deq_vpdes_excel.py
- **Error**: `HTTPStatusError: Client error '403 Forbidden'` for `https://www.deq.virginia.gov/permits/water/surface-waters-vpdes`. Both httpx and Playwright headless get blocked.
- **Context**: After multiple requests to the DEQ site during pipeline development/testing, the WAF (web application firewall) started returning 403 for all requests from this IP. Even sync httpx with browser-like headers gets blocked.
- **Root cause**: Infrastructure issue — WAF rate-limiting triggered by repeated requests during development.
- **Resolution**: Open — temporary IP block. The scraper design is correct (HTTP-first with Playwright fallback). Will resolve on its own once the rate limit expires. Consider adding longer backoff delays or proxy support for production use.

### [2026-02-24] No water data in any Columbus Legistar downloaded documents
- **Module**: scrapers/ohio/columbus_legistar.py, data analysis
- **Error**: All 10 downloaded documents (5 PDFs, 4 Excel, 1 Word) from Columbus City Council contained zero water-related terms. Searched for: water, gallon, gpd, gpm, cooling, discharge, effluent, consumption, withdrawal, evaporation, wastewater, stormwater, mgd.
- **Context**: Auditing collected data to find water usage metrics. The Legistar scraper matched on `substringof('data center', MatterTitle)` which returned contracts for Columbus's own municipal IT "Data Center West" — UPS battery replacements, janitorial services, alarm monitoring, server maintenance.
- **Root cause**: Data source mismatch — Columbus Legistar legislation about "data center" refers to the city's internal IT data center, not commercial hyperscale data center facilities. These are municipal IT infrastructure contracts with no relevance to water consumption.
- **Resolution**: Noted — the Columbus Legistar scraper works correctly but this data source does not contain water usage data for commercial data centers. Consider adding more targeted search terms (e.g., "water service agreement", "cooling tower") or deprioritizing this scraper for water-specific queries.

### [2026-02-24] VA DEQ ArcGIS layer 119 contains no water volume/flow data
- **Module**: scrapers/virginia/deq_arcgis.py, API investigation
- **Error**: The ArcGIS VPDES Outfalls layer (MapServer/119) returns only spatial/permit metadata fields (FAC_NAME, VAP_PMT_NO, OUTFALLNO, VAP_TYPE). No numeric flow, discharge, volume, GPD, or MGD fields exist in this layer. The `_extract_metrics_from_attrs()` method always returns None.
- **Context**: Investigated all 230+ layers on the VA DEQ EDMA MapServer for DMR data. Checked layers 119 (VPDES Outfalls), 303 (Stormwater), 188-193 (VWP), 311-312 (VWP SSWD). All are spatial/location layers with permit metadata only.
- **Root cause**: Data source limitation — Virginia DEQ does not expose DMR (Discharge Monitoring Report) flow data through ArcGIS REST services. DMR data lives in DEQ's internal CEDS database and is submitted to EPA's federal ICIS-NPDES system.
- **Resolution**: Fixed — built EPA ECHO DMR scraper (`scrapers/epa_echo_dmr.py`) which accesses the federal ECHO system that receives DMR data from all states. The ArcGIS scraper remains useful for permit discovery and facility location data.

### [2026-02-24] Amazon VA permits are stormwater-only — no flow measurements
- **Module**: scrapers/virginia/deq_arcgis.py, API investigation
- **Error**: All 5 Amazon permits found via ArcGIS (VAR052461, VAR052418, VAR052420, VAR052421, VAR052422) have permit type `SWI_GP` (Stormwater Industrial General Permit). These monitor only Total Suspended Solids, Nitrogen, and Phosphorus — not water flow. No flow parameter (50050) exists on these permits.
- **Context**: Data centers in Virginia typically discharge cooling water blowdown to the municipal sewer system (e.g., Loudoun Water), not directly to surface waters. Individual data center facilities therefore do not hold their own VPDES discharge permits with flow data.
- **Root cause**: Data model insight — tracking water consumption at individual data centers requires monitoring the receiving wastewater treatment plants (e.g., Broad Run WRF, VA0091383) rather than the data center facilities themselves.
- **Resolution**: Fixed — the EPA ECHO DMR scraper targets treatment plant permits that serve data center corridors. Target permits configured in `config.py` under `epa_echo_target_permits`.

### [2026-02-24] EPA ECHO get_effluent and get_facility_info endpoints return HTTP 500
- **Module**: scrapers/epa_echo_dmr.py
- **Error**: `RetryError[HTTPStatusError 500]` from `eff_rest_services.get_effluent` and `cwa_rest_services.get_facility_info` for all tested permit IDs (VA0091383, VA0024988, OH0024651, OH0028061). The `get_qid` endpoint also returns 500.
- **Context**: Initial EPA ECHO scraper used the primary REST API endpoints documented at echo.epa.gov/tools/web-services. These main endpoints appear to have reliability issues or require parameters not documented in the public API.
- **Root cause**: API limitation — the primary ECHO REST endpoints (`get_effluent`, `get_facility_info`, `get_qid`) are unreliable. However, the chart/download endpoints work consistently.
- **Resolution**: Fixed — switched to `eff_rest_services.get_summary_chart` (for facility info) and `eff_rest_services.download_effluent_chart` (for DMR CSV data). These endpoints return complete data reliably. The CSV contains 64 columns per record with full DMR values, limits, and violation data.

### [2026-06-24] legislation.json new entries: timeline and general_principles format errors
- **Module**: dashboard.py `_build_timeline_html`, `_build_principles_html`
- **Error**: `AttributeError: 'str' object has no attribute 'get'` in `_build_timeline_html` (line ~1276) and `_build_principles_html` (line ~1339) when running `python3 build_site.py`.
- **Context**: Adding 8 new bills to `data/reference/legislation.json` during a legislation expansion pass. The new entries used incorrect field formats — `timeline` as a dict (`{"introduced": "2026-06-09"}`) instead of a list of event objects (`[{"date": "...", "milestone": "..."}]`), and `general_principles` as a list of strings instead of a list of `{tag, note}` dicts.
- **Root cause**: Data bug — new legislation entries didn't match the format of existing entries. Should inspect existing bills before adding new ones.
- **Next time**: Before adding legislation.json entries, check one existing bill's `timeline` (list of `{date, milestone, detail?}`) and `general_principles` (list of `{tag, note}`) structure. The formats are not self-evident from field names alone.
- **Resolution**: Fixed — converted all 8 new bill entries to correct list format for both fields. `python3 build_site.py` and 466 tests pass after fix.

### [2026-06-01] EPA ECHO NAICS facility search returns HTTP error for VA and OH
- **Module**: scrapers/epa_echo_naics.py
- **Error**: `RetryError[<Future ... raised HTTPStatusError>]` from the ECHO facility-search call for both `state=VA` and `state=OH` (NAICS 518210). After tenacity retries, the search returns 0 facilities and the scraper writes no records (`total_facilities=0`).
- **Context**: Live data-fetch attempt during the 2026-06-01 maintenance pass (`python main.py --scraper epa_echo_naics --limit 3`). Each state search ran ~12–16s before exhausting retries.
- **Root cause**: Infrastructure issue — same family of ECHO REST reliability problems documented in the 2026-02-24 entry (primary ECHO endpoints intermittently return 5xx). Not a code regression; the scraper's retry/backoff behaved correctly and degraded to an empty result.
- **Resolution**: Open (transient upstream). Retry later; if it persists, mirror the DMR-scraper workaround and move NAICS discovery onto a chart/download-style endpoint, or fall back to the EPA Envirofacts FRS_NAICS REST API (already noted in backlog as the FRS Cross-Reference module). The same-day `va_deq_arcgis` run succeeded (3 Amazon VPDES outfall records), so the VA DEQ ArcGIS host was unaffected.

### [2026-07-02] Legislation theme grid rendered 0 for 5 of 6 cards — hardcoded tags drifted from the closed taxonomy
- **Module**: dashboard.py `LEGISLATION_THEME_DEFINITIONS` / `_build_legislation_themes_html`
- **Error**: No exception — silent data-quality failure. The legislation tab's 6-card theme grid showed `26 / 0 / 0 / 0 / 0 / 0` while the dataset actually held 22 cost-allocation, ~21 permit/moratorium, 11 preemptive-review, and 7 subsidy-condition bills. Caught by user review of a screenshot, not by tests.
- **Context**: Each theme card counted bills by matching a single hardcoded `tag` against `general_principles` tags. Five of the six hardcoded tags did not exist in the closed 13-value taxonomy (`LEGISLATION_PRINCIPLE_DESCRIPTIONS`) — three were invented labels ("Environmental Review", "Technology Mandate", "Consumer Protection"), one was a pure case mismatch ("Cost Allocation" vs "Cost allocation"), and one taxonomy concept spanned two tags the card ignored.
- **Root cause**: Code bug (with a test gap). The theme grid restated taxonomy values as string literals instead of referencing the taxonomy, so the two could drift independently. The existing test (`test_legislation_themes_panel_embedded`) only asserted that 6 cards render — never that any count was nonzero or that theme tags exist in the taxonomy.
- **Next time**: When a UI element aggregates a closed vocabulary, define it as *sets of taxonomy keys* and test (a) subset-of-taxonomy and (b) every aggregate is nonempty against real data. A hardcoded string that mirrors an enum is a drift bug waiting to render as a silent zero.
- **Resolution**: Fixed (commit on claude/awesome-austin-4fd613, 2026-07-02) — themes now declare `tags: (taxonomy keys...)`, counts aggregate unique bills across the tag set, and `TestLegislationThemeGrid` enforces taxonomy membership, nonzero coverage, and exact rendered counts. Grid now shows 33/11/19/22/24/7. Code fix + test fix.

## 2026-10-08 — recent_news date format (data entry, fixed immediately)

- **Where:** `tests/test_dashboard.py::TestLegislationTracker::test_recent_news_items_well_formed`, after recording the Ohio EPA OHD000001 withdrawal in `legislation.json`.
- **Error:** a `recent_news` item carried `"date": "2026-07"` (the source gave only a month); the schema requires `YYYY-MM-DD`.
- **Root cause:** data-entry error (not a code or test bug) — the test is right.
- **Fix:** dropped the month-only item and kept the dated ABC6 report (2026-07-21). No code change.

## 2026-10-08 — node parity tests fail on Linux CI: "Argument list too long"

- **Where:** `tests/test_precedent.py::test_page_script_matches_the_engine_on_a_fixture` and `::test_page_parser_matches_on_edge_cases`, CI run 37876862816 (Python 3.12, ubuntu).
- **Error:** `OSError: [Errno 7] Argument list too long: 'node'`.
- **Root cause:** test bug. The harnesses passed the whole project-data payload (~380 KB) as one argv string; Linux caps a single argument at 128 KB (`MAX_ARG_STRLEN`), macOS does not, so it passed locally.
- **Fix:** the payload is written to a temp file and the harness reads it with `fs.readFileSync`, as the DOM test already did. Test fix only.
