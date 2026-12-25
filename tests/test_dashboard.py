"""Tests for dashboard data processing and device detection.

Tests cover:
- Flow MGD extraction from metric strings
- Source type classification
- Device detection and chart configuration
- Local context data and household equivalent calculations
- Per-query estimates data integrity
- Edge cases for empty/malformed data
"""

from __future__ import annotations

import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest

from dashboard import (
    DELIVERED_STATUS_COLORS as _DELIVERED_STATUS_COLORS,
    _extract_flow_mgd,
    _file_signature,
    _classify_source,
    compute_household_equivalent,
    load_legislation,
    load_company_water_claims,
    load_cwa_investigations,
    _legislation_rows,
    _legislation_status_summary,
    _cwa_summary,
    _cwa_year_end,
    _cwa_datacenter_insights,
    _build_cwa_case_html,
    _cwa_statute_explainer_md,
    _build_cwa_theories_html,
    _build_bill_card_html,
    CWA_APPLICATION_THEORIES,
    CONTEXT_DATA,
    MASLEY_COMPARISONS,
    PER_QUERY_ESTIMATES,
    SCORECARD_DATA,
    TRANSPARENCY_GAPS,
    TIMELINE_EVENTS,
    CWA_CATEGORY_LABELS,
)
import utils.device as device_mod
from utils.device import (
    MOBILE_MAX,
    TABLET_MAX,
    DeviceInfo,
    DeviceType,
    _classify_width,
    get_chart_config,
    get_device_type,
)


# --- Tests for _extract_flow_mgd ---


class TestExtractFlowMGD:
    def test_standard_mgd_value(self):
        metric = "Flow, in conduit or thru treatment plant: Dmr Value Nmbr: 6.4 MGD"
        assert _extract_flow_mgd(metric) == 6.4

    def test_mgd_with_decimal(self):
        metric = "Flow: Dmr Value Nmbr: 12.53 MGD"
        assert _extract_flow_mgd(metric) == 12.53

    def test_mgd_integer(self):
        metric = "Flow: Quantity Avg: 5 MGD"
        assert _extract_flow_mgd(metric) == 5.0

    def test_no_mgd_in_string(self):
        metric = "Turbidity: Dmr Value Nmbr: .05 NTU"
        assert _extract_flow_mgd(metric) is None

    def test_none_input(self):
        assert _extract_flow_mgd(None) is None

    def test_empty_string(self):
        assert _extract_flow_mgd("") is None

    def test_non_string_input(self):
        assert _extract_flow_mgd(42) is None

    def test_mgd_case_insensitive(self):
        metric = "Flow: 7.1 mgd"
        assert _extract_flow_mgd(metric) == 7.1

    def test_multiple_numbers_takes_first_before_mgd(self):
        metric = "Flow: Permit Limit 11 Actual: 6.4 MGD"
        result = _extract_flow_mgd(metric)
        assert result is not None
        assert result == 6.4

    def test_vectorized_extraction_matches_rowwise(self):
        # load_data() now derives flow_mgd with a single vectorized regex pass
        # instead of .apply(_extract_flow_mgd). This guards parity: the column
        # math must equal the scalar helper for every input shape, incl. NaN,
        # None, no-match, and unparseable captures like "3.2.1 MGD".
        import math
        import numpy as np
        import pandas as pd

        samples = [
            "Flow: 6.7 MGD",
            "12 mgd avg",
            "no metric here",
            "3.2.1 MGD",          # unparseable -> None / NaN
            "0.26 MGD peak",
            "",
            None,
            float("nan"),
            "MGD only",            # keyword but no number
            "1000 gallons",        # number but no MGD
            "  9.9  MGD ",
        ]
        col = pd.Series(samples, dtype="object")
        vectorized = pd.to_numeric(
            col.astype(str).str.extract(
                r"([\d.]+)\s*MGD", flags=re.IGNORECASE, expand=False
            ),
            errors="coerce",
        )
        for raw, vec_val in zip(samples, vectorized.tolist()):
            scalar = _extract_flow_mgd(raw)
            vec_none = vec_val is None or (
                isinstance(vec_val, float) and math.isnan(vec_val)
            )
            if scalar is None:
                assert vec_none, f"{raw!r}: scalar None but vectorized {vec_val}"
            else:
                assert not vec_none and float(vec_val) == float(scalar), (
                    f"{raw!r}: vectorized {vec_val} != scalar {scalar}"
                )


# --- Tests for the file-signature cache key (mtime-based invalidation) ---


class TestFileSignature:
    def test_missing_file_is_zero(self):
        assert _file_signature("/nonexistent/definitely/not/here.json") == (0, 0)

    def test_signature_changes_when_file_changes(self, tmp_path):
        p = tmp_path / "data.json"
        p.write_text('{"a": 1}', encoding="utf-8")
        sig1 = _file_signature(p)
        assert sig1 != (0, 0)
        # Growing the file changes the size component immediately.
        p.write_text('{"a": 1, "b": 2, "c": 3}', encoding="utf-8")
        sig2 = _file_signature(p)
        assert sig2 != sig1, "signature must change when the file content changes"

    def test_signature_stable_for_unchanged_file(self, tmp_path):
        p = tmp_path / "data.json"
        p.write_text('{"a": 1}', encoding="utf-8")
        assert _file_signature(p) == _file_signature(p)


# --- Tests for _classify_source ---


class TestClassifySource:
    def test_echo_dmr(self):
        assert _classify_source("epa_echo_dmr") == "EPA ECHO Flow Data"

    def test_arcgis(self):
        assert _classify_source("va_deq_arcgis") == "Permit Metadata"

    def test_legistar(self):
        assert _classify_source("oh_columbus_legistar") == "Legislative Records"

    def test_acfr(self):
        assert _classify_source("va_loudoun_acfr") == "Financial Reports"

    def test_naics(self):
        assert _classify_source("epa_echo_naics") == "Facility Discovery"

    def test_general_permit(self):
        assert _classify_source("oh_epa_general_permit") == "General Permit Tracker"

    def test_unknown_source(self):
        assert _classify_source("something_else") == "Other"

    def test_none_source(self):
        assert _classify_source(None) == "Other"


# --- Data validation for flow extraction ---


class TestFlowDataValidation:
    """Validate flow extraction against real data patterns from results.csv."""

    REAL_METRICS = [
        ("Flow, in conduit or thru treatment plant: Dmr Value Nmbr: 6.4 MGD", 6.4),
        ("Flow, in conduit or thru treatment plant: Dmr Value Nmbr: 7.3 MGD", 7.3),
        ("Flow, in conduit or thru treatment plant: Dmr Value Nmbr: 6.8 MGD", 6.8),
        ("Flow, in conduit or thru treatment plant: Dmr Value Nmbr: 7.5 MGD", 7.5),
        ("Flow, in conduit or thru treatment plant: Dmr Value Nmbr: 6.3 MGD", 6.3),
        ("Flow, in conduit or thru treatment plant: Dmr Value Nmbr: 5 MGD", 5.0),
    ]

    def test_all_real_metrics_parse_correctly(self):
        """Every real metric from results.csv should parse to expected value."""
        for metric_str, expected_val in self.REAL_METRICS:
            result = _extract_flow_mgd(metric_str)
            assert result == expected_val, (
                f"Failed to parse '{metric_str}': got {result}, expected {expected_val}"
            )

    def test_turbidity_excluded(self):
        """Turbidity records should return None (not flow data)."""
        turbidity = "Turbidity: Dmr Value Nmbr: .05 NTU"
        assert _extract_flow_mgd(turbidity) is None

    def test_flow_values_are_reasonable(self):
        """Extracted flow values should be in a reasonable range for WWTPs."""
        for metric_str, val in self.REAL_METRICS:
            result = _extract_flow_mgd(metric_str)
            assert result is not None
            assert 0 < result < 1000, (
                f"Flow {result} MGD from '{metric_str}' is outside reasonable range"
            )


# --- Tests for device detection ---


class TestDeviceDetection:
    """Test device type classification and breakpoints."""

    def test_breakpoint_values(self):
        assert MOBILE_MAX == 768
        assert TABLET_MAX == 1024

    def test_device_info_construction(self):
        info = DeviceInfo(DeviceType.MOBILE, 375)
        assert info.device_type == DeviceType.MOBILE
        assert info.viewport_width == 375

    def test_device_info_none_width(self):
        info = DeviceInfo(DeviceType.DESKTOP, None)
        assert info.device_type == DeviceType.DESKTOP
        assert info.viewport_width is None

    def test_device_type_is_string_enum(self):
        assert DeviceType.MOBILE == "mobile"
        assert DeviceType.TABLET == "tablet"
        assert DeviceType.DESKTOP == "desktop"

    def test_classify_width_breakpoints(self):
        # Pure classifier — covers every breakpoint boundary exactly.
        assert _classify_width(None) == DeviceInfo(DeviceType.DESKTOP, None)
        assert _classify_width(375).device_type == DeviceType.MOBILE
        assert _classify_width(767).device_type == DeviceType.MOBILE
        assert _classify_width(768).device_type == DeviceType.TABLET  # not < 768
        assert _classify_width(1023).device_type == DeviceType.TABLET
        assert _classify_width(1024).device_type == DeviceType.DESKTOP  # not < 1024
        assert _classify_width(1280).device_type == DeviceType.DESKTOP

    def test_get_device_type_memoizes_after_resolution(self, monkeypatch):
        # Once a real width resolves, get_device_type caches the DeviceInfo and
        # reuses it without re-issuing the JS round-trip on later reruns.
        class FakeState(dict):
            pass

        state = FakeState()
        monkeypatch.setattr(device_mod.st, "session_state", state, raising=False)

        calls = {"n": 0}

        def fake_width():
            calls["n"] += 1
            return 375

        monkeypatch.setattr(device_mod, "get_viewport_width", fake_width)

        first = get_device_type()
        assert first.device_type == DeviceType.MOBILE
        assert calls["n"] == 1
        assert device_mod._DEVICE_CACHE_KEY in state

        # Second call returns the cached value WITHOUT calling get_viewport_width.
        second = get_device_type()
        assert second == first
        assert calls["n"] == 1, "cached path must skip the JS width read"

    def test_get_device_type_does_not_cache_cold_none_frame(self, monkeypatch):
        # The cold-start None frame must NOT be memoized, so detection keeps
        # retrying until a real width arrives.
        state = dict()
        monkeypatch.setattr(device_mod.st, "session_state", state, raising=False)
        monkeypatch.setattr(device_mod, "get_viewport_width", lambda: None)

        info = get_device_type()
        assert info.device_type == DeviceType.DESKTOP
        assert info.viewport_width is None
        assert device_mod._DEVICE_CACHE_KEY not in state, "cold None must not cache"


