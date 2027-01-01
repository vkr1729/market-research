"""Regression tests for Phase 1 fixes (H3–H6, M1–M9, M12, L1–L3, L5, L9, L11–L13, L15)."""

from __future__ import annotations

import json
import math
import re
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from market_research import analytics, charts, check, cli, facts, jobs, publish, render, sources, verify
from market_research.video import context_pack

ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = ROOT / "src" / "market_research" / "templates"


def test_cot_flow_uses_long_and_short_deltas():
    assert analytics._cot_flow(-45395, -13724) == "Long liquidation"
    assert analytics._cot_flow(-4355, -12459) == "Short covering"
    assert analytics._cot_flow(5989, 199) == "Fresh longs"
    assert analytics._cot_flow(6285, 8567) == "Fresh shorts"
    assert analytics._cot_flow(-45386, 82437) == "Fresh shorts"
    assert analytics._cot_flow(8470, -4887) == "Fresh longs"
    assert analytics._cot_flow(-1709, 251) == "Long liquidation"
    assert analytics._cot_flow(math.nan, 10) is None


def test_cot_changes_match_by_date_and_hold_oi_constant():
    # Irregular report dates mirroring Dec 2026 (including a sharp expiry OI drop on Dec 21).
    dates = pd.to_datetime([
        "2026-10-06", "2026-10-13", "2026-10-20", "2026-10-27", "2026-11-03",
        "2026-11-10", "2026-11-17", "2026-11-24", "2026-12-01", "2026-12-08",
        "2026-12-14", "2026-12-16", "2026-12-21",
    ])
    oi = np.full(len(dates), 2_000_000.0)
    oi[-1] = 1_200_000.0
    longs = np.full(len(dates), 900_000.0)
    shorts = np.full(len(dates), 200_000.0)
    longs[-1] = 899_810.0  # -190 contracts vs Dec 14 (7 days ago), huge % jump only from OI drop
    net = longs - shorts
    df = pd.DataFrame({"net": net, "oi": oi, "net_pct_oi": net / oi * 100, "long": longs, "short": shorts}, index=dates)
    px = pd.DataFrame({"spx": np.linspace(5800.0, 6000.0, 60)}, index=pd.bdate_range("2026-10-01", periods=60))
    row = analytics.positioning({"es_am": df}, [{"key": "es_am", "label": "S&P 500 AM"}], pd.Timestamp("2026-12-25"), daily=px)[0]
    assert row["chg_1w_pct_oi"] == pytest.approx(-190 / 1_200_000.0 * 100)
    assert row["chg_4w_pct_oi"] == pytest.approx(-190 / 1_200_000.0 * 100)
    assert row["quadrant"] == "Long liquidation"


def test_cot_phase_labels_and_no_corner_annotations():
    pts = [
        {"key": "es_am", "label": "ES AM", "chg_4w_pct_oi": 1.0, "price_chg_4w": 2.0, "price_unit": "price", "quadrant": "Fresh longs"},
        {"key": "es_lev", "label": "ES Lev", "chg_4w_pct_oi": -2.0, "price_chg_4w": -1.0, "price_unit": "price", "quadrant": "Fresh shorts"},
    ]
    fig = charts.cot_phase(pts)
    assert fig is not None
    texts = [t for tr in fig.data for t in (tr.text or ())]
    assert "ES-AM" in texts and "ES-LEV" in texts
    assert not fig.layout.annotations
    assert all("Δ4w net:" in (tr.hovertemplate or "") for tr in fig.data)


def test_facts_handles_missing_and_nan_values():
    snap = {
        "week": "2026-W52", "asof": "2026-12-25", "groups": {"order": [], "labels": {}},
        "instruments": [],
        "macro": [{"label": "Claims", "last": None, "period": "2026-12-19", "prev": float("nan"), "avg_12": 200.0, "digits": 0}],
        "positioning": [{"label": "Gold", "net_pct_oi": float("nan"), "chg_1w_pct_oi": None, "chg_4w_pct_oi": float("nan"),
                         "z_3y": None, "pctile_3y": None, "date": "2026-12-21", "quadrant": "Fresh longs", "price_chg_4w": float("nan")}],
    }
    txt = facts.facts_text(snap)
    assert "Claims: – (2026-12-19), prior –, 12-print avg 200" in txt
    assert "Gold: –% of OI (– pts w/w), 3y pctile –, as of 2026-12-21" in txt


