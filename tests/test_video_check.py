"""Offline unit tests for Phase 1 video pipeline (config, failover, parity validator, bundle)."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from market_research.video import bundle, config as vconfig, gcp, script_check


def _sample_snapshot() -> dict:
    return {
        "week": "2026-W52",
        "asof": "2026-12-25",
        "warnings": ["DTWEXBGS stale"],
        "regime": {"score": 5, "label": "Risk-on"},
        "prev_week": {"regime": {"score": 0}, "curve_regime": {"label": "Steepening", "history": [1, 2, 3]}},
        "instruments": [
            {"key": "ust10", "label": "10Y UST", "group": "rates", "unit": "yield", "last": 5.04, "z_1w": 0.4, "prelim": True},
            {"key": "spx", "label": "S&P 500", "group": "equities", "unit": "price", "last": 7391.33, "z_1w": 0.8},
            {"key": "bfly_2s5s10s", "label": "2s5s10s", "group": "rates", "unit": "bp", "last": 12.0, "z_1w": 0.2},
            {"key": "vix", "label": "VIX", "group": "regime_inputs", "unit": "price", "last": 14.8, "z_1w": -0.8},
        ],
        "positioning": [
            {"key": "jpy_lev", "label": "JPY", "price_unit": "price", "inverse_price": True, "price_chg_4w": 1.74},
            {"key": "ust10_lev", "label": "10Y UST", "price_unit": "yield", "inverse_price": True, "price_chg_4w": 10.0},
        ],
        "watch_scorecard": {"week": "2026-W51", "hit": 3, "total": 10, "items": [{"key": "spx"}, {"key": "googl"}]},
        "liquidity": {"score": 1, "max": 4, "series": {"net_liquidity": {"dates": ["2026-01-01"], "values": [6.1]}}},
        "vol": {"vrp": -6.2, "vix_vix3m": {"dates": ["2026-12-25"], "values": [0.79]}},
        "gold_fv": {"level_fit": {"out_of_domain": True}, "chg26w_fit": {"residual_26w_pct": 2.53}},
        "z_dist": {"n": 2, "median": 0.6, "iqr": 0.4, "n_pos2": 0, "n_neg2": 0},
    }


def _valid_script() -> dict:
    return {
        "schema_version": "1.0",
        "week": "2026-W52",
        "asof": "2026-12-25",
        "selected_title": "5% Yields vs. +5 Risk-On: What Breaks First?",
        "thumbnail_spec": {"backdrop_prompt": "dark ocean dusk", "hook_words": "5% VS RISK-ON", "badge_text": "+5/8"},
        "disclosure": {"educational_only": True, "synthetic_media": True},
        "acts": [
            {
                "act": 1,
                "chapter_title": "The 5% Paradox",
                "veo_theme": "opening_horizon",
                "beats": [
                    {
                        "beat_id": "a1_b1",
                        "visual_kind": "VeoBackdrop",
                        "layout": "D",
                        "flags": ["P"],
                        "pause_after_ms": 350,
                        "turns": [
                            {
                                "speaker": "strategist",
                                "display_text": "Risk-on at +5/8 while the inflation target stays distant and 10Y yields hit 5.04%.",
                                "spoken_text": "Risk-on at plus five of eight while the inflation target stays distant and ten-year yields hit five point zero four percent.",
                                "cited_values": [
                                    {"ref": "regime.score", "display": "+5/8", "value": 5, "unit": "score"},
                                    {"ref": "instruments.ust10.last", "display": "5.04%", "value": 5.04, "unit": "pct"},
                                ],
                            },
                            {
                                "speaker": "skeptic",
                                "display_text": "Hold on — that move printed on thin holiday tape.",
                                "spoken_text": "Hold on, that move printed on thin holiday tape.",
                                "cited_values": [],
                            },
                        ],
                    }
                ],
            },
            {
                "act": "slate",
                "chapter_title": "End Slate",
                "beats": [
                    {
                        "beat_id": "slate_b1",
                        "visual_kind": "EndSlate",
                        "layout": "B",
                        "pause_after_ms": 900,
                        "turns": [
                            {
                                "speaker": "strategist",
                                "display_text": "Sources and 106-series data stay frozen at weekly-market-dashboard.vercel.app — updated next Saturday.",
                                "spoken_text": "Sources and one hundred six series data stay frozen at weekly dash market dash dashboard dot vercel dot app.",
                                "cited_values": [],
                            }
                        ],
                    }
                ],
            },
        ],
    }


def test_config_loads_and_defaults_to_account2():
    cfg = vconfig.load_video_config()
    assert cfg.models.script_agy_model == "gemini-helium-high"
    assert cfg.episode.fps == 24
    assert cfg.gcp_profiles[0].name == "account2_sg"
    assert cfg.gcp_profiles[0].enabled is True
    assert cfg.gcp_profiles[1].name == "account1_in"
    assert cfg.gcp_profiles[1].enabled is False


def test_validate_script_passes_valid_and_allows_inflation_target():
    errors, _warnings = script_check.validate_script(_valid_script(), _sample_snapshot(), strict_word_floor=False)
    assert errors == []


def test_validate_script_catches_sign_scale_banlist_filler_and_veo_dense():
    s = _valid_script()
    t0 = s["acts"][0]["beats"][0]["turns"][0]
    t0["display_text"] = "Great point! Your watchlist should watch below 100 — wrong if yields hit 5.04%."
    t0["spoken_text"] = "[laughs] Host: let's dive into your holdings."
    t0["cited_values"] = [
        {"ref": "regime.score", "display": "-5", "value": -5, "unit": "score"},
        {"ref": "instruments.ust10.last", "display": "504%", "value": 504.0, "unit": "pct"},
    ]
    s["acts"][0]["beats"].append({
        "beat_id": "a1_b2",
        "visual_kind": "AnimatedDAG",
        "layout": "D",
        "veo_theme": "macro_liquidity",
        "turns": [{"speaker": "strategist", "display_text": "Chain.", "spoken_text": "Chain."}],
    })
    errors, _ = script_check.validate_script(s, _sample_snapshot(), strict_word_floor=False)
    joined = "\n".join(errors)
    assert "SIGN FLIP" in joined
    assert "unit/scale mismatch" in joined
    assert "personal watchlist/holdings" in joined
    assert "forward single-stock trigger" in joined
    assert "forecast probability call" in joined
    assert "great point" in joined
    assert "stage direction" in joined
    assert "Veo b-roll must never sit behind dense visual" in joined


def test_validate_script_caps_rrg_cot_and_inverse_price_warning():
    s = _valid_script()
    s["acts"][0]["beats"].append({
        "beat_id": "a1_rrg",
        "visual_kind": "AnimatedRRG",
        "layout": "A",
        "highlight_series": ["a", "b", "c", "d", "e", "f", "g", "h"],
        "turns": [],
    })
    s["acts"][0]["beats"].append({
        "beat_id": "a1_cot",
        "visual_kind": "CotPhaseQuadrant",
        "layout": "B",
        "focus_keys": ["a", "b", "c", "d", "e"],
        "turns": [{
            "speaker": "skeptic",
            "display_text": "JPY rose 1.74%.",
            "spoken_text": "Yen pair rose one point seven four percent.",
            "cited_values": [{"ref": "positioning.jpy_lev.price_chg_4w", "display": "+1.74%", "value": 1.74, "unit": "pct"}],
        }],
    })
    errors, warnings = script_check.validate_script(s, _sample_snapshot(), strict_word_floor=False)
    assert any("AnimatedRRG" in e for e in errors)
    assert any("CotPhaseQuadrant" in e for e in errors)
    assert any("inverse_price" in w for w in warnings)


def test_vertex_pool_fail_closed_env_and_monthly_failover(tmp_path: Path):
    with pytest.raises(gcp.VertexEnvError):
        gcp.assert_vertex_only_env({"GEMINI_API_KEY": "should-block"})

    cfg = vconfig.VideoConfig(
        models=vconfig.ModelsConfig(),
        voices=vconfig.VoicesConfig(),
        episode=vconfig.EpisodeConfig(),
        cache=vconfig.CacheConfig(),
        youtube=vconfig.YouTubeConfig(),
        gcp_profiles=(
            vconfig.GcpProfile("acct2", "proj2", "proj2", "SGD", 12.91, 8.0, "unused", enabled=True, stop_at_limit=True),
            vconfig.GcpProfile("acct1", "proj1", "proj1", "INR", 925.0, 800.0, "unused", enabled=True, stop_at_limit=True),
        ),
    )
    ledger = tmp_path / "usage_ledger.jsonl"
    # Prior month spend must NOT trigger current-month breaker
    gcp.record_usage(ledger, profile=cfg.gcp_profiles[0], kind="veo", model="veo", location="us-central1",
                     est_cost=7.9, ts=datetime(2026, 11, 15, tzinfo=timezone.utc), meta={"project_id": "secret-id"})
    assert "secret-id" not in ledger.read_text()

    calls: list[str] = []

    def fake_factory(profile: vconfig.GcpProfile, _loc: str):
        return profile.name

    def fail_on_spend_cap(client, _profile):
        calls.append(client)
        if client == "acct2":
            raise RuntimeError("429 RESOURCE_EXHAUSTED: spend cap exceeded")
        return "ok-from-acct1"

    pool = gcp.VertexClientPool(cfg, ledger_path=ledger, client_factory=fake_factory, env={})
    res, used = pool.run(kind="tts", model="gemini-3.8-flash-tts", location="global", est_cost=0.5, fn=fail_on_spend_cap, month="2026-12")
    assert res == "ok-from-acct1"
    assert used.name == "acct1"
    assert calls == ["acct2", "acct1"]

    # Non-billing 400 error must NOT fail over silently
    def bad_req(_client, _profile):
        raise ValueError("400 INVALID_ARGUMENT: bad duration")

    with pytest.raises(ValueError, match="400 INVALID_ARGUMENT"):
        pool.run(kind="veo", model="veo", location="us-central1", est_cost=0.5, fn=bad_req, month="2026-12")

    # Exhaust acct2 in 2026-12 ledger -> skips straight to acct1 without calling acct2
    gcp.record_usage(ledger, profile=cfg.gcp_profiles[0], kind="veo", model="veo", location="us-central1",
                     est_cost=7.8, ts=datetime(2026, 12, 20, tzinfo=timezone.utc))
    calls.clear()
    _, used2 = pool.run(kind="tts", model="tts", location="global", est_cost=0.5,
                        fn=lambda c, _p: (calls.append(c), "ok")[1], month="2026-12")
    assert used2.name == "acct1"
    assert calls == ["acct1"]


def test_build_episode_bundle_sanitizes_holdings_splits_cot_and_strips_bloat(tmp_path: Path):
    wd = tmp_path / "2026-W52"
    wd.mkdir()
    (wd / "snapshot.json").write_text(json.dumps(_sample_snapshot()))
    (wd / "map.json").write_text(json.dumps({
        "mindmap": {"branches": [{"label": "Your holdings", "items": ["Check your core trio"]}]},
        "causal": {"nodes": [{"id": "n1", "label": "Your holdings", "detail": "Check your holdings"}]},
    }))
    (wd / "weekly_closes.csv").write_text("date,vvix,vix9d\n2026-12-18,95.2,14.1\n2026-12-25,88.0,11.5\n")

    out = bundle.build_episode_bundle(wd)
    assert out["schema_version"] == "1.0"
    assert out["storymap"]["mindmap"]["branches"][0]["label"] == "Focus set"
    assert "core trio" not in out["storymap"]["mindmap"]["branches"][0]["items"][0].lower()
    assert out["storymap"]["causal"]["nodes"][0]["label"] == "Focus set"
    assert "holdings" not in out["storymap"]["causal"]["nodes"][0]["detail"].lower()
    assert len(out["positioning"]["price_contracts"]) == 1
    assert len(out["positioning"]["yield_contracts"]) == 1
    assert "history" not in out["prev_week"]["curve_regime"]
    # Excludes diagnostic key bfly_2s5s10s and regime_inputs vix
    assert out["z_dist"]["values"] == [0.4, 0.8]
    assert out["vol"]["csv_history"]["vvix"]["values"] == [95.2, 88.0]


def test_vertex_pool_sgd_to_inr_cost_conversion_and_ledger_hygiene(tmp_path: Path, caplog: pytest.LogCaptureFixture):
    cfg = vconfig.VideoConfig(
        models=vconfig.ModelsConfig(),
        voices=vconfig.VoicesConfig(),
        episode=vconfig.EpisodeConfig(),
        cache=vconfig.CacheConfig(),
        youtube=vconfig.YouTubeConfig(),
        gcp_profiles=(
            vconfig.GcpProfile("acct2_sg", "proj2", "proj2", "SGD", 12.91, 8.0, "unused", enabled=True, stop_at_limit=True),
            vconfig.GcpProfile("acct1_in", "proj1", "proj1", "INR", 925.0, 800.0, "unused", enabled=True, stop_at_limit=True),
        ),
    )
    ledger = tmp_path / "usage_ledger.jsonl"

    class _RateLimitErr(RuntimeError):
        code = 429

    def fail_sg(client, _profile):
        if client == "acct2_sg":
            raise _RateLimitErr("429 RESOURCE_EXHAUSTED: please try again later")
        return "ok-in"

    pool = gcp.VertexClientPool(
        cfg, ledger_path=ledger, client_factory=lambda p, _l: p.name, env={}
    )
    res, used = pool.run(
        kind="veo",
        model="veo",
        location="us-central1",
        est_cost_usd=0.60,
        fn=fail_sg,
        month="2026-12",
        meta={"note": f"loaded {Path.home() / '.config/adc.json'} and /Users/alice/secret.json"},
    )
    assert res == "ok-in"
    assert used.name == "acct1_in"
    rows = [json.loads(ln) for ln in ledger.read_text(encoding="utf-8").splitlines()]
    assert len(rows) == 1
    assert rows[0]["currency"] == "INR"
    assert rows[0]["est_cost"] == pytest.approx(0.60 * 95.0)
    assert str(Path.home()) not in rows[0]["meta"]["note"]
    assert "/Users/alice" not in rows[0]["meta"]["note"]
    assert (ledger.stat().st_mode & 0o777) == 0o600

    # INR spend breaker blocks at converted INR cost (NOT SGD undercount).
    with pytest.raises(gcp.SpendBreakerError):
        pool.run(
            kind="veo",
            model="veo",
            location="us-central1",
            est_cost_usd=8.0,  # 10.56 SGD > 8.0 and 760 INR + 57 INR = 817 > 800
            fn=lambda c, _p: c,
            month="2026-12",
        )

    # Corrupt row and mismatched currency row are skipped with warnings.
    with ledger.open("a", encoding="utf-8") as fh:
        fh.write("{not-json\n")
        fh.write(json.dumps({
            "ts": "2026-12-26T00:00:00Z", "profile": "acct1_in", "currency": "SGD", "est_cost": 500.0
        }) + "\n")
    with caplog.at_level("WARNING"):
        spent_inr = gcp.monthly_spend(ledger, "acct1_in", month="2026-12", currency="INR")
    assert spent_inr == pytest.approx(57.0)
    assert any("corrupt" in rec.message.lower() for rec in caplog.records)
    assert any("currency" in rec.message.lower() for rec in caplog.records)


def test_is_failover_error_structured_and_markers():
    class FakeApiError(Exception):
        def __init__(self, msg: str, *, code: int | None = None, status: str | None = None, details=None):
            super().__init__(msg)
            self.code = code
            self.status = status
            self.details = details

    assert gcp.is_failover_error(RuntimeError("429 RESOURCE_EXHAUSTED: please try again")) is True
    assert gcp.is_failover_error(RuntimeError("402 Payment Required: insufficient_funds")) is True
    assert gcp.is_failover_error(RuntimeError("429 Rate limit exceeded: requests per minute — try again")) is False
    assert gcp.is_failover_error(RuntimeError("400 INVALID_ARGUMENT: bad credit card field")) is False
    assert gcp.is_failover_error(RuntimeError("attribution credit is required")) is False
    assert gcp.is_failover_error(
        FakeApiError("denied", code=403, status="PERMISSION_DENIED", details=[{"reason": "BILLING_DISABLED"}])
    ) is True
    assert gcp.is_failover_error(
        FakeApiError("slow down", code=429, status="RESOURCE_EXHAUSTED", details=[{"reason": "RATE_LIMIT_EXCEEDED"}])
    ) is False


def test_bundle_decimates_gold_and_srf_derives_scorecard_and_sanitizes_all_text(tmp_path: Path):
    wd = tmp_path / "2026-W52"
    wd.mkdir()
    snap = _sample_snapshot()
    snap["watch_scorecard"] = {
        "week": "2026-W51",
        "items": [
            {"key": "spx", "result": "hit"},
            {"key": "googl", "result": "hit"},
            {"key": "msft", "result": "hit"},
            *[{"key": f"x{i}", "result": "miss"} for i in range(7)],
        ],
    }
    snap["gold_fv"]["series"] = {
        "dates": [f"2024-01-{i}" for i in range(880)],
        "actual": [float(i) for i in range(880)],
        "benchmark": [float(i) * 0.9 for i in range(880)],
        "dxy": [100.0 + i * 0.01 for i in range(880)],
        "real10": [2.0 for _ in range(880)],
    }
    snap["liquidity"]["series"]["srf"] = {
        "dates": [f"2025-01-{i}" for i in range(498)],
        "accepted_b": [float(i) for i in range(498)],
        "turns": [i % 2 for i in range(498)],
        "latest_offering_rate": 4.25,
    }
    (wd / "snapshot.json").write_text(json.dumps(snap))
    (wd / "map.json").write_text(json.dumps({
        "mindmap": {"center": "Check your holdings vs yields", "branches": []},
        "causal": {"nodes": [], "edges": [{"from": "a", "to": "b", "label": "hits your watchlist"}]},
    }))
    (wd / "threads.json").write_text(json.dumps({
        "week": "2026-W52",
        "threads": [{"id": "t1", "title": "Your holdings risk", "updates": [{"week": "W52", "text": "watch your core trio"}]}],
    }))

    out = bundle.build_episode_bundle(wd)
    gfs = out["gold_fv"]["series"]
    assert 100 <= len(gfs["dates"]) <= 130
    assert len(gfs["actual"]) == len(gfs["benchmark"]) == len(gfs["dxy"]) == len(gfs["real10"]) == len(gfs["dates"])
    assert gfs["dates"][-1] == "2024-01-879"

    srf = out["liquidity"]["series"]["srf"]
    assert 95 <= len(srf["dates"]) <= 115
    assert len(srf["accepted_b"]) == len(srf["turns"]) == len(srf["dates"])
    assert srf["latest_offering_rate"] == 4.25

    assert out["watch_scorecard"]["hit"] == 3
    assert out["watch_scorecard"]["total"] == 10
    assert len(out["watch_scorecard"]["items"]) == 1  # spx only

    assert "holdings" not in out["storymap"]["mindmap"]["center"].lower()
    assert "watchlist" not in out["storymap"]["causal"]["edges"][0]["label"].lower()
    assert "holdings" not in out["threads"]["threads"][0]["title"].lower()
    assert "core trio" not in out["threads"]["threads"][0]["updates"][0]["text"].lower()


def test_script_check_ratio_tolerance_and_spoken_runtime_veo():
    snap = _sample_snapshot()
    snap["corr_breaks"] = {"breaks": [{"corr_13w": 0.72}]}
    s = _valid_script()
    t0 = s["acts"][0]["beats"][0]["turns"][0]
    t0["cited_values"] = [{"ref": "corr_breaks.breaks.0.corr_13w", "display": "0.76", "value": 0.76, "unit": "ratio"}]
    # Make spoken_text long enough on Veo beat to exceed veo_max_total_s=75 while display_text stays short.
    t0["spoken_text"] = " ".join(["word"] * 200)
    ep = vconfig.EpisodeConfig(veo_max_total_s=75)
    errors, _ = script_check.validate_script(s, snap, cfg=ep, strict_word_floor=False)
    assert any("corr_breaks.breaks.0.corr_13w" in e and "tol ±0.005" in e for e in errors)
    assert any("Estimated Veo runtime" in e for e in errors)

    t0["cited_values"] = [{"ref": "corr_breaks.breaks.0.corr_13w", "display": "0.72", "value": 0.72, "unit": "ratio"}]
    t0["spoken_text"] = "Short spoken line."
    errors2, _ = script_check.validate_script(s, snap, cfg=ep, strict_word_floor=False)
    assert not any("corr_breaks.breaks.0.corr_13w" in e for e in errors2)
    assert not any("Estimated Veo runtime" in e for e in errors2)


def _sample_desk_json(*, mode: str = "active", spoken_words: int = 335) -> dict:
    w_chunk, rem = divmod(max(4, spoken_words - 16), 4)
    if mode == "quiet":
        beats = [
            {
                "id": "b1",
                "chapter": "Cold Open",
                "is_chapter_break": True,
                "speaker": "narrator",
                "display_text": "SRF stayed zero on Dec 24.",
                "spoken_text": " ".join(["cash"] * max(1, spoken_words // 2)),
                "schematic_step": None,
                "chart_key": None,
                "veo_theme": "atrium_dawn",
                "pause_after_ms": 1500,
                "flags": ["P"],
            },
            {
                "id": "b2",
                "chapter": "Watch",
                "is_chapter_break": True,
                "speaker": "narrator",
                "display_text": "Nothing triggered above +5 bp.",
                "spoken_text": " ".join(["floor"] * max(1, spoken_words - spoken_words // 2)),
                "schematic_step": "s1",
                "chart_key": None,
                "veo_theme": None,
                "pause_after_ms": 1500,
                "flags": [],
            },
        ]
    else:
        beats = [
            {
                "id": "b1",
                "chapter": "Cold Open",
                "is_chapter_break": True,
                "speaker": "narrator",
                "display_text": "SRF dropped back to zero on December 24 while repo dispersion moved up.",
                "spoken_text": "S R F dropped back to zero on December twenty fourth while repo dispersion moved up.",
                "hero_figure": {"value": "15.0 bp", "label": "SOFR p99-p1", "cue_word": "dispersion"},
                "schematic_step": None,
                "chart_key": None,
                "veo_theme": "atrium_dawn",
                "pause_after_ms": 1500,
                "flags": ["P"],
            },
            {
                "id": "b2",
                "chapter": "Plumbing",
                "is_chapter_break": True,
                "speaker": "narrator",
                "display_text": "Bank reserves connect Treasury cash and reverse repo to money markets.",
                "spoken_text": " ".join(["liquidity"] * w_chunk),
                "footnote": "WALCL $6.75T − TGA $924B − ON RRP $339B = $5.49T",
                "schematic_step": "s1",
                "chart_key": None,
                "veo_theme": None,
                "pause_after_ms": 1500,
                "flags": [],
            },
            {
                "id": "b3",
                "chapter": "Floor",
                "is_chapter_break": True,
                "speaker": "narrator",
                "display_text": "Overnight trades held near the Fed reserve-rate floor.",
                "spoken_text": " ".join(["funding"] * w_chunk),
                "schematic_step": "s1",
                "chart_key": None,
                "veo_theme": None,
                "pause_after_ms": 1500,
                "flags": [],
            },
            {
                "id": "b4",
                "chapter": "Tails",
                "is_chapter_break": True,
                "speaker": "narrator",
                "display_text": "Only upper-tail quotes stretched at year-end.",
                "spoken_text": " ".join(["quotes"] * w_chunk),
                "schematic_step": "s1",
                "chart_key": None,
                "veo_theme": None,
                "pause_after_ms": 1500,
                "flags": [],
            },
            {
                "id": "b5",
                "chapter": "Thresholds",
                "is_chapter_break": True,
                "speaker": "narrator",
                "display_text": "Four triggers mark a shift into January.",
                "spoken_text": " ".join(["floor"] * (w_chunk + rem)),
                "schematic_step": "s1",
                "chart_key": None,
                "veo_theme": None,
                "pause_after_ms": 1500,
                "flags": [],
            },
        ]
    return {
        "schema_version": "1.0",
        "desk_id": "liquidity",
        "week": "2026-W52",
        "mode": mode,
        "thesis_headline": "The Fed's Cash Floor Holds, Even as Repo Dispersion Jumps to p73",
        "deck": "SRF rolled off while SOFR dispersion widened to 15.0 bp.",
        "thesis_pullquote": "Calm headline funding masks marginal repo tail stress.",
        "meta_badges": [{"label": "SRF", "value": "$0.00B", "as_of": "2026-12-24"}],
        "essay_paragraphs": [{"id": "p1", "text": "Bank reserves rose while repo dispersion moved higher."}],
        "desk_schematic": {
            "schema_version": "1.0",
            "id": "liq_plumbing_w52",
            "alt": "Fed liabilities shape bank reserves.",
            "aria_label": "Liquidity plumbing diagram",
            "caption": "Dollar plumbing corridor.",
            "source_note": "NY Fed Dec 24.",
            "nodes": [{"id": "reserves", "label": "Bank Reserves", "sublabel": "H.4.1 Dec 16"}],
            "edges": [{"id": "e1", "from": "walcl", "to": "reserves", "label": "feeds"}],
            "steps": [{"step_id": "s1", "highlight_nodes": ["reserves"], "highlight_edges": ["e1"], "cue_phrase": "reserves"}],
        },
        "flip_triggers": [{"label": "5d ex-turn SOFR-IORB", "value": "> +5 bp"}],
        "video": {
            "selected_title": "Fed Cash Floor Holds as Repo Tails Hit p73 | Liquidity · W52",
            "beats": beats,
            "disclosure": {
                "educational_only": True,
                "synthetic_media": True,
                "signoff_url": "weekly-market-dashboard.vercel.app",
                "spoken_line": "",
            },
        },
    }


def test_desk_config_defaults_and_legacy_preserved():
    cfg = vconfig.load_video_config()
    assert cfg.voices.strategist == "Charon"
    assert cfg.voices.skeptic == "Kore"
    assert cfg.voices.narrator == "Kore"
    assert cfg.voices.narrator_language_code == ""
    assert vconfig.VoicesConfig().narrator == "Kore"
    assert "wpm" not in cfg.voices.narrator_style.lower()
    assert "newsroom pace" in cfg.voices.narrator_style.lower()
    assert cfg.models.veo == "veo-3.1-fast-generate-001"
    assert cfg.desk_episode.veo_model == "veo-3.1-lite-generate-001"
    assert cfg.desk_episode.min_words == 0
    assert cfg.desk_episode.max_words == 0
    assert cfg.desk_episode.prose_light_min_words == 480
    assert cfg.desk_episode.prose_light_max_words == 560
    assert cfg.desk_episode.quiet_min_words == 0
    assert cfg.desk_episode.quiet_max_words == 0
    assert cfg.desk_episode.turn_max_words == 0
    assert cfg.desk_episode.spoken_turn_warn_words == 140
    assert cfg.desk_episode.max_figures_per_beat_warn == 4
    assert cfg.desk_episode.max_figures_per_beat_error == 7
    assert cfg.desk_episode.max_figures_per_episode_warn == 0
    assert cfg.desk_episode.max_figures_per_episode_error == 0
    assert cfg.desk_episode.max_dates_per_beat_warn == 2
    assert cfg.desk_episode.desk_title_max_chars == 90
    assert cfg.desk_episode.pause_same_speaker_ms == 600
    assert cfg.desk_episode.pause_turn_handoff_ms == 800
    assert cfg.desk_episode.pause_act_break_ms == 1500
    assert cfg.desk_episode.end_slate_hold_ms == 6000
    assert cfg.desk_episode.estimated_wpm == 122.0
    assert cfg.desk_episode.atempo == 1.0
    assert cfg.desk_episode.sfx_style == "paper_tick"
    assert cfg.desk_episode.ambient_bed is True
    assert cfg.desk_episode.embed_unlisted is False
    assert cfg.episode.min_words == 1150
    assert cfg.episode.max_words == 1480
    assert cfg.episode.pause_same_speaker_ms == 180
    assert cfg.episode.pause_turn_handoff_ms == 320
    assert cfg.episode.pause_act_break_ms == 900
    assert cfg.episode.end_slate_hold_ms == 15000


def test_compile_desk_script_and_validate_desk_mode():
    cfg = vconfig.load_video_config()
    snap = _sample_snapshot()
    desk = _sample_desk_json(mode="active", spoken_words=335)
    compiled = script_check.compile_desk_script(desk, snapshot=snap, episode_cfg=cfg.episode, desk_cfg=cfg.desk_episode)
    assert compiled["acts"][0]["beats"][0]["turns"][0]["speaker"] == "narrator"
    assert compiled["acts"][0]["beats"][0]["is_chapter_break"] is True
    assert compiled["acts"][0]["beats"][0]["veo_theme"] == "atrium_dawn"
    assert compiled["acts"][0]["beats"][0]["flags"] == ["P"]
    assert compiled["acts"][1]["beats"][0]["visual_kind"] == "EditorialSchematic"
    assert compiled["acts"][1]["beats"][0]["footnote"] == "WALCL $6.75T − TGA $924B − ON RRP $339B = $5.49T"
    assert compiled["acts"][-1]["act"] == "slate"
    assert compiled["acts"][-1]["chapter_title"] == "Sources"
    assert compiled["acts"][-1]["beats"][0]["turns"] == []
    assert compiled["pronounce_hints"]["IORB"] == "I-O-R-B"

    errors, warnings = script_check.validate_script(
        compiled, snap, cfg.episode, mode="desk", desk_cfg=cfg.desk_episode
    )
    assert errors == []
    assert not any("skeptic" in w.lower() for w in warnings)

    # Non-empty spoken_line still compiles a single slate speech turn.
    desk_voiced = _sample_desk_json(mode="active", spoken_words=335)
    desk_voiced["video"]["disclosure"]["spoken_line"] = "Sources stay frozen at weekly-market-dashboard.vercel.app."
    compiled_voiced = script_check.compile_desk_script(
        desk_voiced, snapshot=snap, episode_cfg=cfg.episode, desk_cfg=cfg.desk_episode
    )
    assert len(compiled_voiced["acts"][-1]["beats"][0]["turns"]) == 1

    # Zero auto-injected disclaimer & silent End Slate when spoken_line / disclosure flags omitted.
    desk_silent = _sample_desk_json(mode="active", spoken_words=335)
    desk_silent["video"].pop("disclosure", None)
    compiled_silent = script_check.compile_desk_script(
        desk_silent, snapshot=snap, episode_cfg=cfg.episode, desk_cfg=cfg.desk_episode
    )
    assert compiled_silent["disclosure"]["spoken_line"] == ""
    assert compiled_silent["acts"][-1]["chapter_title"] == "Sources"
    assert compiled_silent["acts"][-1]["beats"][0]["turns"] == []
    silent_errs, _ = script_check.validate_script(
        compiled_silent, snap, cfg.episode, mode="desk", desk_cfg=cfg.desk_episode
    )
    assert silent_errs == []

    # Weekly mode still requires disclosure booleans.
    weekly_bad = _valid_script()
    weekly_bad["disclosure"] = {"educational_only": False, "synthetic_media": False}
    w_errs, _ = script_check.validate_script(weekly_bad, snap, strict_word_floor=False)
    assert any("educational_only" in e for e in w_errs)
    assert any("synthetic_media" in e for e in w_errs)

    # Catch Veo behind EditorialSchematic, invalid flag, bad schematic_step, and title >90c.
    bad = _sample_desk_json(mode="active", spoken_words=335)
    bad["video"]["selected_title"] = "X" * 95
    bad["video"]["beats"][1]["veo_theme"] = "atrium_dawn"
    bad["video"]["beats"][1]["flags"] = ["chapter"]
    bad["video"]["beats"][1]["schematic_step"] = "missing_step"
    bad_compiled = script_check.compile_desk_script(bad, snapshot=snap, episode_cfg=cfg.episode, desk_cfg=cfg.desk_episode)
    errs, _ = script_check.validate_script(bad_compiled, snap, cfg.episode, mode="desk", desk_cfg=cfg.desk_episode)
    joined = "\n".join(errs)
    assert "90 chars" in joined
    assert "EditorialSchematic" in joined
    assert "invalid flag" in joined
    assert "schematic_step" in joined


def test_desk_v32_spoken_cap_figures_dates_runtime_footnote_and_foreign_event():
    cfg = vconfig.load_video_config()
    snap = _sample_snapshot()

    # Stripped figure counter ignores dates, date ranges, durations, H.4.1, Q3, p99-p1, 2s10s, 5d/13w/26w, 01 ·, and years.
    assert (
        script_check._count_stripped_figures(
            "01 · On Dec 16 and Dec 23–24, H.4.1 Q3 2026 (2026-07-01) p99−p1 2s10s 5d 13w 26w 13 weeks 11 months 1-day held 9.06% and 15.0 bp."
        )
        == 2
    )
    assert (
        script_check._count_spoken_calendar_dates(
            "December sixteenth and December twenty-third versus December twenty-fourth."
        )
        == 3
    )

    desk = _sample_desk_json(mode="active", spoken_words=335)
    # 139w spoken turn fails hard max (95w), even though display_text stays short.
    desk["video"]["beats"][1]["spoken_text"] = " ".join(["liquidity"] * 139)
    # 80w spoken turn warns (> 75w).
    desk["video"]["beats"][2]["spoken_text"] = " ".join(["funding"] * 80)
    # 8 stripped figures on b3 fails hard max (7); 3 spoken dates warn (> 2).
    desk["video"]["beats"][2]["display_text"] = "1% 2% 3% 4% 5% 6% 7% 8% moved."
    desk["video"]["beats"][2]["spoken_text"] += " January first, January second, January third."
    # Footnote >140c + compliance ban fail.
    desk["video"]["beats"][1]["footnote"] = "Your portfolio should buy now " + ("x" * 130)
    # Foreign-owned event mentioned in 2 distinct sentences warns; generic chip/china single sentence does not.
    desk["video"]["beats"][3]["spoken_text"] = (
        "The PCE print surprised higher. Core PCE stayed firm. "
        "China tariffs eased as the US-China truce held across the chip sector. "
        "Ex-turn spread, ex-turn draw, ex-turn SOFR crossed the floor reading above the scarce line."
    )
    from dataclasses import replace

    capped_dcfg = replace(
        cfg.desk_episode,
        min_words=300,
        max_words=375,
        quiet_min_words=115,
        quiet_max_words=145,
        turn_max_words=95,
        spoken_turn_warn_words=75,
        max_figures_per_episode_warn=14,
        max_figures_per_episode_error=20,
    )
    compiled = script_check.compile_desk_script(desk, snapshot=snap, episode_cfg=cfg.episode, desk_cfg=capped_dcfg)
    compiled["pronounce_hints"].pop("SOFR", None)
    errs, warns = script_check.validate_script(
        compiled,
        snap,
        cfg.episode,
        mode="desk",
        desk_cfg=capped_dcfg,
        overview={
            "event_owners": {
                "pce_3_4": "rates",
                "us_china_truce": "equities",
                "s_6088_chip_ban": "global-macro",
                "srf_rolloff_disp_p73": "liquidity",
            }
        },
    )
    err_j = "\n".join(errs)
    warn_j = "\n".join(warns)
    assert "spoken_text has 139 words (hard max 95)" in err_j
    assert "8 stripped figures exceeds hard max 7" in err_j
    assert "b2.footnote: exceeds 140 chars" in err_j
    assert "b2.footnote: compliance ban (personal watchlist/holdings)" in err_j
    assert "spoken_text has 86 words" in warn_j
    assert "3 spoken calendar dates" in warn_j
    assert "Foreign-owned event 'pce_3_4'" in warn_j
    assert "Foreign-owned event 'us_china_truce'" not in warn_j
    assert "Foreign-owned event 's_6088_chip_ban'" not in warn_j
    assert "Phrase 'ex-turn' used 3 times" in warn_j
    assert "slur-watch phrase 'floor reading'" in warn_j
    assert "slur-watch phrase 'scarce line'" in warn_j
    assert "SOFR appears in spoken_text without pronounce_hints" in warn_j

    # Quiet mode runtime warning triggers when too short (strict_word_floor=True).
    short_desk = _sample_desk_json(mode="quiet", spoken_words=80)
    short_compiled = script_check.compile_desk_script(
        short_desk, snapshot=snap, episode_cfg=cfg.episode, desk_cfg=capped_dcfg
    )
    s_errs, s_warns = script_check.validate_script(
        short_compiled, snap, cfg.episode, mode="desk", desk_cfg=capped_dcfg
    )
    assert any("below desk quiet min_words 115" in e for e in s_errs)
    assert any("Estimated desk runtime" in w for w in s_warns)

    # Uncapped defaults allow long stories (e.g., 10 min Equities) without word/runtime errors.
    u_errs, u_warns = script_check.validate_script(
        short_compiled, snap, cfg.episode, mode="desk", desk_cfg=cfg.desk_episode
    )
    assert not any("min_words" in e or "max_words" in e for e in u_errs)
    assert not any("Estimated desk runtime" in w for w in u_warns)

    # Compliance sweep catches desk.video.beats[].footnote too.
    bad_fn = _sample_desk_json(mode="quiet", spoken_words=130)
    bad_fn["video"]["beats"][0]["footnote"] = "Base case odds favor buying."
    assert any("footnote" in h for h in script_check.check_desk_json_compliance(bad_fn))


def test_compliance_bans_extended_and_desk_json_compliance():
    desk = _sample_desk_json(mode="quiet", spoken_words=175)
    desk["essay_paragraphs"][0]["text"] = "Our base case sees 65% odds for easing."
    desk["desk_schematic"]["caption"] = "We expect reserves to rise on implied probability."
    desk["desk_schematic"]["nodes"][0]["mechanism"] = "Your portfolio gains when reserves rise."
    desk["desk_schematic"]["nodes"][0]["status_label"] = "Strong buy signal"
    desk["desk_schematic"]["nodes"][0]["value_display"] = "price target 100"
    desk["video"]["beats"][0]["display_text"] = "Crucially, your portfolio should watch."
    hits = script_check.check_desk_json_compliance(desk)
    joined = "\n".join(hits)
    assert "base case" in joined
    assert "percent odds" in joined
    assert "we expect to" in joined
    assert "implied probability" in joined
    assert "personal watchlist/holdings" in joined
    assert "desk_schematic.nodes[0].mechanism" in joined
    assert "desk_schematic.nodes[0].status_label" in joined
    assert "desk_schematic.nodes[0].value_display" in joined


def test_gcp_reservation_prevents_parallel_overrun_and_releases_on_error(tmp_path: Path):
    profile = vconfig.GcpProfile("acct2_sg", "p2", "p2", "SGD", 12.91, 8.0, "unused", enabled=True, stop_at_limit=True)
    ledger = tmp_path / "usage_ledger.jsonl"

    rid1, spent1 = gcp.reserve_usage(
        ledger, profile=profile, kind="tts", model="m", location="us", est_cost=5.0, month="2026-12"
    )
    assert rid1 is not None and spent1 == 0.0
    # Second concurrent caller sees the reserved 5.0 SGD row immediately and cannot bypass 8.0 breaker.
    rid2, spent2 = gcp.reserve_usage(
        ledger, profile=profile, kind="tts", model="m", location="us", est_cost=4.0, month="2026-12"
    )
    assert rid2 is None and spent2 == 5.0

    # Release restores full headroom and removes the tentative row cleanly.
    gcp.finalize_reservation(ledger, rid1, commit=False)
    assert gcp.monthly_spend(ledger, "acct2_sg", month="2026-12", currency="SGD") == 0.0
    assert ledger.read_text(encoding="utf-8").strip() == ""


def test_cli_desk_isolation_render_assets_and_unified_blocked_commands(tmp_path: Path):
    from market_research import cli, jobs

    assert cli.AGENT_BLOCKED_COMMANDS == frozenset(jobs.BLOCKED_MR_SUBCOMMANDS)
    assert cli.AGENT_BLOCKED_COMMANDS == frozenset(jobs._BLOCKED_MR_SUBCOMMANDS)
    assert "video-flip" in cli.AGENT_BLOCKED_COMMANDS
    assert "desks/*.json" in jobs.STORY_FILES
    assert "overview.json" in jobs.STORY_FILES

    with pytest.raises(SystemExit):
        cli._resolve_desk_slug("../evil", vconfig.DESK_IDS)
    assert cli._resolve_desk_slug("liquidity", vconfig.DESK_IDS) == "liquidity"

    wd = tmp_path / "reports" / "2026-W52"
    vroot = tmp_path / "video"
    w_paths = cli._desk_video_paths(wd, vroot, None)
    d_paths = cli._desk_video_paths(wd, vroot, "liquidity")
    assert w_paths["vdir"] == wd / "video"
    assert d_paths["vdir"] == wd / "video" / "desks" / "liquidity"
    assert d_paths["staged_bundle"] == vroot / "public" / "episode" / "liquidity" / "episode_bundle.json"
    assert d_paths["props_path"] == vroot / "out" / "desks" / "liquidity" / "props.json"

    # _check_render_assets checks ALL veo_theme values (not just opening_horizon).
    script = {
        "acts": [
            {"act": 1, "beats": [{"layout": "D", "veo_theme": "atrium_dawn"}]},
            {"act": 2, "beats": [{"layout": "B", "veo_theme": "gold_vault"}]},
        ]
    }
    missing = cli._check_render_assets(script, vroot, None, is_desk=True)
    assert "video/public/veo/atrium_dawn.mp4" in missing
    assert "video/public/veo/gold_vault.mp4" in missing
    assert "video/public/backdrops/backdrop_rates_macro.jpg" not in missing


def test_video_build_reuse_audio_guard_hit_and_miss(tmp_path, monkeypatch):
    import argparse
    import pandas as pd
    from market_research import cli
    from market_research.video import align as valign, audio_mix, bundle as vbundle, config as vcfg, script_check, storyboard_check

    reports = tmp_path / "reports"
    wd = reports / "2026-W52"
    vdir = wd / "video" / "desks" / "rates"
    (vdir / "lines").mkdir(parents=True)
    (wd / "desks").mkdir(parents=True)
    (wd / "snapshot.json").write_text("{}", encoding="utf-8")
    (wd / "desks" / "rates.json").write_text(json.dumps({"desk_id": "rates"}), encoding="utf-8")
    sb_path = vdir / "storyboard.json"
    sb_path.write_text(json.dumps({"scenes": [{"id": "s1", "headline": "Old"}]}), encoding="utf-8")
    wav = vdir / "lines" / "b1_t0.wav"
    wav.write_bytes(b"RIFFdata1")
    (vdir / "tts_manifest.json").write_text(json.dumps({"turns": [{"wav": "b1_t0.wav"}]}), encoding="utf-8")

    video_root = tmp_path / "video"
    (video_root / "public").mkdir(parents=True)

    monkeypatch.setattr(cli, "ROOT", tmp_path)
    monkeypatch.setattr(cli, "REPORTS", reports)
    monkeypatch.setattr(cli, "week_dir", lambda _a: wd)
    monkeypatch.setattr(script_check, "check_script_file", lambda *_a, **_kw: ([], []))
    monkeypatch.setattr(storyboard_check, "check_storyboard_file", lambda *_a, **_kw: ([], []))
    monkeypatch.setattr(
        script_check,
        "compile_desk_script",
        lambda dj, **_kw: {
            "acts": [{"act": 1, "beats": [{"pause_after_ms": 0, "turns": [{"turn_id": "b1", "speaker": "n", "display_text": dj.get("text", "hi"), "spoken_text": dj.get("text", "hi")}]}]}]
        },
    )
    monkeypatch.setattr(vbundle, "build_desk_bundle", lambda *_a, **_kw: {"ok": True})

    calls = {"align": 0, "mix": 0}

    def fake_align(_manifest, vd, _ep_cfg, **_kw):
        calls["align"] += 1
        tl = {"duration_in_frames": 24, "sample_rate": 48000, "total_samples": 48000}
        (vd / "timeline.json").write_text(json.dumps(tl), encoding="utf-8")
        (vd / "words.json").write_text("[]", encoding="utf-8")
        return tl

    def fake_mix(_tl, vd, **_kw):
        calls["mix"] += 1
        out = vd / "mix.wav"
        out.write_bytes(b"MIX")
        return out

    monkeypatch.setattr(valign, "align_manifest", fake_align)
    monkeypatch.setattr(audio_mix, "build_final_mix", fake_mix)

    ns = argparse.Namespace(desk="rates", skip_tts=True, reuse_audio=True, audio_only=True, skip_render=True, no_whisper=False, act=None)
    asof = pd.Timestamp("2026-12-25")

    # 1. Cold build: runs align + mix and writes audio_stamp.json.
    assert cli.cmd_video("build", asof, args=ns) == 0
    assert calls == {"align": 1, "mix": 1}
    assert (vdir / "audio_stamp.json").is_file()

    # 2. Storyboard-only edit: skips align + mix, still updates props.json with new storyboard.
    sb_path.write_text(json.dumps({"scenes": [{"id": "s1", "headline": "Fixed"}]}), encoding="utf-8")
    assert cli.cmd_video("build", asof, args=ns) == 0
    assert calls == {"align": 1, "mix": 1}
    props = json.loads((video_root / "out" / "desks" / "rates" / "props.json").read_text(encoding="utf-8"))
    assert props["storyboard"]["scenes"][0]["headline"] == "Fixed"

    # 3. Narration edit: invalidates stamp and rebuilds align + mix.
    (wd / "desks" / "rates.json").write_text(json.dumps({"desk_id": "rates", "text": "changed"}), encoding="utf-8")
    assert cli.cmd_video("build", asof, args=ns) == 0
    assert calls == {"align": 2, "mix": 2}