class TestChartConfig:
    """Test per-device chart configuration."""

    def test_all_device_types_have_config(self):
        for dt in DeviceType:
            cfg = get_chart_config(dt)
            assert isinstance(cfg, dict)

    def test_mobile_charts_shorter(self):
        mobile = get_chart_config(DeviceType.MOBILE)
        desktop = get_chart_config(DeviceType.DESKTOP)
        assert mobile["flow_height"] < desktop["flow_height"]
        assert mobile["heatmap_height"] < desktop["heatmap_height"]

    def test_mobile_hides_legend(self):
        assert get_chart_config(DeviceType.MOBILE)["show_legend"] is False
        assert get_chart_config(DeviceType.DESKTOP)["show_legend"] is True

    def test_config_has_required_keys(self):
        required = [
            "flow_height", "heatmap_height", "source_height", "table_height",
            "font_size", "title_font_size", "legend_y", "marker_size",
            "line_width", "show_legend", "hovermode", "margin",
        ]
        for dt in DeviceType:
            cfg = get_chart_config(dt)
            for key in required:
                assert key in cfg, f"Missing '{key}' in {dt} config"

    def test_tablet_between_mobile_and_desktop(self):
        mobile = get_chart_config(DeviceType.MOBILE)
        tablet = get_chart_config(DeviceType.TABLET)
        desktop = get_chart_config(DeviceType.DESKTOP)
        assert mobile["flow_height"] < tablet["flow_height"] < desktop["flow_height"]
        assert mobile["font_size"] < tablet["font_size"] < desktop["font_size"]


# --- Tests for household equivalent calculation ---


class TestHouseholdEquivalent:
    """Test the household-equivalent conversion used in context cards."""

    def test_standard_calculation(self):
        # 1 billion gallons / (200 GPD * 365) = ~13,699 homes
        result = compute_household_equivalent(1_000_000_000, gpd=200)
        assert result == 13698  # int truncation

    def test_loudoun_data(self):
        """Loudoun ACFR 2023: 1.635B gal should be ~22,000+ homes."""
        result = compute_household_equivalent(1_635_000_000, gpd=200)
        assert 22_000 < result < 23_000

    def test_zero_gallons(self):
        assert compute_household_equivalent(0) == 0

    def test_zero_gpd_returns_zero(self):
        assert compute_household_equivalent(1_000_000, gpd=0) == 0

    def test_negative_gpd_returns_zero(self):
        assert compute_household_equivalent(1_000_000, gpd=-100) == 0

    def test_default_gpd_is_200(self):
        result_default = compute_household_equivalent(73_000_000)
        result_explicit = compute_household_equivalent(73_000_000, gpd=200)
        assert result_default == result_explicit


# --- Tests for context data integrity ---


class TestContextData:
    """Validate the reference data used in Local Context cards."""

    def test_all_regions_have_required_fields(self):
        for key in ("loudoun", "pwc"):
            ctx = CONTEXT_DATA[key]
            assert "label" in ctx
            assert "dc_water_gallons" in ctx
            assert "dc_water_year" in ctx
            assert "utility_total_gallons" in ctx
            assert "avg_household_gpd" in ctx
            assert "source" in ctx

    def test_dc_water_less_than_total(self):
        """Data center water should be a fraction of total utility sales."""
        for key in ("loudoun", "pwc"):
            ctx = CONTEXT_DATA[key]
            assert ctx["dc_water_gallons"] < ctx["utility_total_gallons"]

    def test_percentages_are_reasonable(self):
        """DC share should be between 1% and 50% of total utility sales."""
        for key in ("loudoun", "pwc"):
            ctx = CONTEXT_DATA[key]
            pct = ctx["dc_water_gallons"] / ctx["utility_total_gallons"] * 100
            assert 1 < pct < 50, f"{ctx['label']}: {pct:.1f}% is outside expected range"

    def test_central_ohio_projections(self):
        oh = CONTEXT_DATA["central_ohio"]
        assert oh["projected_dc_mgd_2030"] < oh["projected_dc_mgd_2050"]
        assert oh["projected_dc_mgd_2030"] > 0

    def test_loudoun_water_year(self):
        assert CONTEXT_DATA["loudoun"]["dc_water_year"] == 2023

    def test_pwc_data_center_count(self):
        assert CONTEXT_DATA["pwc"]["dc_count"] == 56


# --- Tests for per-query estimates data ---


class TestPerQueryEstimates:
    """Validate the per-query water estimate data."""

    def test_at_least_three_estimates(self):
        assert len(PER_QUERY_ESTIMATES) >= 3

    def test_all_estimates_have_required_fields(self):
        for est in PER_QUERY_ESTIMATES:
            assert "label" in est
            assert "ml" in est
            assert "source" in est
            assert "note" in est

    def test_all_ml_values_positive(self):
        for est in PER_QUERY_ESTIMATES:
            assert est["ml"] > 0, f"Estimate '{est['label']}' has non-positive ml value"

    def test_range_spans_orders_of_magnitude(self):
        """The whole point is showing the 2000x variance."""
        values = [e["ml"] for e in PER_QUERY_ESTIMATES]
        assert max(values) / min(values) > 100

    def test_estimates_are_sorted_by_ml_when_sorted(self):
        """Verify sorting works for display."""
        sorted_est = sorted(PER_QUERY_ESTIMATES, key=lambda e: e["ml"])
        for i in range(len(sorted_est) - 1):
            assert sorted_est[i]["ml"] <= sorted_est[i + 1]["ml"]


# --- Tests for Transparency Scorecard data ---


class TestScorecardData:
    """Validate the scorecard reference data."""

    def test_at_least_ten_sources(self):
        assert len(SCORECARD_DATA) >= 10

    def test_all_entries_have_required_fields(self):
        required = ["source", "scraper", "disclosure", "geo_resolution", "freshness", "confidence", "notes"]
        for entry in SCORECARD_DATA:
            for field in required:
                assert field in entry, f"Missing '{field}' in {entry.get('source', '?')}"

    def test_valid_disclosure_types(self):
        valid = {"mandated", "voluntary", "inferred"}
        for entry in SCORECARD_DATA:
            assert entry["disclosure"] in valid, (
                f"{entry['source']}: invalid disclosure '{entry['disclosure']}'"
            )

    def test_valid_confidence_levels(self):
        valid = {"high", "medium", "low"}
        for entry in SCORECARD_DATA:
            assert entry["confidence"] in valid, (
                f"{entry['source']}: invalid confidence '{entry['confidence']}'"
            )

    def test_valid_geo_resolution(self):
        valid = {"facility", "county", "state", "national"}
        for entry in SCORECARD_DATA:
            assert entry["geo_resolution"] in valid, (
                f"{entry['source']}: invalid resolution '{entry['geo_resolution']}'"
            )

    def test_valid_freshness(self):
        valid = {"monthly", "quarterly", "annual", "one-time", "irregular"}
        for entry in SCORECARD_DATA:
            assert entry["freshness"] in valid, (
                f"{entry['source']}: invalid freshness '{entry['freshness']}'"
            )

    def test_echo_dmr_is_high_confidence(self):
        echo = [s for s in SCORECARD_DATA if s["scraper"] == "epa_echo_dmr"]
        assert len(echo) == 1
        assert echo[0]["confidence"] == "high"

    def test_no_duplicate_scrapers(self):
        scrapers = [s["scraper"] for s in SCORECARD_DATA]
        assert len(scrapers) == len(set(scrapers))


class TestTransparencyGaps:
    """Validate transparency gap data."""

    def test_at_least_three_gaps(self):
        assert len(TRANSPARENCY_GAPS) >= 3

    def test_all_gaps_have_required_fields(self):
        for gap in TRANSPARENCY_GAPS:
            assert "gap" in gap
            assert "impact" in gap
            assert "status" in gap

    def test_sb553_included(self):
        sb553 = [g for g in TRANSPARENCY_GAPS if "SB 553" in g["gap"]]
        assert len(sb553) == 1

    def test_nda_gap_included(self):
        nda = [g for g in TRANSPARENCY_GAPS if "NDA" in g["gap"]]
        assert len(nda) == 1


# --- Tests for Timeline data ---


class TestTimelineData:
    """Validate timeline event data."""

    def test_at_least_five_events(self):
        assert len(TIMELINE_EVENTS) >= 5

    def test_all_events_have_required_fields(self):
        required = ["date", "year", "label", "category", "detail"]
        for event in TIMELINE_EVENTS:
            for field in required:
                assert field in event, f"Missing '{field}' in {event.get('label', '?')}"

    def test_valid_categories(self):
        valid = {"policy", "data", "research", "legal"}
        for event in TIMELINE_EVENTS:
            assert event["category"] in valid, (
                f"{event['label']}: invalid category '{event['category']}'"
            )

    def test_dates_are_chronological_when_sorted(self):
        sorted_events = sorted(TIMELINE_EVENTS, key=lambda e: e["date"])
        for i in range(len(sorted_events) - 1):
            assert sorted_events[i]["date"] <= sorted_events[i + 1]["date"]

    def test_year_matches_date(self):
        for event in TIMELINE_EVENTS:
            year_from_date = int(event["date"][:4])
            assert event["year"] == year_from_date, (
                f"{event['label']}: year {event['year']} doesn't match date {event['date']}"
            )

    def test_sb553_vote_included(self):
        sb553 = [e for e in TIMELINE_EVENTS if "SB 553" in e["label"]]
        assert len(sb553) >= 1

    def test_multiple_categories_represented(self):
        categories = {e["category"] for e in TIMELINE_EVENTS}
        assert len(categories) >= 3


