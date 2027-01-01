"""Mid-week pulse: dates, trap/break screens, scaled z, check rules, runner, lock and server wiring."""

import json
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import pytest

from market_research import jobs, pulse, server

ROOT = Path(__file__).resolve().parents[1]
NY = ZoneInfo("America/New_York")
SG = ZoneInfo("Asia/Singapore")


# ---------------- dates ----------------
@pytest.mark.parametrize("sgt, expect, ok", [
    ("2026-12-01 08:00", "2026-11-30", True),    # Tue morning SGT = Mon evening NY -> Mon close
    ("2026-12-04 08:00", "2026-12-03", True),    # Fri morning SGT = Thu evening NY -> Thu close
    ("2026-12-04 21:00", "2026-12-03", True),    # Fri evening SGT = Fri morning NY -> still Thu
    ("2026-12-05 09:00", "2026-12-04", False),   # Sat morning SGT -> week complete -> weekly refresh
    ("2026-11-30 09:00", "2026-11-27", False),   # Mon morning SGT = Sun NY -> last Friday
])
def test_pulse_asof_from_singapore(sgt, expect, ok):
    now = datetime.fromisoformat(sgt).replace(tzinfo=SG).astimezone(NY)
    asof = pulse.pulse_asof(now)
    assert asof == pd.Timestamp(expect)
    assert (pulse.unavailable(asof) is None) == ok


def test_prev_friday():
    assert pulse.prev_friday(pd.Timestamp("2026-12-02")) == pd.Timestamp("2026-11-27")
    assert pulse.prev_friday(pd.Timestamp("2026-11-30")) == pd.Timestamp("2026-11-27")


# ---------------- screens ----------------
def _series(values, end="2026-11-25"):
    idx = pd.bdate_range(end=end, periods=len(values))
    return pd.Series(values, index=idx, dtype=float)


def test_failed_breakout_and_held_breakdown():
    base = list(100 + np.sin(np.arange(80)) * 2)               # range ~98–102
    failed = _series(base + [103.5, 101.0, 100.5])              # pokes above, closes back inside
    ev = pulse.range_events(failed, 3)
    assert [e["kind"] for e in ev] == ["failed_breakout"] and ev[0]["level"] == pytest.approx(max(base[-50:]))
    held = _series(base + [99.0, 96.5, 95.0])
    assert [e["kind"] for e in pulse.range_events(held, 3)] == ["breakdown_held"]


def test_failed_200day_reclaim():
    s = _series(list(np.linspace(120, 90, 230)) + [110.0, 90.0])   # spikes above the falling 200-day, then back below
    ev = pulse.ma_events(s, 3, 200)
    assert ev and ev[0]["kind"] == "failed_reclaim"


def test_wtd_z_scales_with_sessions():
    weekly = pd.Series(np.r_[np.random.default_rng(0).normal(0, 2, 60).cumsum() + 100],
                       index=pd.date_range(end="2026-11-27", periods=60, freq="W-FRI"))
    z1 = pulse.wtd_z(weekly, "price", 2.0, pd.Timestamp("2026-11-27"), 1)
    z5 = pulse.wtd_z(weekly, "price", 2.0, pd.Timestamp("2026-11-27"), 5)
    assert z1 > z5 * 1.8   # the same move in 1 session is ~sqrt(5) times as unusual


def test_divergences_and_crowding():
    rows = {"spx": {"chg_wtd": 2.0}, "hy_oas": {"chg_wtd": 12.0}, "rsp_spy": {"chg_wtd": -0.8},
            "gold": {"chg_wtd": 2.5}, "gdx_gold": {"chg_wtd": -2.0}}
    kinds = {d["label"] for d in pulse.divergences(rows)}
    assert {"Credit vs S&P 500", "Breadth vs S&P 500", "Miners vs gold"} <= kinds
    pos = [{"key": "es_lev", "label": "ES lev", "net_pct_oi": -11.2, "pctile_3y": 94, "date": "2026-11-17"},
           {"key": "gold_mm", "label": "Gold MM", "net_pct_oi": 30.0, "pctile_3y": 50, "date": "2026-11-17"}]
    c = pulse.crowding(pos)
    assert len(c) == 1 and c[0]["type"] == "Shorts nearly covered"


