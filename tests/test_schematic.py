"""Unit tests for shared `desk_schematic` v1.0 validation, SVG rendering, and `fred_liq` export."""

from __future__ import annotations

import copy
import json
import re
from pathlib import Path

import pandas as pd
import pytest

from market_research import liquidity, schematic


def _sample_schematic() -> dict:
    return {
        "schema_version": "1.0",
        "id": "test_plumbing",
        "archetype": "plumbing_flow",
        "alt": "Assets feed Net Liquidity which feeds reserves and anchors repo rates.",
        "aria_label": "Test plumbing schematic",
        "caption": "Dollar plumbing test caption.",
        "source_note": "FRED H.4.1 Dec 16; NY Fed Dec 23.",
        "grid": {"cols": 3, "rows": 2},
        "nodes": [
            {
                "id": "walcl",
                "shape": "reservoir",
                "label": "Fed Assets",
                "value_snapshot_key": "liquidity.fred_liq.walcl_latest_t",
                "value_format": "t_usd",
                "sublabel": "H.4.1 Dec 16",
                "tone": "ink",
                "column": 0,
                "row": 0,
                "max_chars": 16,
                "max_chars_total": 48,
                "max_lines": 3,
            },
            {
                "id": "reserves",
                "shape": "pipe",
                "label": "Bank Reserves",
                "value_snapshot_key": "liquidity.fred_liq.wresbal_latest_t",
                "value_format": "t_usd",
                "sublabel": "H.4.1 Dec 16",
                "tone": "teal",
                "column": 1,
                "row": 0,
                "max_chars": 16,
                "max_chars_total": 48,
                "max_lines": 3,
            },
            {
                "id": "srf",
                "shape": "gate",
                "label": "SRF Ceiling",
                "value_snapshot_key": "liquidity.series.srf.latest_offering_rate",
                "value_format": "rate_pct",
                "sublabel": "Dec 24",
                "tone": "terracotta",
                "column": 2,
                "row": 0,
                "max_chars": 16,
                "max_chars_total": 48,
                "max_lines": 3,
            },
            {
                "id": "disp",
                "shape": "gauge",
                "label": "Tail Dispersion",
                "value_snapshot_key": "sofr_rates.latest.sofr_disp_bp",
                "value_format": "bp",
                "sublabel": "p99−p1",
                "tone": "amber",
                "column": 2,
                "row": 1,
                "max_chars": 16,
                "max_chars_total": 48,
                "max_lines": 3,
            },
        ],
        "edges": [
            {
                "id": "e1",
                "from": "walcl",
                "to": "reserves",
                "label": "supplies",
                "polarity": "positive",
                "weight": 3,
                "routing": "orthogonal",
            },
            {
                "id": "e2",
                "from": "walcl",
                "to": "srf",
                "label": "skip check",
                "polarity": "neutral",
                "weight": 1,
                "routing": "orthogonal",
            },
            {
                "id": "e3",
                "from": "srf",
                "to": "disp",
                "label": "caps tails",
                "polarity": "negative",
                "weight": 2,
                "routing": "orthogonal",
            },
        ],
        "steps": [
            {
                "step_id": "s1",
                "highlight_nodes": ["walcl", "reserves"],
                "highlight_edges": ["e1"],
                "cue_phrase": "feeds reserves",
            }
        ],
    }


def _sample_snapshot() -> dict:
    return {
        "liquidity": {
            "fred_liq": {
                "walcl_latest_t": 6.7497,
                "wresbal_latest_t": 2.9957,
                "wlrral_latest_b": 339.46,
            },
            "series": {
                "srf": {"latest_offering_rate": 4.25},
            },
        },
        "sofr_rates": {
            "latest": {"sofr_disp_bp": 15.0},
        },
    }


def test_validate_accepts_valid_spec_in_desk_and_video_modes():
    spec = _sample_schematic()
    snap = _sample_snapshot()
    errs, warns = schematic.validate(spec, snap, mode="desk")
    assert errs == [] and warns == []
    errs, warns = schematic.validate(
        spec, snap, mode="video", beats=[{"id": "b1", "schematic_step": "s1"}]
    )
    assert errs == [] and warns == []