# --- Tests for the National Legislation Tracker ---

VALID_LEG_STATUS = {"enacted", "introduced", "failed", "unknown"}
VALID_LEG_CONFIDENCE = {"high", "medium", "low"}
VALID_LEG_SCOPE = {"water", "energy"}
VALID_LEG_LEVEL = {"state", "federal", "local"}


class TestLegislationTracker:
    def _bills(self):
        return load_legislation().get("bills", [])

    def test_june_10_2026_bill_additions_present(self):
        # Regression guard for the 2026-06-10 research pass (7 entries),
        # including the first enacted state water-cooling law outside the
        # original set (Idaho) and the first local moratorium besides Loudoun.
        bills = {b["bill_id"]: b for b in self._bills()}
        expected = {
            "ID H 895": "enacted",
            "CO SB26-102": "failed",
            "NY S10642 / A11560": "introduced",
            "WI AB 840 / SB 843": "failed",
            "ME LD 307": "failed",
            "Denver CB 26-0431": "enacted",
            "VA SB 417": "introduced",
        }
        for bid, status in expected.items():
            assert bid in bills, f"missing newly-added bill {bid}"
            assert bills[bid]["status"] == status, bid

    def test_filter_axes_never_empty(self):
        # The client-side filters AND every record by scope, principles,
        # status, and level (sc.some(...) / pr.some(...) in the static JS).
        # A record with an empty scope or principles array would fail every
        # filter combination and be permanently invisible in the UI — so
        # emptiness is a data bug, not a presentation choice. (PR #13 review.)
        from dashboard import LEGISLATION_LEVEL_LABELS, LEGISLATION_SCOPE_LABELS

        for b in self._bills():
            assert b.get("scope"), f"{b['bill_id']}: empty scope hides the card"
            assert b.get("general_principles"), (
                f"{b['bill_id']}: empty general_principles hides the card"
            )
            for s in b["scope"]:
                assert s in LEGISLATION_SCOPE_LABELS, f"{b['bill_id']}: scope {s!r}"
            assert b.get("level") in LEGISLATION_LEVEL_LABELS, (
                f"{b['bill_id']}: level {b.get('level')!r} not filterable"
            )
            assert b.get("status") in ("enacted", "introduced", "failed"), (
                f"{b['bill_id']}: status {b.get('status')!r} not filterable"
            )

    def test_principle_tags_are_canonical(self):
        # Every general_principles tag must be in the canonical taxonomy that
        # powers the summary panel and the principle filter — a typo'd tag
        # would silently vanish from both.
        from dashboard import LEGISLATION_PRINCIPLE_DESCRIPTIONS

        for b in self._bills():
            for p in b.get("general_principles", []):
                assert p.get("tag") in LEGISLATION_PRINCIPLE_DESCRIPTIONS, (
                    f"{b['bill_id']}: unknown principle tag {p.get('tag')!r}"
                )

    def test_principles_summary_invariants(self):
        from dashboard import _legislation_principles_summary

        bills = self._bills()
        rows = _legislation_principles_summary(bills)
        assert rows, "expected a non-empty principles summary"
        ids = {b["bill_id"] for b in bills}
        # Ordered by count desc; every row carries a description and resolvable examples.
        counts = [r["count"] for r in rows]
        assert counts == sorted(counts, reverse=True)
        for r in rows:
            assert r["description"], f"{r['tag']} missing description"
            assert 0 <= r["enacted"] <= r["count"]
            assert 1 <= len(r["example_bills"]) <= 3
            for bid, _status in r["example_bills"]:
                assert bid in ids, f"{r['tag']}: unknown example bill {bid}"
        # A bill tagged N times with the same tag counts once.
        assert max(counts) <= len(bills)

    def test_principles_summary_panel_html(self):
        from dashboard import _build_principles_summary_html, _bill_anchor

        bills = self._bills()
        panel = _build_principles_summary_html(bills)
        assert "Key principles across all bills" in panel
        # Example links are in-page anchors that resolve to real card ids.
        anchors = set(re.findall(r'href="#(bill-[a-z0-9-]+)"', panel))
        assert anchors, "expected example-bill anchor links"
        card_ids = {_bill_anchor(b["bill_id"]) for b in bills}
        assert anchors <= card_ids

    def test_legislation_explainer_covers_vocabulary(self):
        from dashboard import _legislation_explainer_md

        md = _legislation_explainer_md()
        for term in ("Enacted", "Introduced", "Failed", "Federal", "Water",
                     "Principles", "verified"):
            assert term in md, f"explainer missing {term}"

    def test_dataset_loads(self):
        payload = load_legislation()
        assert payload.get("last_updated")
        assert len(payload.get("bills", [])) >= 10

    def test_missing_file_returns_empty(self):
        payload = load_legislation("/nonexistent/legislation.json")
        assert payload["bills"] == []

    def test_required_fields_present(self):
        required = {
            "bill_id",
            "jurisdiction",
            "level",
            "summary",
            "scope",
            "status",
            "source_url",
            "last_verified",
            "verified",
            "confidence",
        }
        for b in self._bills():
            missing = required - set(b)
            assert not missing, f"{b.get('bill_id')} missing {missing}"
            assert isinstance(b["scope"], list) and b["scope"]
            assert isinstance(b["verified"], bool)

    def test_valid_enums(self):
        for b in self._bills():
            assert b["status"] in VALID_LEG_STATUS, b["bill_id"]
            assert b["confidence"] in VALID_LEG_CONFIDENCE, b["bill_id"]
            assert set(b["scope"]) <= VALID_LEG_SCOPE, b["bill_id"]
            assert b["level"] in VALID_LEG_LEVEL, f"{b['bill_id']} bad level {b.get('level')!r}"

    def test_enacted_bills_are_verified(self):
        # Never assert a law is enacted without having verified it.
        for b in self._bills():
            if b["status"] == "enacted":
                assert b["verified"] is True, f"{b['bill_id']} enacted but unverified"

    def test_verified_bills_have_status_detail(self):
        for b in self._bills():
            if b["verified"]:
                assert b.get("status_detail"), f"{b['bill_id']} verified w/o detail"

    def test_source_urls_are_http(self):
        for b in self._bills():
            url = b.get("source_url", "")
            if url:
                assert url.startswith("http"), f"{b['bill_id']} bad url {url}"

    def test_known_enacted_laws_present(self):
        ids = {b["bill_id"] for b in self._bills() if b["status"] == "enacted"}
        assert any("HB 496" in i or "SB 553" in i for i in ids)  # Virginia
        assert any("HF 16" in i for i in ids)  # Minnesota

    def test_september_2026_refresh_is_pinned(self):
        by_id = {b["bill_id"]: b for b in self._bills()}
        for bill_id in (
            "CA AB 1577",
            "CA AB 2619",
            "CA SB 887",
            "NV EO 2026-005",
            "OR 2026 state-land data center pause",
        ):
            assert by_id[bill_id]["status"] == "enacted", bill_id
            assert by_id[bill_id]["last_verified"] >= "2026-09-21", bill_id
        # The Gilroy city moratorium is a local measure below the first-of-kind
        # threshold, so it lives in local_actions.json (CLAUDE.md rule).
        from refdata.loaders import load_local_actions

        assert "Gilroy CA data center moratorium" not in by_id
        actions = {a["action_id"] for a in load_local_actions()["actions"]}
        assert "direct-gilroy-ca-2026-09" in actions
        texas = by_id["TX PUC Energy and Water Use Survey (data centers)"]
        assert texas["status"] == "introduced"
        assert "separate" in texas["status_detail"].lower()
        assert "remains voluntary" in texas["status_detail"].lower()

    def test_september_26_refresh_is_pinned(self):
        """The 2026-09-26 research pass: the commitments sweep's seven state
        executive orders and four statutes, plus the movement sweep's CA AB 2469
        and US S. 5054."""
        by_id = {b["bill_id"]: b for b in self._bills()}
        expected = {
            "CA AB 2469": "enacted",
            "US S. 5054": "introduced",
            "KY EO 2026-494": "enacted",
            "LA EO 26-058": "enacted",
            "MA EO 658": "enacted",
            "NE EO 26-17": "enacted",
            "PA EO 2026-05": "enacted",
            "VA EO 22 (2026)": "enacted",
            "WY EO 2026-03": "enacted",
            "KS SB 98": "enacted",
            "ID H 897": "failed",
            "VT H.727": "failed",
        }
        for bill_id, status in expected.items():
            assert by_id[bill_id]["status"] == status, bill_id
            assert by_id[bill_id]["last_verified"] >= "2026-09-26", bill_id
        # Nebraska's water content is a task-force study; the record must say
        # so rather than read as a water standard.
        assert "study-only" in by_id["NE EO 26-17"]["status_detail"]
        # Two orders rest on secondary sources (mass.gov 403s; the Wyoming
        # governor's site serves no text) — medium confidence, stated.
        assert by_id["MA EO 658"]["confidence"] == "medium"
        assert by_id["WY EO 2026-03"]["confidence"] == "medium"
        texas = by_id["TX PUC Energy and Water Use Survey (data centers)"]
        assert any(ev["date"] == "2026-09-24" for ev in texas["timeline"])

    def test_september_26_corrections_hold(self):
        from refdata.loaders import (
            load_cwa_investigations,
            load_local_actions,
            load_water_news,
        )

        news = {i["id"]: i for i in load_water_news()["items"]}
        # Newsom signed seven bills, not three; four reach water or CEQA.
        ca = news["california-data-center-laws-signed-2026-09"]
        assert "Seven" in ca["title"]
        assert "CA AB 2469" in ca["cross_ref_targets"]
        # The research agent called Fort Wayne Phase 3 a §401 certification.
        # It is a state isolated-wetland permit — the whole point of the case.
        case = next(
            c for c in load_cwa_investigations()["cases"]
            if c["case_id"] == "Google-FortWayneIN-isolated-wetland-permit-2025"
        )
        assert "isolated wetlands" in case["violation_summary"]
        assert "401" not in case["violation_summary"]
        actions = {a["action_id"]: a for a in load_local_actions()["actions"]}
        assert actions["dccb-spartanburg-county-sc-2026-06"]["status"] == "active"
        assert actions["direct-elkhart-in-2026-08"]["water_related"]
        assert actions["direct-palm-beach-county-fl-2026-09"]["water_related"]

    def test_rows_match_bill_count(self):
        bills = self._bills()
        rows = _legislation_rows(bills)
        assert len(rows) == len(bills)
        assert {"Bill", "Status", "Verified", "Summary"} <= set(rows[0])

    def test_status_summary_is_string(self):
        summary = _legislation_status_summary(self._bills())
        assert isinstance(summary, str) and "Enacted" in summary

    # --- Enrichment fields (recent_news, public_sentiment, general_principles, timeline) ---
    # Enrichment is required for every bill so the expander never renders empty.
    # If a future bill genuinely has no public coverage, set the field to an empty
    # list/string explicitly so this test still catches accidental omissions.

    def test_every_bill_has_enrichment_keys(self):
        keys = {"recent_news", "public_sentiment", "general_principles", "timeline"}
        for b in self._bills():
            missing = keys - set(b)
            assert not missing, f"{b['bill_id']} missing {missing}"

    def test_recent_news_items_well_formed(self):
        required = {"date", "title", "source", "url", "takeaway"}
        for b in self._bills():
            for item in b["recent_news"]:
                missing = required - set(item)
                assert not missing, f"{b['bill_id']} news missing {missing}"
                # YYYY-MM-DD shape
                assert re.match(r"^\d{4}-\d{2}-\d{2}$", item["date"]), item
                assert item["url"].startswith("http"), item
                assert item["title"] and item["takeaway"]

    def test_general_principles_have_tag_and_note(self):
        for b in self._bills():
            principles = b["general_principles"]
            assert isinstance(principles, list) and principles, b["bill_id"]
            for p in principles:
                assert p.get("tag"), f"{b['bill_id']} principle missing tag"
                assert p.get("note"), f"{b['bill_id']} principle missing note"

    def test_timeline_entries_dated_and_labeled(self):
        for b in self._bills():
            timeline = b["timeline"]
            assert isinstance(timeline, list) and timeline, b["bill_id"]
            for ev in timeline:
                assert re.match(r"^\d{4}-\d{2}-\d{2}$", ev.get("date", "")), ev
                assert ev.get("milestone"), f"{b['bill_id']} timeline missing milestone"

    def test_public_sentiment_is_nontrivial_paragraph(self):
        for b in self._bills():
            sentiment = b["public_sentiment"]
            assert isinstance(sentiment, str)
            # Aim for at least a sentence of substance; anything shorter is a placeholder.
            assert len(sentiment) > 80, f"{b['bill_id']} sentiment too short"

    def test_bill_card_html_renders_for_every_bill(self):
        # Smoke test for the bill-card renderer. Catches accidental schema
        # mismatches (e.g., a new entry with status_calls typo, or a local /
        # regulatory entry that breaks the layout) before they hit the UI.
        import html as _html

        for b in self._bills():
            html_str = _build_bill_card_html(b)
            # Each card carries a stable anchor id so the principles panel's
            # example-bill links can target it.
            from dashboard import _bill_anchor

            assert html_str.startswith(
                f'<div class="bill-card" id="{_bill_anchor(b["bill_id"])}">'
            ), b["bill_id"]
            # bill_id must round-trip through the renderer (HTML-escaped).
            assert _html.escape(b["bill_id"]) in html_str, b["bill_id"]
            # Status badge must show one of the four labelled statuses, not
            # a stray raw value.
            for label in ("Enacted", "Introduced", "Failed", "Unknown"):
                if label in html_str:
                    break
            else:
                raise AssertionError(f"{b['bill_id']} no status pill rendered")