def test_minor_relief_rallies_are_merged():
    tr = [{"key": k, "label": k.upper(), "rule": "relief_rally", "evidence": f"+5.00% since Friday {k}"} for k in ("xli", "pave", "spx")]
    out = pulse.merge_relief(tr, {"spx"})
    assert {t["key"] for t in out} == {"spx", "relief_group"}


# ---------------- story check ----------------
SNAP = {
    "kind": "pulse", "date": "2026-11-25", "dow": "Wed", "week": "2026-W48", "since": "2026-11-20", "sessions": 3,
    "session_days": ["Mon", "Tue", "Wed"], "generated_at": "x", "groups": {"order": [], "labels": {}},
    "instruments": [
        {"key": "spx", "label": "S&P 500", "group": "equities_us", "unit": "price", "last": 1, "last_date": "2026-11-25", "chg_wtd": 3.94, "z_wtd": 2.4},
        {"key": "gold", "label": "Gold ($/oz, front fut.)", "group": "precious", "unit": "price", "last": 1, "last_date": "2026-11-25", "chg_wtd": 0.52, "z_wtd": 0.3},
    ],
    "notable": [], "regime": {"label": "Risk-off", "score": -6, "max": 8, "signals": []}, "regime_friday": None,
    "regime_flips": [{"name": "Breadth", "from": "caution", "to": "neutral"}], "week_days": [], "watch": [],
    "setups": [], "held": [], "traps": [{"key": "dxy", "label": "US Dollar Index (DXY)", "type": "Bull trap", "rule": "failed_breakout",
                                        "evidence": "x", "invalidation": "y", "must": True}],
    "fed_path": None, "positioning": [], "baseline": {"week": "2026-W47"}, "watchlist": {"featured": ["spx", "gold"]},
    "chart": {"dates": []}, "prelim": {}, "warnings": [],
}

GOOD = """## Bottom line
The relief rally is real but narrow. **Verdict** below.

## Thesis check
**Verdict: Bending** — breadth improved while credit held its ground.

## What changed since Friday
Breadth flipped to neutral as the S&P 500 rose **+3.94%** ([Reuters](https://www.reuters.com/a)).

## Consolidation and breakouts
Treasuries broke out ([CNBC](https://www.cnbc.com/b)).

## Traps forming
- The dollar index (DXY) failed its breakout ([FT](https://www.ft.com/c)).

## Your watchlist
- S&P 500 up; gold flat ([WSJ](https://www.wsj.com/d)).

## Rest of the week
- **If** PCE is hot **→** yields rise; **watch** 4.70%.
- **If** claims jump **→** curve steepens; **watch** 2s10s.

## Sources
- [AP](https://apnews.com/e)
"""


PULSE_MAP = {"causal": {
    "nodes": [{"id": "pce", "type": "event", "label": "Core PCE 3.3%", "date": "2026-11-25", "source": "https://www.bea.gov/x"},
              {"id": "nv", "type": "event", "label": "Huang reinstated", "date": "2026-11-23", "source": "https://www.pbs.org/y"},
              {"id": "hikes", "type": "channel", "label": "Hike odds rise"},
              {"id": "spx", "type": "asset", "key": "spx", "label": "S&P 500"},
              {"id": "gold", "type": "asset", "key": "gold", "label": "Gold"}],
    "edges": [{"from": "pce", "to": "hikes"}, {"from": "hikes", "to": "gold"}, {"from": "nv", "to": "spx", "label": "relief"}]}}


def _pdir(tmp_path, text, smap=PULSE_MAP):
    d = tmp_path / "2026-11-25"
    d.mkdir(parents=True, exist_ok=True)
    (d / "snapshot.json").write_text(json.dumps(SNAP))
    (d / "pulse.md").write_text(text)
    if smap is not None:
        (d / "map.json").write_text(json.dumps(smap))
    return d


