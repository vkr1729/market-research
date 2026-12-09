"""Experimental forecasts: baselines without look-ahead, validation, freezing, scoring, page and job stage."""

import json
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from market_research import forecast, jobs, render

ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = ROOT / "src" / "market_research" / "templates"
KEYS = ["spx", "ust10"]


def trending(n=3000, drift=0.0006, ac=0.0, seed=1, start="2014-01-01"):
    rng = np.random.default_rng(seed)
    r = np.zeros(n)
    for i in range(1, n):
        r[i] = drift + ac * r[i - 1] + rng.normal(0, 0.01)
    return pd.Series(100 * np.exp(np.cumsum(r)), index=pd.bdate_range(start, periods=n))


def test_sigma_and_buckets():
    s = trending()
    sig = forecast.sigma(s, 21, "price")
    assert 3 < sig < 6  # ~1% daily -> ~4.6% over 21 days
    assert forecast.bucket(0.2 * sig, sig) == "small" and forecast.bucket(-sig, sig) == "medium"
    assert forecast.bucket(2 * sig, sig) == "large"
    assert forecast.bucket_ranges(10.0, "yield")["medium"] == "5–15 bp"


def test_baselines_use_only_resolved_history():
    s = trending()
    asof = s.index[2000]
    b = forecast.baselines(s, 21, 63, "price", asof)
    w = forecast._windows(s[s.index <= asof], 21, 63, "price")
    assert b["n"] == int((w["resolved"] <= asof).sum())  # windows ending after as-of are never counted
    assert 0.5 < b["base_up"] < 0.8  # positive drift
    later = forecast.baselines(s, 21, 63, "price", s.index[-1])
    assert later["n"] > b["n"]


