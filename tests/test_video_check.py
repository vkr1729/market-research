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
    assert cfg.models.script_agy_model == "gemini-helium-xhigh"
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
            vconfig.GcpProfile("acct2", "proj2", "proj2", "SGD", 12.91, 8.0, "unused", enabled=True),
            vconfig.GcpProfile("acct1", "proj1", "proj1", "INR", 925.0, 800.0, "unused", enabled=True),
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
            vconfig.GcpProfile("acct2_sg", "proj2", "proj2", "SGD", 12.91, 8.0, "unused", enabled=True),
            vconfig.GcpProfile("acct1_in", "proj1", "proj1", "INR", 925.0, 800.0, "unused", enabled=True),
        ),
    )
    ledger = tmp_path / "usage_ledger.jsonl"

    def fail_sg(client, _profile):
        if client == "acct2_sg":
            raise RuntimeError("429 RESOURCE_EXHAUSTED: please try again later")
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
    assert any("corr_breaks.breaks.0.corr_13w" in e and "tol ±0.02" in e for e in errors)
    assert any("Estimated Veo runtime" in e for e in errors)

    t0["cited_values"] = [{"ref": "corr_breaks.breaks.0.corr_13w", "display": "0.73", "value": 0.73, "unit": "ratio"}]
    t0["spoken_text"] = "Short spoken line."
    errors2, _ = script_check.validate_script(s, snap, cfg=ep, strict_word_floor=False)
    assert not any("corr_breaks.breaks.0.corr_13w" in e for e in errors2)
    assert not any("Estimated Veo runtime" in e for e in errors2)