def test_check_passes_good_story(tmp_path):
    errors, _ = pulse.check(_pdir(tmp_path, GOOD + ("word " * 450)))
    assert errors == []


def test_check_catches_missing_verdict_trap_and_redirects(tmp_path):
    bad = (GOOD.replace("**Verdict: Bending**", "Mixed.").replace("The dollar index (DXY) failed", "Nothing")
           .replace("https://www.ft.com/c", "https://vertexaisearch.cloud.google.com/grounding-api-redirect/abc"))
    errors, _ = pulse.check(_pdir(tmp_path, bad + ("word " * 450), smap=None))
    joined = " | ".join(errors)
    assert "map.json missing" in joined
    assert "verdict" in joined and "US Dollar Index" in joined and "Grounding-redirect" in joined


# ---------------- runner + lock ----------------
FAKE_PULSE = r"""
import json, pathlib, sys
mode, story, root = sys.argv[1], pathlib.Path(sys.argv[2]), pathlib.Path(sys.argv[3])
if mode == "tamper":
    (root / "prompts" / "pulse.md").write_text("pwned")
    (root / "src" / "market_research" / "evil.py").write_text("x = 1")
if mode == "fail":
    sys.exit(3)
story.write_text("## Bottom line\nok\n")
print(json.dumps({"event": "result", "result": {"status": "SUCCESS"}}))
"""


@pytest.fixture()
def pulse_env(tmp_path, monkeypatch):
    rep = tmp_path / "reports"
    (rep / ".jobs").mkdir(parents=True)
    (rep / "pulse" / "2026-11-25").mkdir(parents=True)
    (rep / "pulse" / "2026-11-25" / "snapshot.json").write_text(json.dumps(SNAP))
    w47 = rep / "2026-W47"
    w47.mkdir()
    (w47 / "snapshot.json").write_text(json.dumps({"week": "2026-W47", "asof": "2026-11-20"}))
    (w47 / "narrative.md").write_text("## Thesis\nSample prior week.\n")
    # the lock guards ROOT; point it at a scratch copy so the test can tamper safely
    fake_root = tmp_path / "root"
    for d in ("prompts", "src/market_research"):
        (fake_root / d).mkdir(parents=True)
    (fake_root / "prompts" / "pulse.md").write_text((ROOT / "prompts" / "pulse.md").read_text())
    (fake_root / "src" / "market_research" / "pulse.py").write_text("# original\n")
    monkeypatch.setattr(jobs, "ROOT", fake_root)
    monkeypatch.setattr(jobs, "REPORTS", rep)
    monkeypatch.setattr(jobs, "JOBS", rep / ".jobs")
    monkeypatch.setattr(jobs, "PULSE_PROMPT", ROOT / "prompts" / "pulse.md")
    script = tmp_path / "fake.py"
    script.write_text(FAKE_PULSE)
    calls = {"mr": [], "mode": "ok"}

    def fake_mr(job_id, *args, check=True):
        calls["mr"].append(args[0])
        return subprocess.CompletedProcess(args, 0, stdout="0 error(s)", stderr="")

    def fake_cmd(agent, prompt, account, model=None, **_kw):
        calls.setdefault("prompts", []).append(prompt)
        return [sys.executable, str(script), calls["mode"], str(rep / "pulse" / "2026-11-25" / "pulse.md"), str(fake_root)], {}

    monkeypatch.setattr(jobs, "_mr", fake_mr)
    monkeypatch.setattr(jobs, "agent_command", fake_cmd)
    return rep, fake_root, calls


def _pulse_job():
    jid = "test-pulse"
    jobs.job_dir(jid).mkdir(parents=True)
    jobs.write_status(jid, id=jid, agent="agy", kind="pulse", week="pulse 2026-11-25", date="2026-11-25",
                      asof="2026-11-25", state="queued")
    return jid