# --- Tests for CWA investigations tracker ---

VALID_CWA_CATEGORIES = {"datacenter", "adjacent", "industrial", "precedent"}


class TestCWAInvestigations:
    def _cases(self):
        return load_cwa_investigations().get("cases", [])

    def test_dataset_loads(self):
        payload = load_cwa_investigations()
        assert payload.get("last_updated")
        # Want at least one case from each category so the tracker has
        # representational coverage.
        cases = payload.get("cases", [])
        assert len(cases) >= 8

    def test_missing_file_returns_empty(self):
        payload = load_cwa_investigations("/nonexistent/cwa.json")
        assert payload["cases"] == []

    def test_required_fields_present(self):
        required = {
            "case_id",
            "category",
            "respondent",
            "year",
            "cwa_section",
            "violation_summary",
            "outcome",
            "takeaway",
            "sources",
        }
        for c in self._cases():
            missing = required - set(c)
            assert not missing, f"{c.get('case_id')} missing {missing}"

    def test_categories_are_valid(self):
        for c in self._cases():
            assert c["category"] in VALID_CWA_CATEGORIES, c["case_id"]

    def test_case_type_classification(self):
        # Every case carries the project-type taxonomy used by the filters; a
        # value outside CWA_CASE_TYPE_LABELS would silently vanish from the
        # static site's checkbox filter.
        from dashboard import CWA_CASE_TYPE_LABELS, CWA_STATUS_LABELS

        for c in self._cases():
            assert c.get("case_type") in CWA_CASE_TYPE_LABELS, c["case_id"]
            assert c.get("cwa_applied") in CWA_STATUS_LABELS, c["case_id"]
            assert c.get("cwa_instrument"), f"{c['case_id']} missing cwa_instrument"

    def test_non_applied_cases_have_pathway_and_analogs(self):
        # The whole point of tracking pending / not-applied cases: each must
        # explain how the CWA *could* reach the fact pattern and point at
        # historic examples that resolve to real cases in this dataset.
        ids = {c["case_id"] for c in self._cases()}
        for c in self._cases():
            if c["cwa_applied"] in ("pending", "not-applied"):
                assert len(c.get("cwa_pathway", "")) > 60, (
                    f"{c['case_id']} needs a substantive cwa_pathway"
                )
                analogs = c.get("analogous_cases", [])
                assert analogs, f"{c['case_id']} needs analogous_cases"
                for a in analogs:
                    assert a in ids, f"{c['case_id']}: unknown analog {a}"
                assert c["case_id"] not in analogs, (
                    f"{c['case_id']} cannot be its own analog"
                )

    def test_card_renders_classification_and_pathway(self):
        # The card must answer (1) what type of case + did the CWA apply, and
        # (2) for non-applied cases, how it could apply with analog links.
        ids = {c["case_id"] for c in self._cases()}
        for c in self._cases():
            html_str = _build_cwa_case_html(c, ids)
            assert 'class="cwa-type-pill"' in html_str, c["case_id"]
            assert 'class="cwa-status-pill"' in html_str, c["case_id"]
            if c["cwa_applied"] in ("pending", "not-applied"):
                assert "How statutes could apply" in html_str, c["case_id"]
                first_analog = c["analogous_cases"][0]
                assert f'href="#cwa-{first_analog}"' in html_str, c["case_id"]

    def test_every_category_represented(self):
        cats = {c["category"] for c in self._cases()}
        assert cats == VALID_CWA_CATEGORIES, f"missing categories: {VALID_CWA_CATEGORIES - cats}"

    def test_sources_well_formed(self):
        for c in self._cases():
            sources = c["sources"]
            assert isinstance(sources, list) and sources, c["case_id"]
            for s in sources:
                assert s.get("title"), f"{c['case_id']} source missing title"
                assert s.get("url", "").startswith("http"), f"{c['case_id']} bad source url"

    def test_year_is_string(self):
        # Year is a string (YYYY or YYYY-YYYY range), not int — flexible for
        # multi-year investigations.
        for c in self._cases():
            assert isinstance(c["year"], str) and c["year"], c["case_id"]
            assert re.match(r"^\d{4}(-\d{4})?$", c["year"]), c["year"]

    def test_takeaways_are_substantive(self):
        # Takeaway is the most important field for users — should be a real sentence.
        for c in self._cases():
            assert len(c["takeaway"]) > 80, f"{c['case_id']} takeaway too short"

    def test_summary_string(self):
        s = _cwa_summary(self._cases())
        assert isinstance(s, str)
        # Should mention at least one category label
        assert any(lbl in s for lbl in CWA_CATEGORY_LABELS.values())

    def test_card_html_renders_for_every_case(self):
        # Smoke test: ensure _build_cwa_case_html returns a non-empty bill-card div
        # for every real case in the dataset (catches HTML escape / missing-key bugs).
        # We compare against an HTML-escaped substring since the renderer escapes
        # respondent text (e.g., apostrophes → &#x27;).
        import html as _html

        for c in self._cases():
            html_str = _build_cwa_case_html(c)
            # Each card carries an id anchor so analog cross-links can target it.
            assert html_str.startswith(
                f'<div class="bill-card" id="cwa-{c["case_id"]}">'
            )
            prefix = c["respondent"].split(",")[0][:20]
            assert _html.escape(prefix) in html_str, (
                f"{c['case_id']}: respondent prefix not rendered"
            )

    def test_year_end_helper(self):
        # The recent-only filter relies on this helper. Cover the common shapes.
        assert _cwa_year_end("2024") == 2024
        assert _cwa_year_end("1991-1997") == 1997
        assert _cwa_year_end("2003-2007") == 2007
        assert _cwa_year_end("") == 0
        assert _cwa_year_end(None) == 0  # type: ignore[arg-type]
        assert _cwa_year_end("not a year") == 0
        # Trailing whitespace shouldn't break it.
        assert _cwa_year_end("2025 ") == 2025

    def test_statute_explainer_includes_primary_sources(self):
        # The explainer must lead with verbatim statute citations from
        # Cornell LII (the canonical free primary source) and EPA's own
        # plain-language summary. If any of these go missing, the section
        # has lost its "primary-source-first" framing.
        md = _cwa_statute_explainer_md()
        # Verbatim CWA Section 101 goal language (the most-cited CWA quote).
        assert "restore and maintain the chemical, physical, and biological" in md
        # The four statutory anchors we want surfaced.
        for usc in ("33 U.S.C. § 1251", "33 U.S.C. § 1319", "33 U.S.C. § 1342", "33 U.S.C. § 1365"):
            assert usc in md, f"missing statute citation {usc}"
        # The civil-penalty $25,000/day base figure, verbatim from § 1319(d).
        assert "$25,000 per day" in md
        # Cornell LII primary-source links and the EPA summary link.
        assert "law.cornell.edu/uscode/text/33/1251" in md
        assert "law.cornell.edu/uscode/text/33/1319" in md
        assert "law.cornell.edu/uscode/text/33/1342" in md
        assert "law.cornell.edu/uscode/text/33/1365" in md
        assert "epa.gov/laws-regulations/summary-clean-water-act" in md

    def test_statute_explainer_covers_required_sections(self):
        # User asked for: what the statute is, what the authority is, why
        # it's deployed. The expander headings must reflect that structure.
        md = _cwa_statute_explainer_md()
        assert "What the statute is" in md
        assert "What authority EPA and DOJ have" in md
        assert "Why investigations get deployed" in md

    def test_xai_memphis_case_present(self):
        # The xAI Colossus / Memphis greywater-plant case is the most prominent
        # AI-data-center water story; it must be in the datacenter category and
        # carry the aquifer-recycling framing.
        cases = {c["case_id"]: c for c in self._cases()}
        assert "xAI-Colossus-Memphis-TN-2026" in cases
        c = cases["xAI-Colossus-Memphis-TN-2026"]
        # Adjacent, not datacenter: the binding federal action is Clean Air Act
        # (gas turbines) and the water piece is a paused voluntary commitment —
        # no CWA enforcement attaches.
        assert c["category"] == "adjacent"
        # The water angle (greywater reuse / aquifer), not just the air-permit suit.
        blob = (c["violation_summary"] + c["takeaway"]).lower()
        assert "aquifer" in blob and "greywater" in blob

    def test_june_2026_research_additions_present(self):
        # Regression guard for the 2026-06-02 research pass: eight verified
        # cases were added (1 datacenter, 4 adjacent, 2 precedent, 1 industrial).
        # Pin the anchor case_ids and their categories so a future reshuffle
        # can't silently drop them.
        cases = {c["case_id"]: c for c in self._cases()}
        expected = {
            "Amazon-NewCarlisle-IN-wetlands-2025": "datacenter",
            "Atlas-ProjectSail-Coweta-GA-2026": "adjacent",
            "Google-Berkeley-SC-Middendorf-aquifer-2019": "adjacent",
            "Rowan-ProjectCinco-Medina-TX-2025": "adjacent",
            "QTS-Fayette-GA-unbilled-water-2026": "adjacent",
            "PortOfTacoma-v-PugetSoundkeeper-9thCir-2024": "precedent",
            "CERF-v-Naples-9thCir-2024": "precedent",
            "FortSmith-AR-sewer-CD-mod-2026": "industrial",
        }
        for cid, cat in expected.items():
            assert cid in cases, f"missing newly-added case {cid}"
            assert cases[cid]["category"] == cat, cid

    def test_june_10_2026_research_additions_present(self):
        # Regression guard for the 2026-06-10 research pass: ten verified
        # cases (4 datacenter, 6 adjacent). Pin the anchors so a reshuffle
        # can't silently drop them.
        cases = {c["case_id"]: c for c in self._cases()}
        expected = {
            "QuantumLoophole-FrederickMD-boring-discharges-2022-2024": ("datacenter", "applied"),
            "AWS-LakeAnnaVA-VPDES-cooling-discharge-2026": ("datacenter", "applied"),
            "Google-FortWayneIN-isolated-wetland-permit-2025": ("datacenter", "not-applied"),
            "Microsoft-MountPleasantWI-wetland-individual-permit-2024": ("datacenter", "pending"),
            "Meta-NewtonCountyGA-well-failures-2018-2025": ("adjacent", "not-applied"),
            "MilwaukeeRiverkeeper-RacineWI-water-records-suit-2025": ("adjacent", "not-applied"),
            "CorpusChristi-SintonTX-EvangelineAquifer-wells-2026": ("adjacent", "not-applied"),
            "Sailfish-HoodCountyTX-ComancheCircle-aquifer-moratorium-2025-2026": ("adjacent", "not-applied"),
            "Charlotte-NC-drought-datacenter-moratorium-2026": ("adjacent", "not-applied"),
            "Microsoft-CaledoniaWI-rezoning-withdrawal-2025": ("adjacent", "not-applied"),
        }
        for cid, (cat, status) in expected.items():
            assert cid in cases, f"missing newly-added case {cid}"
            assert cases[cid]["category"] == cat, cid
            assert cases[cid]["cwa_applied"] == status, cid

    def test_june_10_2026_second_research_pass_present(self):
        # Regression guard for the second 2026-06-10 research pass (5 cases).
        cases = {c["case_id"]: c for c in self._cases()}
        expected = {
            "USACE-NWP39-DataCenters-2026": ("datacenter", "applied"),
            "SDC-ATLA-DouglasCounty-GA-404-401-2025": ("datacenter", "applied"),
            "HomerCity-IndianaCounty-PA-NPDES-2026": ("adjacent", "pending"),
            "Meta-RichlandParish-LA-WaterSupply-2025": ("adjacent", "not-applied"),
            "Bessemer-AL-Hyperscale-WaterSupply-2025": ("adjacent", "not-applied"),
        }
        for cid, (cat, status) in expected.items():
            assert cid in cases, f"missing newly-added case {cid}"
            assert cases[cid]["category"] == cat, cid
            assert cases[cid]["cwa_applied"] == status, cid

    def test_adjacent_cases_disclaim_cwa_enforcement(self):
        # The 'adjacent' category mostly exists because the binding action
        # sits OUTSIDE the CWA — those cases must say so in cwa_section so
        # the framing can't drift into implying CWA enforcement. Since the
        # 2026-06-10 schema, cwa_applied is the canonical signal: adjacent
        # cases marked applied/pending (e.g. a data-center power plant with
        # a live NPDES draft permit) legitimately skip the disclaimer.
        adjacent = [
            c
            for c in self._cases()
            if c["category"] == "adjacent" and c["cwa_applied"] == "not-applied"
        ]
        assert len(adjacent) >= 5, "expected the expanded adjacent set"
        for c in adjacent:
            section = c["cwa_section"].lower()
            assert (
                "no cwa" in section
                or "not" in section
                or "outside" in section
                or "paused" in section
                or "clean air act" in section
            ), f"{c['case_id']} adjacent case should disclaim CWA enforcement"

    def test_datacenter_insights_shape_and_invariants(self):
        stats = _cwa_datacenter_insights(self._cases())
        # Keys the renderer depends on.
        for key in ("total", "contractor_permittee", "construction_stormwater"):
            assert key in stats, f"missing insight key {key}"
        dc_count = sum(1 for c in self._cases() if c["category"] == "datacenter")
        assert stats["total"] == dc_count
        # Every sub-count is a sane fraction of the total.
        for key in ("contractor_permittee", "construction_stormwater"):
            assert 0 <= stats[key] <= stats["total"], key
        # Both are real, non-trivial patterns in the current dataset: the
        # permittee shield and construction-stormwater dominance.
        assert stats["contractor_permittee"] >= 3
        assert stats["construction_stormwater"] >= 3

    def test_datacenter_insights_empty(self):
        # Degrades cleanly when there are no datacenter cases.
        stats = _cwa_datacenter_insights([{"category": "precedent"}])
        assert stats["total"] == 0
        assert stats["contractor_permittee"] == 0

    def test_statute_breadth_insight(self):
        # 2026-07-07: every insight bullet was CWA-only even though the
        # record now covers SDWA/TSCA/RCRA/RHA — this is the fix, scanning
        # the whole datacenter+adjacent record (not just historical).
        import dashboard as dash

        rbi = dash._readings_by_id(dash.load_water_authorities())
        breadth = dash._cwa_statute_breadth_insight(self._cases(), rbi)
        for key in ("total", "sdwa", "no_cwa"):
            assert key in breadth, f"missing breadth key {key}"
        expected_total = sum(
            1 for c in self._cases() if c["category"] in ("datacenter", "adjacent")
        )
        assert breadth["total"] == expected_total
        assert 0 <= breadth["sdwa"] <= breadth["total"]
        assert 0 <= breadth["no_cwa"] <= breadth["total"]
        # Real, non-trivial pattern in the current dataset: SDWA is a common
        # hook and plenty of datacenter/adjacent fights have no CWA angle.
        assert breadth["sdwa"] >= 10
        assert breadth["no_cwa"] >= 10
        # Includes potential/pending cases, not just historical — the whole
        # point is that many SDWA-shaped fights (e.g. Meta-MorganCo) sit in
        # display_section "potential", which the older insight function skips.
        assert any(
            c["case_id"] == "Meta-MorganCo-GA-investigation-2026"
            for c in self._cases()
            if c.get("display_section") == "potential"
        )

    def test_statute_breadth_insight_empty(self):
        import dashboard as dash

        rbi = dash._readings_by_id(dash.load_water_authorities())
        breadth = dash._cwa_statute_breadth_insight([{"category": "precedent"}], rbi)
        assert breadth == {"total": 0, "sdwa": 0, "no_cwa": 0}