def test_momentum_rule_finds_persistent_trends():
    rng = np.random.default_rng(3)
    n = 4000
    drift = np.repeat(rng.choice([-1.0, 1.0], n // 120 + 1), 120)[:n] * 0.002   # trends that persist for ~6 months
    s = pd.Series(100 * np.exp(np.cumsum(drift + rng.normal(0, 0.01, n))), index=pd.bdate_range("2010-01-01", periods=n))
    asof = s.index[-1]
    up = forecast._windows(s, 5, 21, "price")
    p_up_after_up = up[up["past_up"]]["fut_up"].mean()
    p_up_after_dn = up[~up["past_up"]]["fut_up"].mean()
    assert p_up_after_up > p_up_after_dn + 0.05
    bt = forecast.backtest(s, 5, 21, "price", asof)
    assert bt["n"] > 100 and bt["skill_mom"] > 0


def _inputs(asof="2026-11-27"):
    def hz(sig):
        return {name: {"days": d, "sigma": sig * (d ** 0.5), "ranges": forecast.bucket_ranges(sig, "price"),
                       "base_up": 0.6, "mom_signal": "up", "mom_up": 0.62, "past": 1.0, "n": 900}
                for name, d in forecast.HORIZONS.items()}
    return {"asof": asof, "week": "2026-W48", "assets": [
        {"key": "spx", "label": "S&P 500", "unit": "price", "last": 7000.0, "last_date": asof, "tech": {}, "horizons": hz(1.0)},
        {"key": "ust10", "label": "10-year", "unit": "yield", "last": 4.0, "last_date": asof, "tech": {}, "horizons": hz(6.0)}],
        "backtest": {}}


def _draft():
    return {"week": "2026-W48", "calls": [
        {"key": k, "horizon": h, "direction": "up" if k == "spx" else "down", "p": 0.6, "magnitude": "medium",
         "driver": "macro", "why": "Base rate plus a calm credit tape.", "invalidation": "Close below the 200-day"}
        for k in KEYS for h in forecast.HORIZONS]}


@pytest.fixture()
def wk(tmp_path):
    d = tmp_path / "2026-W48"
    d.mkdir()
    (d / "forecast_inputs.json").write_text(json.dumps(_inputs()))
    (d / "forecast.json").write_text(json.dumps(_draft()))
    return d


def test_check_accepts_complete_draft_and_rejects_mistakes(wk):
    assert forecast.check(wk)[0] == []
    d = _draft()
    d["calls"][0]["p"] = 0.99
    d["calls"][1]["driver"] = "vibes"
    d["calls"].pop()
    (wk / "forecast.json").write_text(json.dumps(d))
    joined = " | ".join(forecast.check(wk)[0])
    assert "p must be" in joined and "driver must be" in joined and "missing calls" in joined


def test_issue_freezes_and_refuses_late(wk, tmp_path):
    ledger = tmp_path / "forecasts"
    on_time = datetime(2026, 11, 28, 9, 0)
    out = forecast.issue(wk, now=on_time, forecasts=ledger)
    f = json.loads(out.read_text())
    assert len(f["calls"]) == 8 and f["calls"][0]["base_level"] == 7000.0 and f["calls"][0]["base_up"] == 0.6
    # a later rebuild keeps the frozen file
    (wk / "forecast.json").write_text(json.dumps(_draft() | {"calls": [c | {"p": 0.9} for c in _draft()["calls"]]}))
    forecast.issue(wk, now=datetime(2026, 12, 10), forecasts=ledger)
    assert json.loads(out.read_text())["calls"][0]["p"] == 0.6
    out.unlink()
    with pytest.raises(SystemExit, match="Too late"):
        forecast.issue(wk, now=datetime(2026, 12, 10), forecasts=ledger)


def test_scoring_math(wk, tmp_path):
    ledger = tmp_path / "forecasts"
    forecast.issue(wk, now=datetime(2026, 11, 28), forecasts=ledger)
    idx = pd.bdate_range("2026-11-20", periods=40)
    daily = pd.DataFrame({"spx": np.linspace(6900, 7400, 40), "ust10": np.linspace(4.0, 3.8, 40)}, index=idx)
    sc = forecast.score(pd.Timestamp("2026-12-31"), forecasts=ledger, daily=daily)
    one_w = [r for r in sc["resolved"] if r["horizon"] == "1W"]
    assert len(one_w) == 2 and all(r["hit"] for r in one_w)          # spx up (called up), yield down (called down)
    spx = next(r for r in one_w if r["key"] == "spx")
    assert spx["target_date"] == "2026-12-04" and spx["brier"] == pytest.approx((0.6 - 1) ** 2)
    assert spx["brier_base"] == pytest.approx((0.6 - 1) ** 2)
    assert sc["summary"]["n"] == 4 and sc["pending"] == 4           # 1W and 1M resolved; 3M and 1Y pending
    assert sc["calibration"][1]["n"] == 4 and sc["calibration"][1]["hit"] == 1.0


def test_weekly_page_shows_issued_forecasts(tmp_path, monkeypatch, wk, sample_w48, sample_bench):
    import shutil  # local test-only helper
    ledger = tmp_path / "forecasts"
    forecast.issue(wk, now=datetime(2026, 11, 28), forecasts=ledger)
    monkeypatch.setattr(forecast, "FORECASTS", ledger)
    week = tmp_path / "reports" / "2026-W48"
    shutil.copytree(sample_w48, week, ignore=shutil.ignore_patterns("*.html", "forecast*"))
    for f in ("narrative.md", "watch.json", "threads.json", "map.json"):
        shutil.copyfile(sample_bench / f, week / f)
    render.render_week(week, TEMPLATES)
    dash = (week / "dashboard.html").read_text()
    assert 'id="forecasts"' in dash and "Forecasts (experimental)" in dash and "▲ 60%" in dash
    sc = forecast.render_scorecard({"summary": {"n": 0}, "pending": 8}, _inputs(), TEMPLATES, tmp_path / "f.html")
    assert "Forecast scorecard" in sc.read_text()


FAKE = r"""
import json, pathlib, sys
draft, mode = pathlib.Path(sys.argv[1]), sys.argv[2]
if mode == "ok":
    draft.write_text(sys.argv[3])
print(json.dumps({"type": "result", "is_error": False}))
"""


@pytest.mark.parametrize("mode", ["ok", "silent"])
def test_forecast_stage_never_fails_the_week(tmp_path, monkeypatch, mode):
    rep = tmp_path / "reports"
    (rep / ".jobs").mkdir(parents=True)
    (rep / "2026-W48").mkdir()
    monkeypatch.setattr(jobs, "REPORTS", rep)
    monkeypatch.setattr(jobs, "JOBS", rep / ".jobs")
    monkeypatch.setattr(jobs, "ROOT", tmp_path)          # the lock guards a scratch tree, not the repo
    script = tmp_path / "fake.py"
    script.write_text(FAKE)
    calls = []

    def fake_mr(job_id, *args, check=True):
        calls.append(args[0])
        return subprocess.CompletedProcess(args, 0, stdout="0 error(s)", stderr="")

    monkeypatch.setattr(jobs, "_mr", fake_mr)
    monkeypatch.setattr(jobs, "agent_command", lambda a, p, acct, model=None: (
        [sys.executable, str(script), str(rep / "2026-W48" / "forecast.json"), mode, json.dumps(_draft())], {}))
    jid = "t-fc"
    jobs.job_dir(jid).mkdir(parents=True)
    jobs.write_status(jid, id=jid)
    jobs.run_forecast_stage(jid, "agy", "agy1", "2026-W48", "2026-11-27")
    st = jobs.read_status(jid)
    if mode == "ok":
        assert calls == ["forecast-fetch", "forecast-check", "forecast-issue", "forecast-score", "render"]
        assert st["forecast"] == "issued"
    else:
        assert st["forecast"].startswith("skipped") and calls[-2:] == ["forecast-score", "render"]


def test_forecast_null_baselines_bucket_and_freeze_protection(tmp_path, monkeypatch):
    import math
    from zoneinfo import ZoneInfo
    from market_research import sources

    # H-14: NaN/None sigma returns "n/a" instead of "large"
    assert forecast.bucket(1.0, math.nan) == "n/a"
    assert forecast.bucket(1.0, None) == "n/a"

    # H-14: Short series (350 rows) yields null 1Y baseline; check() and resolve() handle it cleanly.
    idx = pd.bdate_range(end="2026-11-27", periods=350)
    daily = pd.DataFrame({"spx": np.linspace(5000, 5600, 350)}, index=idx)
    inst = {"spx": sources.Instrument("spx", "S&P 500", "^GSPC", "yf", "equities_us", "price")}
    inputs = forecast.build_inputs(daily, inst, ["spx"], pd.Timestamp("2026-11-27"), None)
    assert inputs["assets"][0]["horizons"]["1Y"]["base_up"] is None
    wd = tmp_path / "2026-W48"
    wd.mkdir()
    (wd / "forecast_inputs.json").write_text(json.dumps(inputs))
    short_calls = [
        {"key": "spx", "horizon": h, "direction": "up", "p": 0.6, "magnitude": "medium",
         "driver": "macro", "why": "Base rate supports move.", "invalidation": "Break below 200d"}
        for h in ("1W", "1M", "3M")
    ]
    (wd / "forecast.json").write_text(json.dumps({"week": "2026-W48", "calls": short_calls}))
    assert forecast.check(wd)[0] == []
    # 1Y call with null baseline is rejected
    (wd / "forecast.json").write_text(json.dumps({"week": "2026-W48", "calls": short_calls + [short_calls[0] | {"horizon": "1Y"}]}))
    assert any("null baseline" in e for e in forecast.check(wd)[0])

    # M-20: issue() within 3-day window must NOT overwrite an existing frozen file; TZ conversion works.
    (wd / "forecast.json").write_text(json.dumps({"week": "2026-W48", "calls": short_calls}))
    ledger = tmp_path / "forecasts"
    sg_sat = datetime(2026, 11, 28, 12, 0, tzinfo=ZoneInfo("Asia/Singapore"))
    out = forecast.issue(wd, now=sg_sat, forecasts=ledger)
    (wd / "forecast.json").write_text(json.dumps({"week": "2026-W48", "calls": [c | {"p": 0.9} for c in short_calls]}))
    forecast.issue(wd, now=datetime(2026, 11, 29, 12, 0), forecasts=ledger)
    assert json.loads(out.read_text())["calls"][0]["p"] == 0.6

    # H-10 & M-22: fetch_history runs treasury_topup and enforces FRED_API_KEY, and facts_text formats output.
    monkeypatch.setattr(sources, "load_universe", lambda _p: ([
        sources.Instrument("spx", "S&P 500", "^GSPC", "yf", "equities_us", "price"),
        sources.Instrument("ust10", "10-year", "DGS10", "fred", "rates", "yield", 10),
    ], {}))
    monkeypatch.setattr(sources, "load_config", lambda _p: {"forecast": {"keys": ["spx", "ust10"]}})
    monkeypatch.setattr(sources, "fetch_yahoo", lambda *a: pd.DataFrame({"spx": [5000.0]}, index=[pd.Timestamp("2026-11-27")]))
    monkeypatch.setattr(sources, "fetch_fred", lambda *a: pd.DataFrame({"ust10": [4.1]}, index=[pd.Timestamp("2026-11-26")]))
    topup_called = []
    monkeypatch.setattr(sources, "treasury_topup", lambda df, insts, end: topup_called.append(end) or (
        pd.concat([df, pd.DataFrame({"ust10": [4.2]}, index=[pd.Timestamp("2026-11-27")])]), {"ust10": ["2026-11-27"]}))
    hist, _ = forecast.fetch_history(["spx", "ust10"], pd.Timestamp("2020-01-01"), pd.Timestamp("2026-11-27"))
    assert topup_called == [pd.Timestamp("2026-11-27")] and hist["ust10"].iloc[-1] == 4.2
    ftxt = forecast.facts_text(inputs, {"summary": {"n": 1, "hit": 1.0, "brier": 0.16, "brier_base": 0.25, "brier_mom": 0.25}})
    assert "FORECAST FACTS" in ftxt and "track record" in ftxt