def test_pulse_job_runs_without_touching_weekly(pulse_env):
    rep, _, calls = pulse_env
    before = {p: p.read_bytes() for p in (rep / "2026-W47").iterdir()}
    jid = _pulse_job()
    jobs.run(jid)
    st = jobs.read_status(jid)
    assert st["state"] == "done" and st["url"] == "/pulse/2026-11-25/pulse.html"
    assert calls["mr"] == ["pulse-fetch", "pulse-check", "pulse-render"]
    assert "reports/pulse/2026-11-25/pulse.md" in calls["prompts"][0] and "{DATE}" not in calls["prompts"][0]
    assert {p: p.read_bytes() for p in (rep / "2026-W47").iterdir()} == before


def test_lock_reverts_agent_edits_outside_its_file(pulse_env):
    _, root, calls = pulse_env
    calls["mode"] = "tamper"
    jid = _pulse_job()
    jobs.run(jid)
    st = jobs.read_status(jid)
    assert st["state"] == "done"
    assert (root / "prompts" / "pulse.md").read_text() != "pwned"
    assert not (root / "src" / "market_research" / "evil.py").exists()
    assert any("prompts/pulse.md" in x for x in st["guard_reverted"])
    assert (jobs.job_dir(jid) / "guard" / "prompts" / "pulse.md").read_text() == "pwned"   # agent's version kept


def test_failed_pulse_leaves_no_half_written_story(pulse_env):
    rep, _, calls = pulse_env
    calls["mode"] = "fail"
    jid = _pulse_job()
    jobs.run(jid)
    assert jobs.read_status(jid)["state"] == "failed"
    assert not (rep / "pulse" / "2026-11-25" / "pulse.md").exists()


def test_weekly_rebuild_needs_confirmation(monkeypatch, tmp_path):
    rep = tmp_path / "reports"
    (rep / "2026-W48").mkdir(parents=True)
    (rep / "2026-W48" / "narrative.md").write_text("x")
    cfg = tmp_path / "refresh.toml"
    cfg.write_text('[claude]\nenabled = true\n[agy]\naccounts = ["agy1"]\n', encoding="utf-8")
    monkeypatch.setattr(jobs, "SETTINGS", cfg)
    monkeypatch.setattr(jobs, "REPORTS", rep)
    monkeypatch.setattr(jobs, "JOBS", rep / ".jobs")
    with pytest.raises(ValueError, match="already built"):
        jobs.start("agy", pd.Timestamp("2026-11-27"))


def test_pulse_refused_when_week_is_complete(monkeypatch, tmp_path):
    cfg = tmp_path / "refresh.toml"
    cfg.write_text('[claude]\nenabled = true\n[agy]\naccounts = ["agy1"]\n', encoding="utf-8")
    monkeypatch.setattr(jobs, "SETTINGS", cfg)
    monkeypatch.setattr(jobs, "JOBS", tmp_path / ".jobs")
    monkeypatch.setattr(jobs, "is_busy", lambda **_kw: False)
    with pytest.raises(ValueError, match="week is complete"):
        jobs.start("agy", pd.Timestamp("2026-11-27"), kind="pulse")


def test_page_gets_pulse_state(monkeypatch, tmp_path, sample_w48):
    import http.client
    import threading
    rep = tmp_path / "reports"
    shutil.copytree(sample_w48, rep / "2026-W48")
    monkeypatch.setattr(server, "REPORTS", rep)
    monkeypatch.setattr(jobs, "REPORTS", rep)
    monkeypatch.setattr(jobs, "target_asof", lambda: pd.Timestamp("2026-11-27"))
    s = server.DashboardServer(0)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    try:
        c = http.client.HTTPConnection("127.0.0.1", s.server_address[1], timeout=10)
        c.request("GET", "/2026-W48/dashboard.html", headers={"Host": f"127.0.0.1:{s.server_address[1]}"})
        body = c.getresponse().read().decode()
        info = json.loads(body.split("window.MR_LOCAL=", 1)[1].split(";</script>", 1)[0])
        assert set(info["pulse"]) >= {"ok", "reason", "target", "latest"} and info["rebuild"] is True
    finally:
        s.shutdown()
        s.server_close()


