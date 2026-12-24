"""Offline tests for `cli.py`: subcommands, error handling, and mode separation."""

from __future__ import annotations

import json
import shutil

import pandas as pd
import pytest

from market_research import cli, forecast, pulse, sources, verify


def test_parse_asof_normalizes_weekends():
    assert cli.parse_asof("2026-12-06") == pd.Timestamp("2026-12-04")
    assert cli.parse_asof("2026-12-04") == pd.Timestamp("2026-12-04")


def test_cli_facts_check_prompt_and_pulse_error_guards(tmp_path, monkeypatch, capsys, sample_w48, sample_bench):
    reports = tmp_path / "reports"
    w48 = reports / "2026-W48"
    shutil.copytree(sample_w48, w48)
    for f in ("narrative.md", "watch.json", "threads.json", "map.json"):
        shutil.copyfile(sample_bench / f, w48 / f)
    pulses = reports / "pulse"
    pdir = pulses / "2026-12-02"
    pdir.mkdir(parents=True)
    (pdir / "snapshot.json").write_text("{bad json")

    monkeypatch.setattr(cli, "REPORTS", reports)
    monkeypatch.setattr(pulse, "REPORTS", reports)
    monkeypatch.setattr(pulse, "PULSES", pulses)

    # Pulse facts rejects bad JSON cleanly with SystemExit instead of TypeError
    with pytest.raises(SystemExit, match="Invalid pulse snapshot"):
        cli.cmd_pulse("facts", "2026-12-02")

    # Facts & check & prompt
    cli.main(["facts", "--asof", "2026-11-27"])
    assert "FACTS 2026-W48" in capsys.readouterr().out
    with pytest.raises(SystemExit) as exc:
        cli.main(["check", "--asof", "2026-11-27"])
    assert exc.value.code == 0
    with pytest.raises(SystemExit) as exc:
        cli.main(["prompt", "weekly", "--asof", "2026-11-27"])
    assert exc.value.code == 0
    assert "2026-W48" in capsys.readouterr().out


def test_cli_verify_dispatches_explicit_mode(monkeypatch):
    calls = []
    monkeypatch.setattr(verify, "report", lambda w, p=None, root=None, mode=None: calls.append((w, p, mode)) or 0)
    cli.cmd_verify("2026-12-02")
    cli.cmd_verify("2026-12-04")
    cli.cmd_verify("2026-12-02", mode="weekly")
    assert calls == [
        (None, "2026-12-02", "pulse"),
        ("2026-W49", None, "weekly"),
        ("2026-W49", None, "weekly"),
    ]


def test_cli_fetch_and_forecast_commands(tmp_path, monkeypatch, capsys):
    reports = tmp_path / "reports"
    forecasts = tmp_path / "forecasts"
    monkeypatch.setattr(cli, "ROOT", tmp_path)
    monkeypatch.setattr(cli, "REPORTS", reports)
    monkeypatch.setattr(cli, "UNIVERSE", tmp_path / "universe.toml")
    monkeypatch.setattr(forecast, "REPORTS", reports)
    monkeypatch.setattr(forecast, "FORECASTS", forecasts)
    monkeypatch.setattr(verify, "ROOT", tmp_path)

    idx = pd.bdate_range("2024-10-01", "2026-11-27")
    insts = [sources.Instrument("spx", "S&P 500", "^GSPC", "yf", "equities_us", "price")]
    monkeypatch.setattr(sources, "load_config", lambda _p: {"macro": [], "cot": [], "fed_path": {}})
    monkeypatch.setattr(sources, "load_universe", lambda _p: (insts, {"order": ["equities_us"], "labels": {"equities_us": "US"}}))
    monkeypatch.setattr(sources, "fetch_yahoo", lambda *a: pd.DataFrame({"spx": 5000.0}, index=idx))
    monkeypatch.setattr(sources, "fetch_fred", lambda *a: pd.DataFrame(index=idx))
    monkeypatch.setattr(sources, "treasury_topup", lambda df, i, a, p=None: (df, {}))
    monkeypatch.setattr(sources, "fetch_fred_macro", lambda *a: (_ for _ in ()).throw(RuntimeError("macro down")))
    monkeypatch.setattr(sources, "fetch_fed_futures", lambda *a: (_ for _ in ()).throw(RuntimeError("zq down")))
    monkeypatch.setattr(sources, "fetch_cot", lambda *a: (_ for _ in ()).throw(RuntimeError("cot down")))
    monkeypatch.setattr(sources, "fetch_fred_liquidity", lambda *a, **kw: pd.DataFrame())
    monkeypatch.setattr(sources, "fetch_nyfed_srf", lambda *a, **kw: pd.DataFrame(columns=["accepted_b"]))
    monkeypatch.setattr(sources, "fetch_nyfed_sofr_rates", lambda *a, **kw: pd.DataFrame(columns=sources.SOFR_RATES_COLS))
    monkeypatch.setattr(sources, "fetch_gold_macro_history", lambda *a, **kw: {
        "gold": pd.Series(dtype="float64"), "dxy": pd.Series(dtype="float64"),
        "real10": pd.Series(dtype="float64"), "cpi": pd.Series(dtype="float64"),
    })

    out = cli.cmd_fetch(pd.Timestamp("2026-11-27"))
    assert (out / "snapshot.json").exists()
    assert (tmp_path / ".cache" / "verify" / "weekly-2026-W48.json").exists()
    snap = json.loads((out / "snapshot.json").read_text())
    assert len(snap["warnings"]) == 3

    with pytest.raises(SystemExit, match="No forecast inputs"):
        cli.cmd_forecast("facts", pd.Timestamp("2026-11-27"))