# --- Tests for Andy Masley reality-check comparisons ---


class TestMasleyComparisons:
    def test_present_and_sized(self):
        assert len(MASLEY_COMPARISONS) >= 6

    def test_field_shapes(self):
        for c in MASLEY_COMPARISONS:
            assert isinstance(c.get("activity"), str) and c["activity"]
            assert isinstance(c.get("prompts"), int) and c["prompts"] > 0

    def test_known_anchors_match_masley_figures(self):
        # ~2 mL/prompt translations from "The AI water issue is fake"
        by_activity = {c["activity"]: c["prompts"] for c in MASLEY_COMPARISONS}
        assert by_activity.get("Heating a kettle") == 125
        assert by_activity.get("A warm bath") == 5_000

    def test_includes_everyday_and_aggregate_examples(self):
        # Need both the "trivial" appliance/object end and the "aggregate"
        # manufacturing/per-capita end for the panel to make Masley's point.
        activities = [c["activity"].lower() for c in MASLEY_COMPARISONS]
        assert any("kettle" in a or "bath" in a for a in activities)
        assert any(
            "jeans" in a or "t-shirt" in a or "book" in a or "american" in a
            for a in activities
        )


# --- Tests for Company Water Claims panel (mirrored from datacentercommunitybenefits) ---