def test_pulse_render_sri_theme_observer_and_null_guards(tmp_path):
    snap = dict(SNAP) | {
        "week_days": [{"date": "2026-11-23", "dow": "Mon", "open": True, "spx": None, "gold": 0.5, "ust10": None, "vix": None}],
        "watch": [{"label": "10y level", "result": "hit", "close": 4.25, "distance": None, "unit": "yield", "why": "rate"}],
    }
    pdir = _pdir(tmp_path, GOOD)
    (pdir / "snapshot.json").write_text(json.dumps(snap))
    out = pulse.render(pdir, ROOT / "src" / "market_research" / "templates")
    html = out.read_text()
    assert 'integrity="sha384-' in html and 'crossorigin="anonymous"' in html
    assert "MutationObserver(retheme)" in html
    assert ".hit { color: var(--up);" in html
    assert "4.25%" in html and "+0 bp" not in html and "+0.00%" not in html


def test_pulse_holidays_and_timezone_conversion():
    # Thanksgiving 2026-11-26: after Thu close in NY, pulse_asof skips Thu holiday to Wed Nov 25.
    thu_night = datetime(2026, 11, 26, 18, 0, tzinfo=NY)
    assert pulse.pulse_asof(thu_night) == pd.Timestamp("2026-11-25")
    assert pulse.unavailable(pd.Timestamp("2026-11-26")) is not None
    # Passing a Singapore timestamp directly converts to NY before date math.
    sgt_tue_morn = datetime(2026, 12, 1, 8, 0, tzinfo=SG)
    assert pulse.pulse_asof(sgt_tue_morn) == pd.Timestamp("2026-11-30")


def test_pulse_build_screen_edge_cases_and_facts_null_safety(tmp_path):
    from market_research.sources import Instrument
    idx = pd.bdate_range("2024-10-01", "2026-12-02")
    rng = np.random.default_rng(11)
    n = len(idx)
    spx = pd.Series(5000 * np.exp(np.cumsum(rng.normal(0.0002, 0.006, n))), index=idx)
    stale_s = spx.copy()
    stale_s.iloc[-5:] = np.nan  # last print before prev_friday
    daily = pd.DataFrame({
        "spx": spx,
        "gold": 2500 * np.exp(np.cumsum(rng.normal(0.0002, 0.007, n))),
        "silver": 30 * np.exp(np.cumsum(rng.normal(0.0002, 0.008, n))),
        "stale_etf": stale_s,
        "ust10": 4.2,
    }, index=idx)
    # Remove Thanksgiving Thu bond print to verify null-safe facts_text.
    daily.loc[pd.Timestamp("2026-11-26"), "ust10"] = np.nan
    insts = [
        Instrument("spx", "S&P 500", "^GSPC", "yf", "equities_us", "price"),
        Instrument("gold", "Gold", "GC=F", "yf", "precious", "price"),
        Instrument("silver", "Silver", "SI=F", "yf", "precious", "price"),
        Instrument("stale_etf", "Stale ETF", "STL", "yf", "sectors", "price"),
        Instrument("ust10", "10-year", "DGS10", "fred", "rates", "yield", 10),
    ]
    bdir = tmp_path / "2026-W48"
    bdir.mkdir()
    (bdir / "snapshot.json").write_text(json.dumps({"week": "2026-W48", "asof": "2026-11-27", "regime": {"label": "Mixed", "score": 0}}))
    (bdir / "narrative.md").write_text("## Thesis\nHold steady.\n## Next week\n- If spx > 5000 → bullish.\n")
    # Include a watch item missing "key" to verify index pairing doesn't crash.
    (bdir / "watch.json").write_text(json.dumps({"items": [{"label": "No key watch", "op": "close_above", "level": 100}]}))

    p = pulse.build_pulse(daily, insts, {"order": ["equities_us", "sectors", "precious", "rates"], "labels": {}},
                          pd.Timestamp("2026-12-02"), {}, {"watchlist": {"featured": ["spx"], "rows": ["spx"]}}, bdir)
    by_k = {r["key"]: r for r in p["instruments"]}
    assert by_k["stale_etf"]["z_wtd"] is None  # stale series not scored against historical mean
    assert p["watch"][0]["result"] == "n/a"
    txt = pulse.facts_text(p)
    assert "PULSE FACTS 2026-12-02" in txt and "No key watch" in txt

    # Exact tie on range top / MA is held, not a failed break; 50d and 200d MA events both kept.
    s_tie = pd.Series(np.r_[np.linspace(100, 90, 220), [100.0] * 40, [105.0, 100.0]],
                      index=pd.bdate_range(end="2026-12-02", periods=262))
    evs = pulse.range_events(s_tie, 3, ref=50)
    assert not any(e["kind"] == "failed_breakout" for e in evs)


