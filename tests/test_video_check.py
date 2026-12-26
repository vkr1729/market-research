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