# Derived, not duplicated: the renderer colours a claim by looking this value
# up, so a status the map does not know renders unstyled. Hardcoding the set
# here meant adding "litigated" to the taxonomy failed a test that had no
# opinion about it.
VALID_DELIVERED_STATUS = set(_DELIVERED_STATUS_COLORS)


class TestCompanyWaterClaims:
    def _payload(self):
        return load_company_water_claims()

    def _claims(self):
        return self._payload().get("claims", [])

    def test_dataset_loads(self):
        payload = self._payload()
        assert payload.get("last_updated")
        assert len(payload.get("claims", [])) >= 20

    def test_missing_file_returns_empty(self):
        empty = load_company_water_claims("/nonexistent/company_water_claims.json")
        assert empty["claims"] == []
        assert empty["companies"] == {}

    def test_all_claims_are_water_themed(self):
        for c in self._claims():
            # theme field may be absent (snapshot already filtered) — if present must be water
            if "theme" in c:
                assert c["theme"] == "water", c.get("id")

    def test_required_fields_present(self):
        required = {"id", "company_slug", "statement", "source_url", "source_title"}
        for c in self._claims():
            missing = required - set(c)
            assert not missing, f"{c.get('id')} missing {missing}"
            assert c["statement"].strip(), f"{c['id']} has empty statement"

    def test_company_slugs_resolve(self):
        companies = self._payload().get("companies", {})
        for c in self._claims():
            assert c["company_slug"] in companies, c["company_slug"]

    def test_source_urls_are_http(self):
        for c in self._claims():
            assert c["source_url"].startswith("http"), c.get("id")

    def test_delivered_status_valid_when_present(self):
        for c in self._claims():
            d = c.get("delivered")
            if not d:
                continue
            assert d.get("status") in VALID_DELIVERED_STATUS, c.get("id")
            assert d.get("summary"), f"{c['id']} delivered without summary"
            assert d.get("source_url", "").startswith("http"), c.get("id")

    def test_known_hyperscalers_represented(self):
        slugs = {c["company_slug"] for c in self._claims()}
        # The big four hyperscalers should each have at least one claim.
        for required in ("meta", "google", "microsoft", "amazon"):
            assert required in slugs, required


# --- Tests for prioritized CWA-application theories panel ---


class TestCWAApplicationTheories:
    def test_twelve_theories_ranked_uniquely(self):
        ranks = [t["rank"] for t in CWA_APPLICATION_THEORIES]
        assert len(CWA_APPLICATION_THEORIES) == 12
        assert sorted(ranks) == list(range(1, 13)), "ranks must be 1..12, unique"

    def test_required_fields_and_score_ranges(self):
        required = {
            "rank", "theory", "hook", "impact", "viability",
            "tractability", "why", "analog",
        }
        for t in CWA_APPLICATION_THEORIES:
            missing = required - set(t)
            assert not missing, f"theory #{t.get('rank')} missing {missing}"
            for dim in ("impact", "viability", "tractability"):
                assert 1 <= t[dim] <= 5, f"#{t['rank']} {dim} out of range"
            assert t["why"].strip()
            assert "§" in t["hook"] or "Maui" in t["hook"], t["hook"]

    def test_top_two_are_receiving_wwtp_and_pretreatment(self):
        # The tracker's highest-leverage, most-tractable theories must lead.
        by_rank = {t["rank"]: t for t in CWA_APPLICATION_THEORIES}
        assert by_rank[1]["tractability"] == 5
        assert "POTW" in by_rank[1]["theory"] or "§505" in by_rank[1]["hook"]
        assert "Pretreatment" in by_rank[2]["theory"]

    def test_builder_renders_all_rows_sorted(self):
        html_str = _build_cwa_theories_html(CWA_APPLICATION_THEORIES)
        assert html_str.count("<tr>") == len(CWA_APPLICATION_THEORIES) + 1  # +header
        assert 'class="theory-table"' in html_str
        # Separate analytical estimates from recorded legal outcomes.
        assert "Scores are editorial estimates" in html_str
        assert "not predictions of legal outcomes" in html_str
        # Rank 1 must appear before rank 12 in document order (sorted).
        assert html_str.index('class="theory-rank">1<') < html_str.index(
            'class="theory-rank">12<'
        )

    def test_builder_handles_shuffled_input(self):
        shuffled = list(reversed(CWA_APPLICATION_THEORIES))
        html_str = _build_cwa_theories_html(shuffled)
        # Builder sorts by rank regardless of input order.
        first_rank_pos = html_str.index('class="theory-rank">1<')
        last_rank_pos = html_str.index('class="theory-rank">12<')
        assert first_rank_pos < last_rank_pos

    def test_builder_omits_dash_analog(self):
        # Entries with analog "—" should not emit an "Analog:" line.
        solo = [{
            "rank": 1, "theory": "T", "hook": "§402", "impact": 3,
            "viability": 3, "tractability": 3, "why": "w", "analog": "—",
        }]
        assert "Analog:" not in _build_cwa_theories_html(solo)

    def test_builder_escapes_html(self):
        evil = [{
            "rank": 1, "theory": "<script>x</script>", "hook": "§402",
            "impact": 3, "viability": 3, "tractability": 3, "why": "w&y",
            "analog": "a<b",
        }]
        out = _build_cwa_theories_html(evil)
        assert "<script>x</script>" not in out
        assert "&lt;script&gt;" in out


# ---------------------------------------------------------------------------
# Water-authorities registry + statute mapping (2026-07-02 schema)
# ---------------------------------------------------------------------------