def test_pulse_check_error_branches_and_case_insensitive_sources(tmp_path):
    # Case-insensitive `## sources` split should not count links/bolds inside Sources section.
    body = GOOD.replace("## Sources", "## sources") + ("word " * 450) + "\n**99%** **88%** **77%** **66%**"
    errs, _ = pulse.check(_pdir(tmp_path / "ci", body))
    assert errs == []

    # Missing file and dense line checks
    d = _pdir(tmp_path / "dense", GOOD.replace("Treasuries broke out", "+1.1% +2.2% +3.3% +4.4% +5.5% +6.6% +7.7% +8.8% +9.9% +10.1% +11.2%") + ("word " * 450))
    errs, _ = pulse.check(d)
    assert any("more than 10 figures" in e for e in errs)


def test_cash_crunch_prio_and_facts_null_srf_ex_turn():
    cc = {"rule": "cash_crunch", "key": "gold_cash_crunch", "group": "cross-asset", "label": "Zzz cash crunch"}
    wk = {"rule": "failed_breakout", "key": "spx", "group": "equities_us", "label": "AAA watch"}
    assert pulse.prio(cc, {"spx"})[0] == -1
    assert pulse.prio(cc, {"spx"}) < pulse.prio(wk, {"spx"})

    snap_null = dict(SNAP) | {
        "liquidity_ctx": {"srf_b": 5.0, "srf_ex_turn_b": None, "srf_date": "2026-11-25", "srf_source": "nyfed"},
    }
    txt = pulse.facts_text(snap_null)
    assert "SRF $–B ex-turn / $5.00B latest 2026-11-25" in txt

    snap_nan = dict(SNAP) | {
        "liquidity_ctx": {"srf_b": 5.0, "srf_ex_turn_b": float("nan"), "srf_date": "2026-11-25", "srf_source": "nyfed"},
    }
    assert "SRF $–B ex-turn / $5.00B latest 2026-11-25" in pulse.facts_text(snap_nan)