def test_h5_missing_spx_on_open_friday_flags_lagged(tmp_path, monkeypatch):
    uni = tmp_path / "universe.toml"
    uni.write_text(
        '[groups]\norder=["equities_us"]\n[groups.labels]\nequities_us="US"\n'
        '[[instrument]]\nkey="spx"\nlabel="S&P 500"\nsymbol="^GSPC"\nsource="yf"\ngroup="equities_us"\nunit="price"\n'
        '[[instrument]]\nkey="spy"\nlabel="SPY"\nsymbol="SPY"\nsource="yf"\ngroup="equities_us"\nunit="price"\n',
        encoding="utf-8",
    )
    frame = pd.DataFrame(
        {"spx": [5900.0], "spy": [590.0]},
        index=pd.to_datetime(["2026-12-10"]),
    )
    monkeypatch.setattr(publish.sources, "fetch_yahoo", lambda *a: frame)
    assert publish.lagged_us_closes(pd.Timestamp("2026-12-11"), universe=uni) == ["^GSPC", "SPY"]


def test_data_blockers_and_job_aborts_after_fetch(tmp_path, monkeypatch):
    assert check.data_blockers({"instruments": [{"key": k} for k in check.CORE_KEYS], "warnings": []}) == []
    bad = check.data_blockers({"instruments": [{"key": "spx"}], "warnings": [f"No data for x{i}" for i in range(6)]})
    assert "core series missing: ndx" in bad
    assert "6 series have no data (limit 5)" in bad

    reports = tmp_path / "reports"
    monkeypatch.setattr(jobs, "REPORTS", reports)
    monkeypatch.setattr(jobs, "JOBS", reports / ".jobs")
    wdir = reports / "2026-W53"
    wdir.mkdir(parents=True)
    (wdir / "snapshot.json").write_text(json.dumps({"instruments": [], "warnings": []}), encoding="utf-8")
    agent_called = []
    monkeypatch.setattr(jobs, "_mr", lambda *a, **kw: subprocess.CompletedProcess(a, 0, stdout="", stderr=""))
    monkeypatch.setattr(jobs, "run_agent", lambda *a, **kw: agent_called.append(1) or (True, "ok"))
    jid = "test-data-blocker"
    jobs.job_dir(jid).mkdir(parents=True)
    jobs.write_status(jid, id=jid, agent="agy", week="2026-W53", asof="2027-01-01", state="queued")
    jobs.run(jid)
    st = jobs.read_status(jid)
    assert st["state"] == "failed" and "incomplete data after fetch" in st["error"]
    assert not agent_called


def test_fetch_yahoo_retries_missing_and_fetch_fred_tolerates_small_failures(monkeypatch):
    calls = []

    def fake_yf(tickers, **kw):
        calls.append((list(tickers), kw.get("threads")))
        idx = pd.to_datetime(["2026-12-24"])
        if len(tickers) > 1:
            return pd.DataFrame({("Close", "AAA"): [10.0]}, index=idx)
        return pd.DataFrame({"Close": [20.0]}, index=idx)

    monkeypatch.setattr(sources, "_yf_download", fake_yf)
    insts = [
        sources.Instrument("a", "A", "AAA", "yf", "g", "price"),
        sources.Instrument("b", "B", "BBB", "yf", "g", "price"),
    ]
    out = sources.fetch_yahoo(insts, pd.Timestamp("2026-12-20"), pd.Timestamp("2026-12-25"))
    assert calls == [(["AAA", "BBB"], True), (["BBB"], False)]
    assert out["a"].iloc[0] == 10.0 and out["b"].iloc[0] == 20.0

    monkeypatch.setenv("FRED_API_KEY", "dummy-key")
    fred_insts = [sources.Instrument(f"k{i}", f"L{i}", f"S{i}", "fred", "g", "yield") for i in range(5)]

    def fake_fred(sym, *a, **kw):
        if sym == "S0":
            raise RuntimeError("boom")
        return pd.Series([4.0], index=pd.to_datetime(["2026-12-24"]))

    monkeypatch.setattr(sources, "fetch_fred_series", fake_fred)
    df = sources.fetch_fred(fred_insts, pd.Timestamp("2026-12-01"))
    assert "k0" not in df and "k1" in df

    monkeypatch.setattr(sources, "fetch_fred_series", lambda sym, *a, **kw: (_ for _ in ()).throw(RuntimeError("boom")))
    with pytest.raises(RuntimeError, match="FRED S0: RuntimeError"):
        sources.fetch_fred(fred_insts, pd.Timestamp("2026-12-01"))