def test_validate_catches_schema_and_binding_errors():
    base = _sample_schematic()
    snap = _sample_snapshot()

    # Bad schema_version, id, archetype, missing accessibility text
    bad = copy.deepcopy(base)
    bad["schema_version"] = "2.0"
    bad["id"] = "Bad-ID!"
    bad["archetype"] = "bubbles"
    bad["alt"] = ""
    errs, _ = schematic.validate(bad, snap)
    assert any("schema_version" in e for e in errs)
    assert any("id must match" in e for e in errs)
    assert any("archetype" in e for e in errs)
    assert any("alt is required" in e for e in errs)

    # Duplicate cell, out-of-bounds cell, invalid shape/tone
    bad = copy.deepcopy(base)
    bad["nodes"][1]["column"] = 0
    bad["nodes"][1]["row"] = 0
    bad["nodes"][2]["column"] = 5
    bad["nodes"][2]["shape"] = "circle"
    bad["nodes"][2]["tone"] = "neon_pink"
    errs, _ = schematic.validate(bad, snap)
    assert any("duplicate grid cell" in e for e in errs)
    assert any("out of bounds" in e for e in errs)
    assert any("shape" in e for e in errs)
    assert any("tone" in e for e in errs)

    # Edge rules: weight, polarity, self-loop, deprecated highlight_step, skip-column direct routing
    bad = copy.deepcopy(base)
    bad["edges"][0]["weight"] = 4
    bad["edges"][0]["polarity"] = "sideways"
    bad["edges"][0]["to"] = "walcl"
    bad["edges"][0]["highlight_step"] = "s1"
    bad["edges"][1]["routing"] = "direct"
    errs, _ = schematic.validate(bad, snap)
    assert any("weight" in e for e in errs)
    assert any("polarity" in e for e in errs)
    assert any("self-loop" in e for e in errs)
    assert any("highlight_step" in e for e in errs)
    assert any("crosses an intermediate node" in e for e in errs)

    # Bool weight must be rejected
    bad = copy.deepcopy(base)
    bad["edges"][0]["weight"] = True
    errs, _ = schematic.validate(bad, snap)
    assert any("weight" in e for e in errs)

    # Label max_chars_total and max_lines violations
    bad = copy.deepcopy(base)
    bad["nodes"][0]["label"] = "A" * 55
    bad["nodes"][1]["max_lines"] = 1
    bad["nodes"][1]["label"] = "Very Long Multi Word Node Label Here"
    errs, _ = schematic.validate(bad, snap)
    assert any("max_chars_total" in e for e in errs)
    assert any("max_lines" in e for e in errs)

    # Free-text value forbidden unless cited_values matches
    bad = copy.deepcopy(base)
    bad["nodes"][0]["value"] = "$99.9T"
    errs, _ = schematic.validate(bad, snap, cited_values=[{"value": "$6.75T"}])
    assert any("free-text 'value'" in e for e in errs)
    errs_ok, _ = schematic.validate(bad, snap, cited_values=[{"value": "$99.9T"}])
    assert not any("free-text 'value'" in e for e in errs_ok)

    # Unknown snapshot key -> error; planned: key -> warning
    bad = copy.deepcopy(base)
    bad["nodes"][0]["value_snapshot_key"] = "liquidity.does_not_exist"
    bad["nodes"][1]["value_snapshot_key"] = "planned:liquidity.future_metric"
    errs, warns = schematic.validate(bad, snap)
    assert any("not found" in e for e in errs)
    assert any("planned key" in w for w in warns)

    # steps[] required in video mode + beat cross-ref
    bad = copy.deepcopy(base)
    del bad["steps"]
    errs, _ = schematic.validate(bad, snap, mode="video")
    assert any("steps[] is required" in e for e in errs)
    errs, _ = schematic.validate(base, snap, mode="video", beats=[{"id": "b9", "schematic_step": "missing"}])
    assert any("schematic_step 'missing'" in e for e in errs)

    # steps[] unknown node/edge ref
    bad = copy.deepcopy(base)
    bad["steps"][0]["highlight_nodes"].append("ghost")
    bad["steps"][0]["highlight_edges"].append("e_ghost")
    errs, _ = schematic.validate(bad, snap, mode="video")
    assert any("unknown node 'ghost'" in e for e in errs)
    assert any("unknown edge 'e_ghost'" in e for e in errs)