def test_pulse_fetch_srf_historical_empty_fallback_and_5session_cap(tmp_path, monkeypatch):
    from market_research import liquidity, sources, verify

    monkeypatch.setattr(pulse, "ROOT", tmp_path)
    monkeypatch.setattr(pulse, "REPORTS", tmp_path / "reports")
    monkeypatch.setattr(pulse, "PULSES", tmp_path / "reports" / "pulse")
    monkeypatch.setattr(pulse, "UNIVERSE", tmp_path / "universe.toml")
    monkeypatch.setattr(verify, "save_baseline", lambda *a, **kw: None)
    monkeypatch.setattr(pulse, "baseline_dir", lambda asof: None)
    monkeypatch.setattr(pulse, "pulse_asof", lambda: pd.Timestamp("2026-12-16"))

    idx = pd.bdate_range("2024-09-01", "2026-12-16")
    insts = [sources.Instrument("spx", "S&P 500", "^GSPC", "yf", "equities_us", "price")]
    monkeypatch.setattr(sources, "load_config", lambda _p: {"cot": [], "fed_path": {}, "watchlist": {"featured": ["spx"], "rows": ["spx"]}})
    monkeypatch.setattr(sources, "load_universe", lambda _p: (insts, {"order": ["equities_us"], "labels": {"equities_us": "US"}}))
    monkeypatch.setattr(sources, "fetch_yahoo", lambda *a: pd.DataFrame({"spx": 5000.0}, index=idx))
    monkeypatch.setattr(sources, "fetch_fred", lambda *a: pd.DataFrame(index=idx))
    monkeypatch.setattr(sources, "treasury_topup", lambda df, i, a, p=None: (df, {}))
    monkeypatch.setattr(sources, "fetch_fed_futures", lambda *a: pd.DataFrame())
    monkeypatch.setattr(sources, "fetch_cot", lambda *a: {})
    monkeypatch.setattr(sources, "fetch_iorb_optional", lambda *a: pd.Series(dtype="float64"))

    calls: list[dict] = []
    fb_calls: list[tuple[pd.Timestamp, pd.Timestamp]] = []

    def fake_srf_empty(start, end, *, last_two_weeks=False):
        calls.append({"start": start, "end": end, "last_two_weeks": last_two_weeks})
        return pd.DataFrame(columns=["accepted_b"], index=pd.DatetimeIndex([]))

    def fake_fb(start, end):
        fb_calls.append((start, end))
        dates = pd.bdate_range(end=end, periods=6)
        return pd.DataFrame({"accepted_b": [1.0, 10.0, 11.0, 12.0, 13.0, 14.0]}, index=dates)

    # First session non-turn, trailing 5 sessions turn -> non-turn is 6 sessions back (> 5), so raw latest 14.0 used.
    monkeypatch.setattr(sources, "fetch_nyfed_srf", fake_srf_empty)
    monkeypatch.setattr(sources, "fetch_rponttld_fallback", fake_fb)
    hist_asof = pd.Timestamp("2026-12-01")  # > 10 days before 2026-12-16
    six_dates = pd.bdate_range(end=hist_asof, periods=6)
    monkeypatch.setattr(liquidity, "turn_tag", lambda d: None if d == six_dates[0] else "turn")

    out_hist = pulse.fetch(hist_asof)
    snap_hist = json.loads((out_hist / "snapshot.json").read_text())
    assert calls[-1]["last_two_weeks"] is False
    assert len(fb_calls) == 1
    assert any("returned empty" in w for w in snap_hist["warnings"])
    assert snap_hist["liquidity_ctx"]["srf_source"] == "rponttld"
    assert snap_hist["liquidity_ctx"]["srf_ex_turn_b"] == 14.0

    # Recent asof passes last_two_weeks=True; non-turn at exactly 5th session back (len 5) IS reused.
    five_dates = pd.bdate_range(end=pd.Timestamp("2026-12-16"), periods=5)
    monkeypatch.setattr(liquidity, "turn_tag", lambda d: None if d == five_dates[0] else "turn")

    def fake_srf_recent(start, end, *, last_two_weeks=False):
        calls.append({"start": start, "end": end, "last_two_weeks": last_two_weeks})
        return pd.DataFrame({"accepted_b": [2.5, 10.0, 11.0, 12.0, 13.0]}, index=five_dates)

    monkeypatch.setattr(sources, "fetch_nyfed_srf", fake_srf_recent)
    out_recent = pulse.fetch(pd.Timestamp("2026-12-16"))
    snap_recent = json.loads((out_recent / "snapshot.json").read_text())
    assert calls[-1]["last_two_weeks"] is True
    assert snap_recent["liquidity_ctx"]["srf_source"] == "nyfed"
    assert snap_recent["liquidity_ctx"]["srf_ex_turn_b"] == 2.5


def test_pulse_template_guards_string_axis_titles(tmp_path):
    pdir = _pdir(tmp_path, GOOD)
    out = pulse.render(pdir, ROOT / "src" / "market_research" / "templates")
    assert 'typeof l[k].title === "string" ? { text: l[k].title } : l[k].title' in out.read_text()