def test_is_srf_op_warns_on_unexpected_hour(caplog):
    op = {"operationType": "Repo", "term": "Overnight", "operationDate": "2026-12-24", "releaseTime": "16:00:00"}
    assert not sources._is_srf_op(op)
    assert any("unexpected releaseTime" in r.message for r in caplog.records)


def test_context_pack_month_turn_respects_holidays():
    assert context_pack.upcoming_turn_dates("2027-05-20") == [{"date": "2027-05-28", "kind": "month-end turn"}]


def test_auto_weekly_retries_email_and_sso_failure_nonfatal(tmp_path, monkeypatch):
    reports = tmp_path / "reports"
    (reports / "2026-W49").mkdir(parents=True)
    (reports / "2026-W49" / "narrative.md").write_text("# Story\n", encoding="utf-8")
    state = tmp_path / "publish.json"
    state.write_text(json.dumps({"latest_week": "2026-W49", "url": "https://example.vercel.app"}), encoding="utf-8")
    monkeypatch.setattr(jobs, "is_busy", lambda: False)
    monkeypatch.setattr(publish, "send_email", lambda *a, **kw: {"recipients": ["r@example.com"]})
    res = publish.auto_weekly(
        asof=pd.Timestamp("2026-12-04"),
        reports_dir=reports,
        site_dir=tmp_path / "site",
        state_path=state,
    )
    assert res == {"status": "emailed", "week": "2026-W49", "recipients": ["r@example.com"]}
    assert json.loads(state.read_text())["emailed_week"] == "2026-W49"

    class _Resp:
        def __init__(self, ok, data=None):
            self.ok = ok
            self._data = data or {}

        def json(self):
            return self._data

    class _Sess:
        def get(self, *a, **kw):
            return _Resp(True, {"ssoProtection": {"deploymentType": "prod"}})

        def patch(self, *a, **kw):
            return _Resp(False)

    assert publish._clear_sso_protection(_Sess(), "proj", {}) is False


def test_pages_fixes_m1_m2_m7_m9_m12_l1_l9_l15(tmp_path, sample_w48):
    # M7 & L1 helpers
    rows = render._pos_ref_rows({
        "ust10_lev": {"label": "10y", "net_pct_oi": -5.0, "inverse_price": True, "price_unit": "yield", "price_chg_4w": 10.0},
        "jpy_lev": {"label": "JPY", "net_pct_oi": 2.0, "inverse_price": True, "price_unit": "price", "price_chg_4w": 1.0},
    }, ("ust10_lev", "jpy_lev"))
    assert "futures ↑ = lower yield" in rows[0]["note"]
    assert "weaker currency" in rows[1]["note"]
    assert render._fmt_num_val(181.0, 0) == "181" and render._fmt_num_val(-6.0, 0) == "-6"

    # M1, M9, M12, L9, L15 on public site
    reports = tmp_path / "reports"
    w47 = reports / "2026-W47"
    w47.mkdir(parents=True)
    (w47 / "snapshot.json").write_text("{corrupt", encoding="utf-8")
    (w47 / "narrative.md").write_text("# Old broken\n", encoding="utf-8")

    w48 = reports / "2026-W48"
    shutil.copytree(sample_w48, w48)
    nar = (w48 / "narrative.md").read_text(encoding="utf-8")
    nar += "\n{{chart:rebased:spx,ndx:26|Test deep dive chart}}\n"
    (w48 / "narrative.md").write_text(nar, encoding="utf-8")
    (w48 / "video").mkdir()
    (w48 / "video" / "published.json").write_text(json.dumps({
        "video_id": "dQw4w9WgXcQ", "title": "Unlisted", "privacy_actual": "unlisted",
    }), encoding="utf-8")
    (w48 / "video" / "video_thumb.jpg").write_bytes(b"\xff\xd8\xff\xe0" + b"x" * 128)

    out_dir = tmp_path / "site"
    _, latest = render.render_public_site(reports, TEMPLATES, out_dir, ROOT / "content" / "playbook.md")
    assert latest == "2026-W48"
    assert not (out_dir / "2026-W47").exists()
    assert "2026-W47" not in (out_dir / "index.html").read_text(encoding="utf-8")
    assert not (out_dir / "2026-W48" / "video_thumb.jpg").exists()

    reg_html = (out_dir / "2026-W48" / "regime.html").read_text(encoding="utf-8")
    assert 'id="fig-sc_rebased_spx_ndx_26"' in reg_html
    assert 'href="#charts"' not in reg_html and 'href="#chart-pack"' not in reg_html

    assert (out_dir / "robots.txt").read_text(encoding="utf-8") == "User-agent: *\nAllow: /\n"
    vcfg = json.loads((out_dir / "vercel.json").read_text(encoding="utf-8"))
    hdrs = {h["key"]: h["value"] for h in vcfg["headers"][0]["headers"]}
    assert hdrs["X-Robots-Tag"] == "noindex"