def test_render_svg_variants_escaping_wrapping_and_id_prefixing():
    spec = _sample_schematic()
    snap = _sample_snapshot()

    svg_d = schematic.render_svg(spec, variant="desktop", snapshot=snap)
    svg_m = schematic.render_svg(spec, variant="mobile", snapshot=snap)
    assert svg_d.startswith("<svg ") and svg_d.endswith("</svg>")
    assert svg_m.startswith("<svg ") and svg_m.endswith("</svg>")
    # Warm archival paper, darkened tones, #1C1917 text inside nodes, live bound values
    assert "#F7F3EC" in svg_d
    assert "#0F5C6E" in svg_d and "#9E3E18" in svg_d and "#765410" in svg_d
    assert 'fill="#1C1917"' in svg_d
    assert "$6.75T" in svg_d and "$3.00T" in svg_d and "4.25%" in svg_d and "15 bp" in svg_d
    assert "$6.75T" in svg_m and "15 bp" in svg_m
    # Non-color dash + glyph + distinct marker IDs prefixed by schematic id
    assert "test_plumbing_arr_positive" in svg_d
    assert "test_plumbing_arr_negative" in svg_d
    assert "test_plumbing_arr_neutral" in svg_d
    assert 'stroke-dasharray="6,3"' in svg_d
    assert "◆" in svg_d and "▲" in svg_d and "●" in svg_d
    assert "feTurbulence" not in svg_d
    # Skip-column orthogonal bus routes above row 0 (contains vertical jump to bus_y < row_y)
    m_skip = re.search(r'data-edge-id="e2".*?d="([^"]+)"', svg_d)
    assert m_skip is not None and m_skip.group(1).count(" L ") >= 3

    # Two schematics on one page produce disjoint <defs> / marker IDs
    spec2 = copy.deepcopy(spec)
    spec2["id"] = "other_diagram"
    svg_d2 = schematic.render_svg(spec2, variant="desktop", snapshot=snap)
    ids1 = set(re.findall(r'\sid="([^"]+)"', svg_d))
    ids2 = set(re.findall(r'\sid="([^"]+)"', svg_d2))
    assert ids1 and ids2 and ids1.isdisjoint(ids2)

    # Wrapping via <tspan dy> expands node box height dynamically
    tall = copy.deepcopy(spec)
    tall["nodes"][0]["label"] = "Single"
    svg_short = schematic.render_svg(tall, variant="desktop", snapshot=snap)
    tall["nodes"][0]["label"] = "Reserve Assets Under Quantitative Tightening"
    svg_tall = schematic.render_svg(tall, variant="desktop", snapshot=snap)
    assert '<tspan ' in svg_tall and 'dy="1.15em"' in svg_tall
    vb_short = int(re.search(r'viewBox="0 0 \d+ (\d+)"', svg_short).group(1))
    vb_tall = int(re.search(r'viewBox="0 0 \d+ (\d+)"', svg_tall).group(1))
    assert vb_tall > vb_short

    # Strict html.escape XSS guard on all fields
    xss = copy.deepcopy(spec)
    payload = '<script>alert("x")</script> & \'quote\''
    xss["alt"] = payload
    xss["aria_label"] = payload
    xss["caption"] = payload
    xss["source_note"] = payload
    xss["nodes"][0]["label"] = "<img onerror=1>"
    xss["nodes"][0]["sublabel"] = "A & B <tag>"
    xss["edges"][0]["label"] = '<b>"e"</b>'
    fig_html = schematic.render_figure(xss, variant="desktop", snapshot=snap)
    assert "<script>" not in fig_html
    assert "<img " not in fig_html
    assert "&lt;script&gt;" in fig_html
    assert "&lt;img onerror=1&gt;" in fig_html
    assert "&amp;" in fig_html

    # Unsafe id or variant rejected
    with pytest.raises(ValueError, match="variant"):
        schematic.render_svg(spec, variant="tablet")
    bad_id = copy.deepcopy(spec)
    bad_id["id"] = 'x"><script>'
    with pytest.raises(ValueError, match="unsafe"):
        schematic.render_svg(bad_id)