class TestWaterAuthoritiesSchema:
    """Schema + referential integrity for data/reference/water_authorities.json
    and the per-case `authorities` mapping it anchors."""

    @staticmethod
    def _payload():
        import dashboard as dash

        return dash.load_water_authorities()

    @staticmethod
    def _cases():
        import dashboard as dash

        return dash.load_cwa_investigations().get("cases", [])

    def test_readings_well_formed_and_unique(self):
        import dashboard as dash

        payload = self._payload()
        readings = payload["readings"]
        assert readings, "authorities registry is empty"
        ids = [r["reading_id"] for r in readings]
        assert len(ids) == len(set(ids)), "duplicate reading_id"
        statutes = payload["statutes"]
        for r in readings:
            for field in (
                "reading_id", "statute", "section", "name", "agency",
                "what_it_covers", "dc_applicability", "example_case_ids",
            ):
                assert r.get(field), f"{r.get('reading_id')} missing {field}"
            assert r["statute"] in dash.WATER_STATUTE_ORDER, r["reading_id"]
            assert r["statute"] in statutes, r["reading_id"]
            # DC applicability is the point of the registry — keep it substantive.
            assert len(r["dc_applicability"]) > 80, r["reading_id"]

    def test_statute_metadata_complete(self):
        import dashboard as dash

        statutes = self._payload()["statutes"]
        assert set(statutes) == set(dash.WATER_STATUTE_ORDER)
        for code, meta in statutes.items():
            assert meta.get("name"), code
            assert meta.get("full_name"), code
            assert meta.get("url", "").startswith("http"), code
            assert code in dash.WATER_STATUTE_COLORS, code

    def test_example_case_ids_resolve(self):
        ids = {c["case_id"] for c in self._cases()}
        for r in self._payload()["readings"]:
            for cid in r["example_case_ids"]:
                assert cid in ids, f"{r['reading_id']}: unknown example case {cid}"

    def test_every_case_has_valid_authorities(self):
        # Every case must carry the `authorities` mapping (may be empty only
        # for pure administrative-law precedent), and every id must resolve.
        valid = {r["reading_id"] for r in self._payload()["readings"]}
        for c in self._cases():
            assert "authorities" in c, f"{c['case_id']} missing authorities"
            assert isinstance(c["authorities"], list), c["case_id"]
            for a in c["authorities"]:
                assert a in valid, f"{c['case_id']}: unknown reading {a}"

    def test_case_statutes_derivation(self):
        import dashboard as dash

        rbi = dash._readings_by_id(self._payload())
        cases = {c["case_id"]: c for c in self._cases()}
        # Multi-statute case: DuPont spans SDWA + TSCA + RCRA.
        assert dash._case_statutes(
            cases["DuPont-WashingtonWorks-PFOA-2005-2009"], rbi
        ) == ["SDWA", "TSCA", "RCRA"]
        # Fallback: a case with no mapped authorities reads as CWA.
        assert dash._case_statutes({"authorities": []}, rbi) == ["CWA"]

    def test_non_cwa_statutes_represented(self):
        # The 2026-07-02 expansion's reason to exist: the record must include
        # historical cases under each non-CWA statute in the registry.
        import dashboard as dash

        rbi = dash._readings_by_id(self._payload())
        covered = set()
        for c in self._cases():
            covered.update(dash._case_statutes(c, rbi))
        assert covered == set(dash.WATER_STATUTE_ORDER), (
            f"statutes with no cases: {set(dash.WATER_STATUTE_ORDER) - covered}"
        )

    def test_reading_card_builder(self):
        import dashboard as dash

        payload = self._payload()
        ids = {c["case_id"] for c in self._cases()}
        for r in payload["readings"]:
            out = dash._build_reading_card_html(r, ids)
            assert f'id="reading-{r["reading_id"]}"' in out
            assert "How it could apply to a data center" in out
            # Example-case links resolve to in-page case anchors.
            assert f'href="#cwa-{r["example_case_ids"][0]}"' in out

    def test_authorities_html_jumpnav_and_accordion(self):
        # 2026-07-07: reaching a specific act (e.g. RHA, listed last) used to
        # mean scrolling past every earlier statute's reading cards. Each
        # statute is now a collapsed-by-default accordion with a jump-nav
        # pill above it that opens the target before the browser scrolls.
        import dashboard as dash

        payload = self._payload()
        ids = {c["case_id"] for c in self._cases()}
        out = dash._build_authorities_html(payload, ids)
        statutes = sorted(
            {r["statute"] for r in payload["readings"]},
            key=lambda s: dash.WATER_STATUTE_ORDER.index(s),
        )
        assert out.count('class="statute-group"') == len(statutes)
        for s in statutes:
            # Jump pill targets the group's anchor and opens it in one click.
            assert f'href="#statute-{s}"' in out
            assert f"getElementById('statute-{s}')" in out
            # Collapsed by default: no `open` attribute on the <details>.
            assert f'<details class="statute-group" id="statute-{s}">' in out
        # Reading-card count is untouched by the new wrapper.
        assert out.count('id="reading-') == len(payload["readings"])

    def test_case_card_gains_statute_pills_and_hooks(self):
        import dashboard as dash

        payload = self._payload()
        rbi = dash._readings_by_id(payload)
        ids = {c["case_id"] for c in self._cases()}
        case = next(
            c for c in self._cases()
            if c["case_id"] == "Flint-MI-SDWA-1431-2016"
        )
        out = dash._build_cwa_case_html(case, ids, rbi)
        assert ">SDWA</span>" in out
        assert 'href="#reading-sdwa-1431-emergency"' in out
        # Without the registry the card renders as before (no hooks row).
        legacy = dash._build_cwa_case_html(case, ids)
        assert "Statute applicability" not in legacy


class TestDcWaterConflictsSchema:
    """Schema + referential integrity for data/reference/dc_water_conflicts.json."""

    @staticmethod
    def _sites():
        import dashboard as dash

        return dash.load_dc_water_conflicts().get("sites", [])

    @staticmethod
    def _reading_ids():
        import dashboard as dash

        return {r["reading_id"] for r in dash.load_water_authorities()["readings"]}

    @staticmethod
    def _case_ids():
        import dashboard as dash

        return {c["case_id"] for c in dash.load_cwa_investigations()["cases"]}

    def test_sites_well_formed_and_unique(self):
        sites = self._sites()
        assert sites, "conflict-site roster is empty"
        ids = [s["site_id"] for s in sites]
        assert len(ids) == len(set(ids)), "duplicate site_id"
        for s in sites:
            for field in (
                "site_id", "site", "operator", "location", "issue_summary",
                "pushback_summary", "status_2026", "applicable_readings",
                "sources",
            ):
                assert s.get(field) or field == "applicable_readings", (
                    f"{s.get('site_id')} missing {field}"
                )
            assert s["applicable_readings"], f"{s['site_id']} maps no readings"
            for src in s["sources"]:
                assert src.get("title"), s["site_id"]
                assert src.get("url", "").startswith("http"), s["site_id"]

    def test_site_mappings_resolve(self):
        reading_ids = self._reading_ids()
        case_ids = self._case_ids()
        for s in self._sites():
            for ar in s["applicable_readings"]:
                assert ar["reading_id"] in reading_ids, (
                    f"{s['site_id']}: unknown reading {ar.get('reading_id')}"
                )
                assert len(ar.get("how", "")) > 40, (
                    f"{s['site_id']}/{ar['reading_id']} needs a substantive 'how'"
                )
                for a in ar.get("analogous_cases", []):
                    assert a in case_ids, f"{s['site_id']}: unknown analog {a}"
            for cid in s.get("related_case_ids", []):
                assert cid in case_ids, f"{s['site_id']}: unknown related {cid}"

    def test_conflict_site_card_builder(self):
        import dashboard as dash

        rbi = dash._readings_by_id(dash.load_water_authorities())
        case_ids = self._case_ids()
        for s in self._sites():
            out = dash._build_conflict_site_html(s, rbi, case_ids)
            assert f'id="site-{s["site_id"]}"' in out
            # Renamed from "statutory readings" when the registry grew beyond
            # federal statutes — a public-trust reopener is not statutory.
            assert "Which legal readings could apply" in out
            first = s["applicable_readings"][0]["reading_id"]
            assert f'href="#reading-{first}"' in out


class TestLegislationThemeGrid:
    """The 6-card theme grid must aggregate real taxonomy tags — a tag that
    drifts out of LEGISLATION_PRINCIPLE_DESCRIPTIONS silently renders a 0
    (shipped bug, caught 2026-07-02: 5 of 6 cards showed 0 while the dataset
    held 22 cost-allocation and ~21 permit/moratorium bills)."""

    def test_theme_tags_are_valid_taxonomy_tags(self):
        import dashboard as dash

        for theme in dash.LEGISLATION_THEME_DEFINITIONS:
            assert theme["tags"], theme["label"]
            for tag in theme["tags"]:
                assert tag in dash.LEGISLATION_PRINCIPLE_DESCRIPTIONS, (
                    f"{theme['label']}: tag {tag!r} not in the closed taxonomy"
                )

    def test_every_theme_counts_at_least_one_bill(self):
        import dashboard as dash

        bills = dash.load_legislation().get("bills", [])
        tagged = {
            p.get("tag")
            for b in bills
            for p in b.get("general_principles", [])
            if isinstance(p, dict)
        }
        for theme in dash.LEGISLATION_THEME_DEFINITIONS:
            assert any(t in tagged for t in theme["tags"]), (
                f"{theme['label']} matches no bill in the dataset"
            )

    def test_grid_html_counts_match_data(self):
        import re

        import dashboard as dash

        bills = dash.load_legislation().get("bills", [])
        out = dash._build_legislation_themes_html(bills)
        rendered = [int(m) for m in re.findall(r'theme-card-count[^>]*>(\d+)<', out)]
        expected = []
        for theme in dash.LEGISLATION_THEME_DEFINITIONS:
            n = sum(
                1
                for b in bills
                if any(
                    isinstance(p, dict) and p.get("tag") in theme["tags"]
                    for p in b.get("general_principles", [])
                )
            )
            expected.append(n)
        assert rendered == expected
        assert all(n > 0 for n in rendered), rendered


class TestDoctrineApplicationTheories:
    """The theories panel stopped being CWA-only (plan Spec C3 front end)."""

    def _theories(self):
        import dashboard as dash

        return dash.DOCTRINE_APPLICATION_THEORIES

    def test_ranks_are_dense_and_unique(self):
        ranks = sorted(t["rank"] for t in self._theories())
        assert ranks == list(range(1, len(ranks) + 1))

    def test_same_shape_as_the_cwa_table(self):
        """Both tables go through one builder, so a missing key renders a
        broken row rather than failing loudly."""
        required = set(CWA_APPLICATION_THEORIES[0])
        for t in self._theories():
            assert required <= set(t), (t["theory"], required - set(t))

    def test_scores_are_in_range(self):
        for t in self._theories():
            for axis in ("impact", "viability", "tractability"):
                assert 1 <= t[axis] <= 5, (t["theory"], axis)

    def test_each_theory_names_a_registry_reading_or_statute(self):
        """A scored theory with no hook back into the toolkit is an opinion."""
        import dashboard as dash

        reading_ids = {r["reading_id"] for r in dash.load_water_authorities()["readings"]}
        for t in self._theories():
            hook = t["hook"]
            assert any(rid in hook for rid in reading_ids) or "§" in hook, t["theory"]

    def test_covers_the_supply_side_families(self):
        """The gap this table exists to close: the CWA has little to say about
        getting water, which is what most tracked conflicts are about."""
        hooks = " ".join(t["hook"] for t in self._theories())
        for reading in (
            "sepa-supply-adequacy",
            "well-cumulative-impact",
            "ptd-groundwater-nexus",
            "eqap-interstate-aquifer",
        ):
            assert reading in hooks, reading


