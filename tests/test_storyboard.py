"""Focused unit tests for v4.1 `context_pack`, `storyboard_check`, `verify`, and `cli` hooks."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from market_research import cli, jobs, verify
from market_research.video import bundle, context_pack, storyboard_check


def test_context_pack_liquidity_verified_facts_and_generic_fallback():
    snap_path = Path("reports/2026-W52/snapshot.json")
    if not snap_path.exists():
        pytest.skip("local reports/2026-W52/snapshot.json is not in git (run locally)")
    snapshot = json.loads(snap_path.read_text(encoding="utf-8"))

    pack = context_pack.build_context_pack(snapshot, "liquidity")
    assert pack["schema_version"] == "4.0"
    assert pack["desk_id"] == "liquidity"
    assert pack["upcoming_turns"] == [{"date": "2026-12-31", "kind": "year-end turn"}]
    assert pack["plumbing"]["gdp_quarter"] == "Q3 2026"
    assert pack["plumbing"]["other_liabilities_t"] == 2.4901
    assert pack["plumbing"]["net_liquidity_d1w_b"] == -104.0

    srf_by_dt = {row["date"]: row["accepted_b"] for row in pack["srf_turn_history"]}
    assert srf_by_dt["2025-12-31"] == 74.6
    assert srf_by_dt["2026-11-30"] == 41.67
    assert srf_by_dt["2026-12-18"] == 1.0
    assert srf_by_dt["2026-12-24"] == 0.0
    assert pack["srf_latest_offering_rate"] == 4.25

    dist = pack["sofr_distribution"]
    assert dist["disp_1y_max"] == {"date": "2026-12-10", "bp": 28.0}
    assert dist["disp_badge"]["state"] == "drift"
    assert dist["iqr_bp"] == 8.0
    assert dist["iqr_pctile_1y"] == 92.6
    assert dist["iqr_badge"]["state"] == "deviation"
    assert len(dist["sofr_tgcr_recent_5"]) == 5
    assert any("scalar" in c.lower() for c in pack["caveats"])

    # Generic check replaced with rich verified extractors across all 5 remaining desks.
    eq = context_pack.build_context_pack(snapshot, "equities")
    assert eq["desk_id"] == "equities"
    assert len(eq["regime_flips"]) == 4
    assert len(eq["regime_history_12w"]) == 12
    assert eq["breadth_internals"]["buckets"]["industries"]
    assert {r["key"] for r in eq["positioning"]} == {"es_lev", "es_am", "ndx_lev"}
    assert eq["upcoming_turns"] == [{"date": "2026-12-31", "kind": "year-end turn"}]

    rt = context_pack.build_context_pack(snapshot, "rates")
    assert rt["curve"]["tenors"]
    assert rt["decomp_10y"]["nominal_bp"] == 5.0
    assert "effr" in rt["fed_path"]
    assert any("THREEFYTP10" in w for w in rt["warnings"])
    assert {r["key"] for r in rt["positioning"]} == {"ust2_lev", "ust10_lev", "ust30_lev"}

    cv = context_pack.build_context_pack(snapshot, "credit-vol")
    hy = next(r for r in cv["instruments"] if r["key"] == "hy_oas")
    assert hy["oas_bp"] == 355.0
    assert round(cv["vol"]["vrp"], 1) == -6.2
    assert {r["key"] for r in cv["positioning"]} == {"vix_lev"}

    gm = context_pack.build_context_pack(snapshot, "gold-metals")
    assert gm["gold_fv"]["level_fit"]["out_of_domain"] is True
    assert gm["gold_fv"]["chg26w_fit"]["attribution"]["real10_pct"]
    assert gm["miners_beta"]["gdx"]
    assert {r["key"] for r in gm["positioning"]} == {"gold_mm", "silver_mm", "copper_mm"}

    glb = context_pack.build_context_pack(snapshot, "global-macro")
    assert glb["corr_breaks"]["total_breaks"] == 18
    assert glb["corr_breaks"]["strong_breaks_z28_count"] == 8
    assert glb["corr_breaks"]["strong_ust10_breaks_count"] == 4
    assert glb["corr_breaks"]["strong_real10_breaks_count"] == 4
    assert glb["corr_breaks"]["nominal_ust10_breaks_count"] == 6
    assert (
        glb["corr_breaks"]["reconciliation_note"]
        == "18 total flagged breaks in snapshot; 8 strong (4 UST10 + 4 real10), 6 nominal UST10 pairs overall."
    )
    jpy = next(r for r in glb["positioning"] if r["key"] == "jpy_lev")
    assert jpy["inverse_price"] is True
    assert any("DTWEXBGS" in w for w in glb["warnings"])


def test_calibrated_state_and_quarter_label():
    assert context_pack.calibrated_state(45.0)["state"] == "normal"
    assert context_pack.calibrated_state(73.4)["state"] == "drift"
    assert context_pack.calibrated_state(92.6)["state"] == "deviation"
    assert context_pack.calibrated_state(20.0, beyond_trigger=True)["state"] == "deviation"
    assert context_pack.format_quarter_label("2026-07-01") == "Q3 2026"
    assert context_pack.format_quarter_label("2026-01-01") == "Q1 2026"
    assert context_pack.format_quarter_label("2026-04-01") == "Q2 2026"
    assert context_pack.format_quarter_label("2026-10-01") == "Q4 2026"


def _sample_desk_for_sb() -> dict:
    return {
        "video": {
            "beats": [
                {
                    "id": "b1",
                    "spoken_text": "Repo tails widened at year-end. Did overnight cash freeze?",
                },
                {
                    "id": "b2",
                    "spoken_text": "Treasury rebuilt cash while bank reserves held near nine percent.",
                },
            ]
        }
    }


def _sample_storyboard() -> dict:
    return {
        "schema_version": "4.0",
        "desk_id": "liquidity",
        "week": "2026-W52",
        "scenes": [
            {
                "id": "hook_w52",
                "idPrefix": "hook_w52",
                "archetype": "hook_title",
                "beat_id": "b1",
                "headline": "Repo Tails Widened. Did Cash Freeze?",
                "start_cue": "Repo tails widened",
                "veo_theme": "atrium_dawn",
                "blog_embed": False,
            },
            {
                "id": "flow_w52",
                "idPrefix": "flow_w52",
                "archetype": "flow_waterfall",
                "beat_id": "b2",
                "headline": "Treasury Cash vs Bank Reserves",
                "start_cue": "Treasury rebuilt cash",
                "reveals": [{"cue_word": "bank reserves"}],
                "blog_embed": True,
                "caption": "SOFR spread held at 15 bp.",
            },
        ],
        "end_slate": {
            "sources": [{"label": "NY Fed SOFR", "date": "2026-12-23"}],
        },
    }


def test_storyboard_check_valid_and_catches_errors():
    errs, warns = storyboard_check.validate_storyboard(_sample_storyboard(), desk_json=_sample_desk_for_sb())
    assert errs == []
    assert warns == []

    bad = _sample_storyboard()
    bad["scenes"][0]["id"] = "Bad-ID!"
    bad["scenes"][0]["headline"] = "Repo tails widened and cash stays calm normal zero today"
    bad["scenes"][1]["start_cue"] = "not in spoken text"
    bad["scenes"][1]["reveals"] = [{"cue_word": "missing cue"}]
    bad["scenes"][1]["caption"] = "Cold Open SECTION 2 2026-07-01 stamp liquidity.series.srf 15.0 bp"
    bad["scenes"][1]["blog_embed"] = "yes"
    bad["end_slate"]["sources"] = []

    b_errs, b_warns = storyboard_check.validate_storyboard(bad, desk_json=_sample_desk_for_sb())
    joined = "\n".join(b_errs)
    assert "id must match" in joined
    assert "exceeds 7 words" in joined
    assert "hook_title spoiler" in joined
    assert "start_cue" in joined
    assert "cue_word" in joined
    assert "Cold Open label" in joined
    assert "SECTION N label" in joined
    assert "raw date stamp" in joined
    assert "raw JSON path" in joined
    assert "blog_embed must be a boolean" in joined
    assert "end_slate.sources" in joined
    assert b_warns == []

    # Mixed precision warning when both "15 bp" and "15.0 bp" appear.
    mixed = _sample_storyboard()
    mixed["scenes"][0]["subtitle"] = "Dispersion reached 15.0 bp."
    m_errs, m_warns = storyboard_check.validate_storyboard(mixed, desk_json=_sample_desk_for_sb())
    assert m_errs == []
    assert any("Mixed bp precision" in w for w in m_warns)

    # Duplicate idPrefix and out-of-order start_cue / reveals[].cue_word fail.
    dup = _sample_storyboard()
    dup["scenes"][1]["idPrefix"] = "hook_w52"
    d_errs, _ = storyboard_check.validate_storyboard(dup, desk_json=_sample_desk_for_sb())
    assert any("duplicate idPrefix" in e for e in d_errs)

    ooo = _sample_storyboard()
    ooo["scenes"][0]["start_cue"] = "Treasury rebuilt cash"
    ooo["scenes"][1]["start_cue"] = "Repo tails widened"
    ooo["scenes"][0].pop("beat_id")
    ooo["scenes"][1].pop("beat_id")
    ooo["scenes"][1]["reveals"] = [{"cue_word": "did overnight"}]
    ooo_errs, _ = storyboard_check.validate_storyboard(ooo, desk_json=_sample_desk_for_sb())
    assert any("start_cue" in e and "chronological order" in e for e in ooo_errs)

    rev_ooo = _sample_storyboard()
    rev_ooo["scenes"][1]["reveals"] = [{"cue_word": "nine percent"}, {"cue_word": "bank reserves"}]
    r_errs, _ = storyboard_check.validate_storyboard(rev_ooo, desk_json=_sample_desk_for_sb())
    assert any("cue_word" in e and "chronological order" in e for e in r_errs)


def test_verify_jobs_and_cli_render_assets_for_storyboard(tmp_path: Path):
    res = verify.classify([("A", "reports/2026-W52/video/weekly_playlist.json")], week="2026-W52", mode="weekly")
    assert res["errors"] == []
    assert res["ok"] == ["A reports/2026-W52/video/weekly_playlist.json"]
    res_pulse = verify.classify([("A", "reports/2026-W52/video/weekly_playlist.json")], week="2026-W52", mode="pulse")
    assert res_pulse["errors"]
    assert "video-weekly-playlist" in jobs.BLOCKED_MR_SUBCOMMANDS
    assert "video-weekly-playlist" in cli.AGENT_BLOCKED_COMMANDS

    # _check_render_assets inspects both top-level and props.veo_theme values.
    missing = cli._check_render_assets(
        {"acts": []},
        tmp_path / "video",
        None,
        is_desk=True,
        storyboard={
            "scenes": [
                {"id": "s1", "veo_theme": "atrium_dawn"},
                {"id": "s2", "props": {"veo_theme": "gold_vault"}},
            ]
        },
    )
    assert "video/public/veo/atrium_dawn.mp4" in missing
    assert "video/public/veo/gold_vault.mp4" in missing

    # build_desk_bundle passes storyboard through cleanly.
    wd = tmp_path / "2026-W52"
    wd.mkdir()
    (wd / "snapshot.json").write_text(json.dumps({"week": "2026-W52", "asof": "2026-12-25"}), encoding="utf-8")
    sb = _sample_storyboard()
    out = bundle.build_desk_bundle(wd, "liquidity", desk_json={"video": {"beats": []}}, storyboard=sb)
    assert out["storyboard"] == sb


def test_align_manifest_exports_spoken_words_verbatim_and_bundle_loads(tmp_path: Path):
    import wave

    from market_research.video import align, config as vconfig

    vdir = tmp_path / "2026-W52" / "video" / "desks" / "liquidity"
    lines = vdir / "lines"
    lines.mkdir(parents=True)
    sr = 48000
    wav_p = lines / "b1_t0_narrator.wav"
    with wave.open(str(wav_p), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(bytes(sr * 4))  # 1.0s stereo

    spoken_line = "Start with the pipes and watch the middle half."
    manifest = {
        "week": "2026-W52",
        "turns": [
            {
                "act": 1,
                "chapter_title": "Plumbing",
                "beat_id": "b1",
                "turn_index": 0,
                "speaker": "narrator",
                "display_text": "Pipes ($6.75T)",
                "spoken_text": spoken_line,
                "wav": wav_p.name,
                "gap_after_ms": 0,
            }
        ],
    }
    align.align_manifest(manifest, vdir, vconfig.EpisodeConfig(), use_whisper=False)
    disp_words = json.loads((vdir / "words.json").read_text(encoding="utf-8"))
    spk_words = json.loads((vdir / "spoken_words.json").read_text(encoding="utf-8"))
    assert [w["word"] for w in disp_words] == ["Pipes", "($6.75T)"]
    assert [w["word"] for w in spk_words] == spoken_line.split()
    assert all(w["beat_id"] == "b1" and w["speaker"] == "narrator" for w in spk_words)

    wd = tmp_path / "2026-W52"
    (wd / "snapshot.json").write_text(json.dumps({"week": "2026-W52", "asof": "2026-12-25"}), encoding="utf-8")
    out = bundle.build_desk_bundle(wd, "liquidity", desk_json={"video": {"beats": []}})
    assert [w["word"] for w in out["spoken_words"]] == spoken_line.split()