def test_export_fred_liq_handles_missing_and_avoids_double_rounding():
    # Soft None when DataFrame is empty
    empty = liquidity._export_fred_liq(pd.DataFrame(), pd.Timestamp("2026-12-23"))
    assert empty["walcl_latest"] is None
    assert empty["iorb_latest"] is None
    assert "units" in empty

    weds = pd.to_datetime(["2026-09-16", "2026-12-09", "2026-12-16", "2026-12-23"])
    df = pd.DataFrame(
        {
            "walcl": [6_746_500.0, 6_743_107.0, 6_749_679.0, 9_999_999.0],
            "wdtgal": [991_700.0, 823_025.0, 924_399.0, 1.0],
            "wlrral": [323_800.0, 329_877.0, 339_458.0, 1.0],  # 339.458B -> must round to $339B, not $340B
            "wresbal": [3_013_800.0, 2_992_295.0, 2_995_713.0, 1.0],
        },
        index=weds,
    ).join(
        pd.Series([3.90, 4.15, 4.15], index=pd.to_datetime(["2026-09-23", "2026-12-16", "2026-12-23"]), name="iorb"),
        how="outer",
    )
    # asof=2026-12-23 -> H.4.1 cap is 2026-12-16 (2026-12-23 row gated out!)
    out = liquidity._export_fred_liq(df, pd.Timestamp("2026-12-23"))
    assert out["walcl_date"] == "2026-12-16"
    assert out["walcl_latest"] == 6_749_679.0
    assert out["wlrral_latest_b"] == 339.46
    assert schematic._format_bound_value(out["wlrral_latest_b"], "b_usd") == "$339B"
    assert out["wdtgal_d1w_b"] == pytest.approx(101.4, abs=0.1)
    assert out["iorb_latest"] == 4.15
    assert out["iorb_d13w_bp"] == 25.0