class TestStatesAndLocalities:
    """Spec D — the States & Localities tab's pure computation layer.

    Everything here takes ``today`` as an argument. A window computed from
    ``datetime.now()`` inside a builder is untestable at its boundary and
    makes the static build non-reproducible, so the date comes from the
    caller and these tests pin both sides of it.
    """

    from datetime import datetime as _dt

    TODAY = _dt(2026, 8, 24)

    @staticmethod
    def _instrument(bill_id, jurisdiction, dates, status="introduced"):
        return {
            "bill_id": bill_id,
            "jurisdiction": jurisdiction,
            "status": status,
            "title": f"{bill_id} title",
            "timeline": [{"date": d, "milestone": f"milestone {d}"} for d in dates],
            "general_principles": [{"tag": "Disclosure", "note": ""}],
            "last_verified": "2026-08-24",
        }

    @staticmethod
    def _action(action_id, state, date, status="active", water=True):
        return {
            "action_id": action_id,
            "jurisdiction": f"{action_id} County",
            "state": state,
            "action_type": "moratorium",
            "status": status,
            "date": date,
            "water_related": water,
            "water_angle": "angle" if water else "",
            "summary": "summary",
            "source_url": "https://example.org/a",
        }

    def test_month_start_parses_both_precisions(self):
        import dashboard as dash

        assert dash._month_start("2026-08") == self._dt(2026, 8, 1)
        assert dash._month_start("2026-08-14") == self._dt(2026, 8, 14)
        assert dash._month_start("") is None
        assert dash._month_start("not-a-date") is None

    def test_state_code_resolution_covers_every_jurisdiction_shape(self):
        import dashboard as dash

        assert dash._state_code_for("Texas") == "TX"
        assert dash._state_code_for("Prince George's County, Maryland") == "MD"
        assert dash._state_code_for("Local (Denver, CO)") == "CO"
        # Longest-name-first, or 'West Virginia' silently becomes Virginia.
        assert dash._state_code_for("West Virginia") == "WV"
        assert dash._state_code_for("Federal (US)") is None
        assert dash._state_code_for("United States") is None
        assert dash._state_code_for("") is None

    def test_whats_new_honors_both_sides_of_the_window(self):
        """120 days before 2026-08-24 is 2026-04-26. A month-precision action
        enters the window only once the whole month is inside it, so 2026-05
        is in and 2026-04 is out."""
        import dashboard as dash

        actions = [
            self._action("inside", "TX", "2026-05"),
            self._action("outside", "TX", "2026-04"),
        ]
        bills = [
            self._instrument("IN WINDOW", "Indiana", ["2026-04-26"]),
            self._instrument("OUT OF WINDOW", "Indiana", ["2026-04-25"]),
        ]
        labels = {
            r["label"] for r in dash._states_whats_new(bills, actions, self.TODAY)
        }
        assert "IN WINDOW" in labels
        assert "OUT OF WINDOW" not in labels
        assert "inside County" in labels
        assert "outside County" not in labels

    def test_whats_new_boundary_ignores_time_of_day(self):
        """Event dates parse as midnight; a wall-clock ``today`` (the Streamlit
        path passes datetime.now()) must not push the exactly-window-old record
        out of the window depending on when the page happened to render."""
        import dashboard as dash
        from datetime import datetime

        bills = [self._instrument("EDGE", "Indiana", ["2026-04-26"])]
        late = datetime(2026, 8, 24, 23, 59, 59)
        labels_late = {r["label"] for r in dash._states_whats_new(bills, [], late)}
        labels_midnight = {
            r["label"] for r in dash._states_whats_new(bills, [], self.TODAY)
        }
        assert labels_late == labels_midnight == {"EDGE"}

    def test_whats_new_window_is_configurable(self):
        import dashboard as dash

        bills = [self._instrument("OLD", "Ohio", ["2026-01-15"])]
        assert not dash._states_whats_new(bills, [], self.TODAY, window_days=30)
        assert dash._states_whats_new(bills, [], self.TODAY, window_days=365)

    def test_whats_new_ignores_scheduled_future_milestones(self):
        """Half the tracked instruments carry a future reporting deadline in
        their timeline. Treating a deadline nobody has met as movement put
        them all at the top of the list."""
        import dashboard as dash

        bill = self._instrument("VA FUTURE", "Virginia", ["2026-02-01", "2027-01-01"])
        assert dash._instrument_movement_date(bill, self.TODAY) == "2026-02-01"
        assert not dash._states_whats_new([bill], [], self.TODAY)

    def test_movement_falls_back_to_last_verified_only_when_nothing_happened(self):
        import dashboard as dash

        future_only = self._instrument("FUTURE ONLY", "Ohio", ["2027-06-01"])
        assert (
            dash._instrument_movement_date(future_only, self.TODAY) == "2026-08-24"
        )

    def test_whats_new_excludes_federal_instruments(self):
        import dashboard as dash

        bills = [
            self._instrument("US S. 1", "Federal (US)", ["2026-08-01"]),
            self._instrument("TX 1", "Texas", ["2026-08-01"]),
        ]
        labels = {r["label"] for r in dash._states_whats_new(bills, [], self.TODAY)}
        assert labels == {"TX 1"}

    def test_whats_new_is_newest_first_and_deterministic(self):
        import dashboard as dash

        bills = [
            self._instrument("A", "Texas", ["2026-06-01"]),
            self._instrument("B", "Texas", ["2026-08-01"]),
        ]
        rows = dash._states_whats_new(bills, [], self.TODAY)
        assert [r["label"] for r in rows] == ["B", "A"]
        assert rows == dash._states_whats_new(bills, [], self.TODAY)

    def test_state_rollup_counts_and_orders_by_newest(self):
        import dashboard as dash

        bills = [
            self._instrument("TX 1", "Texas", ["2026-08-01"], status="enacted"),
            self._instrument("TX 2", "Texas", ["2026-05-01"], status="failed"),
            self._instrument("OH 1", "Ohio", ["2026-03-01"]),
            self._instrument("US 1", "Federal (US)", ["2026-08-20"]),
        ]
        actions = [self._action("a", "OH", "2026-04"), self._action("b", "OH", "2026-02", water=False)]
        rollup = dash._state_rollup(bills, actions, self.TODAY)
        assert [r["state"] for r in rollup] == ["TX", "OH"], "federal must not appear"
        tx, oh = rollup
        assert tx["status_counts"] == {"enacted": 1, "failed": 1}
        assert tx["newest"] == "2026-08-01"
        assert len(oh["actions"]) == 2 and oh["water_actions"] == 1
        assert oh["top_principles"] == ["Disclosure"]

    def test_metrics_match_the_rollup(self):
        import dashboard as dash

        bills = self._real_bills()
        actions = self._real_actions()
        rollup = dash._state_rollup(bills, actions, self.TODAY)
        metrics = dash._states_metrics(rollup, actions)
        assert metrics["states_active"] == len(rollup)
        assert metrics["actions_tracked"] == len(actions)
        assert metrics["newest"] == max(r["newest"] for r in rollup)

    @staticmethod
    def _real_bills():
        import dashboard as dash

        return dash.load_legislation()["bills"]

    @staticmethod
    def _real_actions():
        import dashboard as dash

        return dash.load_local_actions()["actions"]

    def test_whats_new_list_is_capped_but_the_count_is_honest(self):
        """The 2026 moratorium wave puts 100+ movements inside four months.
        The list caps; the count line must still say how many there were."""
        import dashboard as dash

        rows = dash._states_whats_new(
            self._real_bills(), self._real_actions(), self.TODAY
        )
        assert len(rows) > dash.WHATS_NEW_LIMIT, "fixture no longer exercises the cap"
        rendered = dash._build_whats_new_html(rows)
        assert rendered.count('class="whatsnew-row"') == dash.WHATS_NEW_LIMIT
        assert f"{len(rows)} movements" in rendered

    def test_empty_window_says_so_instead_of_rendering_nothing(self):
        import dashboard as dash

        assert "Nothing tracked moved" in dash._build_whats_new_html([])

    def test_table_rows_carry_every_filter_value(self):
        import dashboard as dash

        actions = self._real_actions()
        table = dash._build_local_actions_table_html(actions)
        assert table.count("<tr data-action-id=") == len(actions)
        for a in actions[:5]:
            assert f'data-state="{a["state"]}"' in table
            assert f'data-status="{a["status"]}"' in table
            assert f'data-type="{a["action_type"]}"' in table
        assert 'data-water="1"' in table and 'data-water="0"' in table

    def test_state_cards_link_into_the_legislation_tab(self):
        import dashboard as dash

        rollup = dash._state_rollup(self._real_bills(), self._real_actions(), self.TODAY)
        html_out = dash._build_state_rollup_html(rollup)
        assert html_out.count('class="state-card"') == len(rollup)
        virginia = next(r for r in rollup if r["state"] == "VA")
        assert f'href="#{virginia["instruments"][0]["anchor"]}"' in html_out


def test_virginia_public_sources_distinguish_estimate_missing_and_future_data():
    from dashboard import SOURCES_DATA
    rows = {r["name"]: r for r in SOURCES_DATA["sources"]}
    estimate = rows["JLARC water-use estimate (2023)"]
    assert "2.1 billion gallons" in estimate["note"] and estimate["url"].endswith(".pdf")
    report = rows["SCC report RD637 (October 2026)"]
    assert "No water volumes" in report["note"] and report["url"].endswith("RD637/PDF")
    law = rows["HB 496 / SB 553 reports"]
    assert law["status"] == "coming" and "January 2027" in law["note"]


def test_audited_solutions_keep_permits_and_design_estimates_distinct():
    import json
    from pathlib import Path
    data = json.loads((Path(__file__).resolve().parents[1] / 'data/reference/water_solutions.json').read_text())
    items = {i['id']: i for c in data['categories'] for i in c['solutions']}
    ohio = items['ohio-epa-ohd000001']
    assert 'once' not in ohio['cross_ref_note']
    assert 'not finalize' in ohio['description']
    assert 'consumptive' in ohio['example']
    design = items['nvidia-vera-rubin-dsx-dry-cooling']
    assert design['status'] == 'proposed'
    assert 'not metered' in design['description']
    assert 'load boundary' in design['example']