def test_l12_rejects_non_friday_and_keeps_same_day_baseline(tmp_path):
    with pytest.raises(SystemExit, match="Wednesday"):
        cli.main(["facts", "--asof", "2026-12-02"])

    (tmp_path / "reports" / "2026-W49").mkdir(parents=True)
    (tmp_path / "reports" / "2026-W49" / "narrative.md").write_text("v1", encoding="utf-8")
    bp = verify.save_baseline("weekly", "2026-W49", tmp_path)
    first = bp.read_text(encoding="utf-8")
    (tmp_path / "reports" / "2026-W49" / "narrative.md").write_text("v2", encoding="utf-8")
    verify.save_baseline("weekly", "2026-W49", tmp_path)
    assert bp.read_text(encoding="utf-8") == first


def test_m6_documented_mr_commands_exist():
    src = (ROOT / "src" / "market_research" / "cli.py").read_text(encoding="utf-8")
    m = re.search(r'parser\.add_argument\("command",\s*choices=\[(.*?)\]\)', src, re.S)
    assert m
    valid = set(re.findall(r'"([^"]+)"', m.group(1)))
    doc_files = [
        *ROOT.glob(".agents/**/*.md"),
        *ROOT.glob("prompts/*.md"),
        ROOT / "README.md",
        ROOT / "CLAUDE.md",
    ]
    missing = []
    for f in doc_files:
        txt = f.read_text(encoding="utf-8")
        for cmd in re.findall(r"uv run mr ([a-z][a-z0-9-]*)", txt):
            if cmd == "subcommands":
                continue
            if cmd not in valid:
                missing.append((f.relative_to(ROOT).as_posix(), cmd))
    assert not missing, f"Unknown mr commands in docs: {missing}"


def test_m5_guard_covers_docs_video_and_state(tmp_path, monkeypatch):
    fake_root = tmp_path / "repo"
    (fake_root / "docs").mkdir(parents=True)
    (fake_root / "docs" / "a.md").write_text("orig", encoding="utf-8")
    (fake_root / "video" / "node_modules").mkdir(parents=True)
    (fake_root / "video" / "node_modules" / "x.js").write_text("pkg", encoding="utf-8")
    (fake_root / "video" / "app.ts").write_text("ts", encoding="utf-8")
    (fake_root / ".cache").mkdir(parents=True)
    (fake_root / ".cache" / "publish.json").write_text("{}", encoding="utf-8")
    monkeypatch.setattr(jobs, "ROOT", fake_root)
    monkeypatch.setattr(jobs, "REPORTS", fake_root / "reports")
    monkeypatch.setattr(jobs, "JOBS", fake_root / "reports" / ".jobs")
    guard = jobs.Guard("j1", set())
    assert (fake_root / "docs" / "a.md") in guard.snap
    assert (fake_root / "video" / "app.ts") in guard.snap
    assert (fake_root / ".cache" / "publish.json") in guard.snap
    assert (fake_root / "video" / "node_modules" / "x.js") not in guard.snap
    (fake_root / "docs" / "a.md").write_text("tampered", encoding="utf-8")
    reverted = guard.enforce()
    assert "docs/a.md" in reverted
    assert (fake_root / "docs" / "a.md").read_text(encoding="utf-8") == "orig"