def test_w52_liquidity_desk_and_overview_artifacts_validate():
    desk_path = Path("reports/2026-W52/desks/liquidity.json")
    snap_path = Path("reports/2026-W52/snapshot.json")
    ov_path = Path("reports/2026-W52/overview.json")
    if not (desk_path.exists() and snap_path.exists() and ov_path.exists()):
        pytest.skip("2026-W52 report artifacts not present")

    snap = json.loads(snap_path.read_text(encoding="utf-8"))
    desk = json.loads(desk_path.read_text(encoding="utf-8"))
    ov = json.loads(ov_path.read_text(encoding="utf-8"))

    errs, warns = schematic.validate(
        desk["desk_schematic"],
        snap,
        mode="video",
        beats=desk["video"]["beats"],
        cited_values=desk["cited_values"],
    )
    assert errs == [], errs
    assert warns == [], warns
    assert desk["video"]["selected_title"] == "Repo Tails Widened — Did Cash Freeze? | Liquidity · W52"
    assert len(desk["video"]["selected_title"]) <= 90
    assert desk["desk_schematic"]["archetype"] == "simple_flow"
    assert len(desk["desk_schematic"]["nodes"]) == 4
    assert desk["data_dates_line"] == "NY Fed Dec 23–24 · H.4.1 Dec 16 · Q3 2026 GDP"
    assert isinstance(desk.get("score_delta_note"), str) and desk["score_delta_note"].strip()

    # Zero score leaks in narrative/masthead/beats/meta_badges and overview liquidity card
    score_re = re.compile(r"\+1/4|\b0/4\b|\bscore\b", re.I)
    for field_val in [
        desk["thesis_headline"],
        desk["deck"],
        desk["thesis_pullquote"],
        json.dumps(desk["meta_badges"]),
        json.dumps(desk["essay_paragraphs"]),
        json.dumps(desk["video"]["beats"]),
    ]:
        assert not score_re.search(field_val), f"Score leak found in: {field_val[:120]}"
    assert not re.search(r"\+1/4|\b0/4\b|liquidity score", ov["summary_paragraph"], re.I)
    liq_card = next(c for c in ov["desk_cards"] if c["desk_id"] == "liquidity")
    assert liq_card["score_badge"] == ""
    assert not score_re.search(json.dumps(liq_card))

    # Zero visible/spoken disclaimers in desk narrative/beats
    assert desk["video"]["disclosure"]["spoken_line"] == ""
    disc_re = re.compile(
        r"not investment advice|educational market analysis|synthetic voice|generated visuals",
        re.I,
    )
    assert not disc_re.search(json.dumps(desk["essay_paragraphs"]))
    assert not disc_re.search(json.dumps(desk["video"]["beats"]))

    # Required W52 cited_values hygiene
    cited_ids = {c["id"] for c in desk["cited_values"]}
    assert "sofr_p1" in cited_ids and "sofr_p99" in cited_ids
    assert "disp_window_n" not in cited_ids

    beats_by_step = {
        b["schematic_step"]: b["spoken_text"].lower()
        for b in desk["video"]["beats"]
        if b.get("schematic_step")
    }
    for step in desk["desk_schematic"]["steps"]:
        sid = step["step_id"]
        assert sid in beats_by_step, f"step {sid} not linked to any beat"
        assert step["cue_phrase"].lower() in beats_by_step[sid], f"cue_phrase missing in beat for {sid}"
    for b in desk["video"]["beats"]:
        assert set(b["flags"]) <= {"P", "S", "inv"}
    assert len(ov["desk_cards"]) == 6
    assert 70 <= len(ov["summary_paragraph"].split()) <= 100
    assert 340 <= sum(len(p["text"].split()) for p in desk["essay_paragraphs"]) <= 440
    spoken_no_slate = sum(
        len(b["spoken_text"].split()) for b in desk["video"]["beats"] if b["chapter"] != "End Slate"
    )
    assert 300 <= spoken_no_slate <= 375

    # v4.1 hook non-spoiler, clean GDP/source labels, and cut-regression guards
    b0 = next(b for b in desk["video"]["beats"] if b["id"] == "b0")
    assert not re.search(r"\b(?:normal|zero|no\s+breach|stays?\s+calm)\b", b0["spoken_text"], re.I)
    narrative_blob = json.dumps(desk["essay_paragraphs"]) + json.dumps(desk["video"]["beats"])
    assert not re.search(r"2s10s|two-to-ten|late november|non-turn|2026-07-01\s+stamp", narrative_blob, re.I)
    assert "stamp" not in desk["data_dates_line"].lower()
    assert not re.search(r"H\.15|DGS10|DGS2", json.dumps(desk["sources"]), re.I)


def _sample_simple_flow() -> dict:
    return {
        "schema_version": "1.0",
        "id": "sf_test",
        "archetype": "simple_flow",
        "alt": "Four-card flow from reserves to backstop.",
        "aria_label": "Simple flow test diagram",
        "caption": "Mechanism versus this week.",
        "source_note": "FRED H.4.1 Dec 16; NY Fed Dec 23–24.",
        "grid": {"cols": 4, "rows": 1},
        "nodes": [
            {
                "id": "reserves",
                "state": "normal",
                "status_label": "Normal",
                "label": "01 · Bank Reserves",
                "mechanism": "Banks hold cash above the 8% scarce line.",
                "value_snapshot_key": "liquidity.fred_liq.wresbal_latest_t",
                "value_format": "t_usd",
                "sublabel": "H.4.1 Dec 16",
                "column": 0,
                "row": 0,
            },
            {
                "id": "floor",
                "state": "drift",
                "status_label": "Mild drift",
                "label": "02 · Repo Floor",
                "mechanism": "Overnight repo clears near the Fed's floor.",
                "value_snapshot_key": "liquidity.fred_liq.walcl_latest_t",
                "value_format": "t_usd",
                "sublabel": "Dec 23 · 5d med +2 bp",
                "column": 1,
                "row": 0,
            },
            {
                "id": "tails",
                "state": "deviation",
                "status_label": "Deviation",
                "label": "03 · Price Tails",
                "mechanism": "Most overnight trades cluster near the median.",
                "value_snapshot_key": "sofr_rates.latest.sofr_disp_bp",
                "value_format": "bp",
                "sublabel": "p99−p1 · 73rd pct · Dec 23",
                "column": 2,
                "row": 0,
            },
            {
                "id": "backstop",
                "state": "normal",
                "status_label": "Normal",
                "label": "04 · Fed Backstop",
                "mechanism": "Standing Repo offers cash at 4.25%.",
                "value_snapshot_key": "liquidity.series.srf.latest_offering_rate",
                "value_format": "rate_pct",
                "sublabel": "Dec 24 · $0.00B",
                "column": 3,
                "row": 0,
            },
        ],
        "edges": [
            {"id": "e1", "from": "reserves", "to": "floor", "polarity": "neutral", "weight": 2, "routing": "orthogonal"},
            {"id": "e2", "from": "floor", "to": "tails", "polarity": "negative", "weight": 2, "routing": "orthogonal"},
            {"id": "e3", "from": "tails", "to": "backstop", "polarity": "neutral", "weight": 2, "routing": "orthogonal"},
        ],
        "steps": [
            {"step_id": "s1", "highlight_nodes": ["reserves"], "highlight_edges": ["e1"], "cue_phrase": "bank reserves"}
        ],
    }


def test_simple_flow_validation_rendering_id_disjointness_and_xss():
    spec = _sample_simple_flow()
    snap = _sample_snapshot()
    errs, warns = schematic.validate(
        spec, snap, mode="video", beats=[{"id": "b1", "schematic_step": "s1"}]
    )
    assert errs == [] and warns == []

    # Invalid state, overlong mechanism/status_label, unbound value_display
    bad = copy.deepcopy(spec)
    bad["nodes"][0]["state"] = "panicked"
    bad["nodes"][1]["mechanism"] = "M" * 125
    bad["nodes"][2]["status_label"] = "S" * 45
    bad["nodes"][3].pop("value_snapshot_key")
    bad["nodes"][3]["value_display"] = "99.9%"
    errs, _ = schematic.validate(bad, snap, cited_values=[{"value": "4.25%"}])
    assert any("state must be one of" in e for e in errs)
    assert any("mechanism length" in e for e in errs)
    assert any("status_label length" in e for e in errs)
    assert any("value_display" in e for e in errs)

    # Desktop + mobile SVG rendering contract
    svg_d = schematic.render_svg(spec, variant="desktop", snapshot=snap)
    svg_m = schematic.render_svg(spec, variant="mobile", snapshot=snap)
    assert 'viewBox="0 0 784 ' in svg_d
    assert "<style" not in svg_d and "<style" not in svg_m
    assert "xlink:href" not in svg_d and "xlink:href" not in svg_m
    assert 'aria-hidden="true"' in svg_d and 'aria-hidden="true"' in svg_m
    assert "● Normal" in svg_d and "◐ Mild drift" in svg_d and "▲ Deviation" in svg_d
    assert "#3D4F44" in svg_d and "#8C3B2B" in svg_d and "#5C6166" in svg_d
    # 8% rust tint used strictly for the single deviation card
    assert svg_d.count("#F6ECE9") == 1
    # Disjoint IDs across desktop vs mobile SVGs in same DOM
    ids_d = set(re.findall(r'\sid="([^"]+)"', svg_d))
    ids_m = set(re.findall(r'\sid="([^"]+)"', svg_m))
    assert ids_d and ids_m and ids_d.isdisjoint(ids_m)
    assert any(i.startswith("sf_test_mob_") for i in ids_m)

    # Strict XSS escaping across simple_flow-specific fields
    xss = copy.deepcopy(spec)
    xss["nodes"][0]["mechanism"] = '<script>alert(1)</script> & "m"'
    xss["nodes"][0]["status_label"] = '<img src=x onerror=1>'
    xss["nodes"][0]["label"] = '<b>01</b>'
    xss["nodes"][0]["sublabel"] = "A & B <c>"
    out = schematic.render_svg(xss, variant="desktop", snapshot=snap)
    assert "<script>" not in out and "<img " not in out and "<b>" not in out
    assert "&lt;script&gt;" in out and "&lt;img src=x onerror=1&gt;" in out and "&amp;" in out
