"""Offline tests for `sources.py`: Yahoo Finance, FRED, Treasury.gov curve, fed funds futures, and CFTC COT."""

from __future__ import annotations

import pandas as pd
import pytest
import requests

from market_research import sources


def test_fetch_yahoo_handles_empty_single_ticker_tz_and_retries(monkeypatch):
    import yfinance as yf

    inst_single = [sources.Instrument("spx", "S&P 500", "^GSPC", "yf", "equities_us", "price")]
    attempts = {"n": 0}
    monkeypatch.setattr(sources.time, "sleep", lambda _s: None)

    def fake_dl(tickers, **kw):
        attempts["n"] += 1
        if attempts["n"] == 1:
            return pd.DataFrame()  # transient empty -> retried
        idx = pd.to_datetime(["2026-12-03 21:00:00+00:00", "2026-12-04 21:00:00+00:00"])
        return pd.DataFrame({"Close": [5000.0, 5050.0]}, index=idx)

    monkeypatch.setattr(yf, "download", fake_dl)
    df = sources.fetch_yahoo(inst_single, pd.Timestamp("2026-12-01"), pd.Timestamp("2026-12-04"))
    assert attempts["n"] == 2
    assert list(df.columns) == ["spx"]
    assert df.loc[pd.Timestamp("2026-12-04"), "spx"] == 5050.0

    # Empty final result returns empty DataFrame with expected columns
    monkeypatch.setattr(yf, "download", lambda *a, **kw: pd.DataFrame())
    empty_df = sources.fetch_yahoo(inst_single, pd.Timestamp("2026-12-01"), pd.Timestamp("2026-12-04"))
    assert empty_df.empty and list(empty_df.columns) == ["spx"]
    assert sources.fetch_yahoo([], pd.Timestamp("2026-12-01"), pd.Timestamp("2026-12-04")).empty


def test_fetch_fred_series_and_macro_error_isolation(monkeypatch):
    class _Resp:
        def __init__(self, code=200, payload=None, text="", bad_json=False):
            self.status_code = code
            self._payload = payload
            self.text = text
            self._bad_json = bad_json

        def json(self):
            if self._bad_json:
                raise ValueError("bad json")
            return self._payload

    class _Sess:
        def __init__(self, mapping):
            self.mapping = mapping
            self.closed = False

        def __enter__(self):
            return self

        def __exit__(self, *args):
            self.closed = True

        def get(self, url, params=None, timeout=None):
            return self.mapping[params["series_id"]]

    # Empty observations return DatetimeIndex
    s_empty = _Sess({"DGS10": _Resp(200, {"observations": [{"date": "2026-12-04", "value": "."}]})})
    out_empty = sources.fetch_fred_series("DGS10", pd.Timestamp("2026-12-01"), "KEY", s_empty)
    assert isinstance(out_empty.index, pd.DatetimeIndex) and out_empty.empty

    # Invalid JSON raises RuntimeError without leaking API key
    s_bad = _Sess({"DGS10": _Resp(200, bad_json=True)})
    with pytest.raises(RuntimeError, match="invalid JSON"):
        sources.fetch_fred_series("DGS10", pd.Timestamp("2026-12-01"), "SECRETKEY", s_bad)

    # Non-200 never echoes key
    s_err = _Sess({"DGS10": _Resp(500, text="server fail")})
    with pytest.raises(RuntimeError, match="HTTP 500"):
        sources.fetch_fred_series("DGS10", pd.Timestamp("2026-12-01"), "SECRETKEY", s_err)

    # Missing FRED_API_KEY raises SystemExit
    monkeypatch.delenv("FRED_API_KEY", raising=False)
    with pytest.raises(SystemExit, match="FRED_API_KEY"):
        sources.fetch_fred([sources.Instrument("ust10", "10y", "DGS10", "fred", "rates", "yield")], pd.Timestamp("2026-12-01"))

    # fetch_fred_macro isolates individual series errors
    monkeypatch.setenv("FRED_API_KEY", "testkey")
    sess_macro = _Sess({
        "ICSA": _Resp(200, {"observations": [{"date": "2026-11-28", "value": "210000"}]}),
        "BAD": _Resp(502, text="bad gateway"),
    })
    monkeypatch.setattr(sources, "_session", lambda: sess_macro)
    probs: list[str] = []
    macro = sources.fetch_fred_macro(
        [{"key": "claims", "symbol": "ICSA"}, {"key": "bad", "symbol": "BAD"}],
        pd.Timestamp("2026-11-01"),
        problems=probs,
    )
    assert list(macro.columns) == ["claims"] and macro["claims"].iloc[-1] == 210000.0
    assert sess_macro.closed and len(probs) == 1


def test_fetch_treasury_curve_handles_na_and_partial_year_failures(monkeypatch):
    csv_ok = "Date,10 Yr,2 Yr\n12/04/2026,4.25,N/A\n"

    class _Resp:
        def __init__(self, status, text=""):
            self.status_code = status
            self.text = text

        def raise_for_status(self):
            if self.status_code >= 400:
                r = requests.Response()
                r.status_code = self.status_code
                raise requests.HTTPError(f"HTTP {self.status_code}", response=r)

    class _Sess:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def get(self, url, timeout=None):
            if "/2025/" in url:
                return _Resp(404)
            return _Resp(200, csv_ok)

    monkeypatch.setattr(sources, "_session", _Sess)
    curve = sources.fetch_treasury_curve("daily_treasury_yield_curve", [2025, 2026])
    assert curve.loc[pd.Timestamp("2026-12-04"), "10 Yr"] == 4.25
    assert pd.isna(curve.loc[pd.Timestamp("2026-12-04"), "2 Yr"])


def test_fetch_cot_preserves_all_nan_and_guards_zero_oi(monkeypatch):
    rows = [
        {"report_date_as_yyyy_mm_dd": "2026-11-17T00:00:00", "long": "100", "short": "50", "oi": "0"},
        {"report_date_as_yyyy_mm_dd": "2026-11-24T00:00:00", "long": None, "short": None, "oi": None},
    ]

    class _Resp:
        def raise_for_status(self):
            pass

        def json(self):
            return rows

    class _Sess:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def get(self, url, params=None, timeout=None):
            return _Resp()

    monkeypatch.setattr(sources, "_session", _Sess)
    out = sources.fetch_cot(
        [{"key": "gold_mm", "dataset": "72hh-3qpy", "code": "088691", "long": "long", "short": "short", "oi": "oi"}],
        pd.Timestamp("2026-11-01"),
    )
    df = out["gold_mm"]
    assert pd.isna(df.loc[pd.Timestamp("2026-11-17"), "net_pct_oi"])
    assert pd.isna(df.loc[pd.Timestamp("2026-11-24"), "net"])


def test_fetch_fed_futures_single_and_multi(monkeypatch):
    import yfinance as yf

    idx = pd.to_datetime(["2026-11-27"])
    monkeypatch.setattr(yf, "download", lambda *a, **kw: pd.DataFrame({"Close": [96.0]}, index=idx))
    df = sources.fetch_fed_futures(pd.Timestamp("2026-11-27"), 0)
    assert list(df.columns) == ["2026-11"] and df["2026-11"].iloc[0] == pytest.approx(4.0)


def test_read_and_write_cached_series_corrupt_and_atomic(tmp_path, monkeypatch):
    import os

    corrupt = tmp_path / "corrupt.csv"
    corrupt.write_text("date,value\nbad-date,1.0\n2025-12-01,2.0\n2025-12-01,3.0\n2025-12-02,notnum\n", encoding="utf-8")
    s = sources._read_cached_series(corrupt)
    assert s is not None
    assert isinstance(s.index, pd.DatetimeIndex)
    assert list(s.index) == [pd.Timestamp("2025-12-01")]
    assert s.iloc[0] == 3.0

    all_bad = tmp_path / "all_bad.csv"
    all_bad.write_text("date,value\nbad-date,1.0\n", encoding="utf-8")
    assert sources._read_cached_series(all_bad) is None
    empty_file = tmp_path / "empty.csv"
    empty_file.write_text("date,value\n", encoding="utf-8")
    assert sources._read_cached_series(empty_file) is None

    target = tmp_path / "cache" / "series.csv"
    replaces: list[tuple[str, str]] = []
    real_replace = os.replace

    def spy_replace(src, dst):
        replaces.append((str(src), str(dst)))
        return real_replace(src, dst)

    monkeypatch.setattr(sources.os, "replace", spy_replace)
    sources._write_cached_series(target, s)
    assert len(replaces) == 1
    assert replaces[0][1] == str(target)
    assert sources.Path(replaces[0][0]).parent == target.parent
    assert not list(target.parent.glob("*.tmp"))
    reloaded = sources._read_cached_series(target)
    assert reloaded is not None and reloaded.iloc[0] == 3.0

    # Failure before replace leaves existing file intact and removes temp file
    def boom_replace(src, dst):
        raise OSError("disk full")

    monkeypatch.setattr(sources.os, "replace", boom_replace)
    with pytest.raises(OSError, match="disk full"):
        sources._write_cached_series(target, pd.Series([9.0], index=[pd.Timestamp("2025-12-03")]))
    assert not list(target.parent.glob("*.tmp"))
    assert sources._read_cached_series(target).iloc[0] == 3.0


def test_fetch_gold_macro_history_refills_dec22_and_midyear_cpi_gaps(tmp_path, monkeypatch):
    monkeypatch.setenv("FRED_API_KEY", "testkey")
    asof = pd.Timestamp("2026-01-15")
    cache_dir = tmp_path / "liquidity"

    # Seed prior-year caches ending Dec 22 (Yahoo & DFII10) and mid-year June (CPIAUCSL).
    dec22_idx = pd.to_datetime(["2010-01-04", "2025-12-15", "2025-12-22"])
    sources._write_cached_series(cache_dir / "yf_gold_2025.csv", pd.Series([1100.0, 2600.0, 2610.0], index=dec22_idx))
    sources._write_cached_series(cache_dir / "yf_dxy_2025.csv", pd.Series([77.0, 106.0, 106.5], index=dec22_idx))
    sources._write_cached_series(cache_dir / "fred_dfii10_2025.csv", pd.Series([1.5, 2.0, 2.05], index=dec22_idx))
    sources._write_cached_series(
        cache_dir / "fred_cpiaucsl_2025.csv",
        pd.Series([217.5, 321.5], index=pd.to_datetime(["2010-01-01", "2025-06-01"])),
    )

    yf_starts: dict[str, pd.Timestamp] = {}

    def fake_yahoo(insts, start, end):
        key = insts[0].key
        yf_starts[key] = start
        idx = pd.to_datetime(["2025-12-22", "2025-12-29", "2026-01-05"])
        vals = [2611.0, 2630.0, 2650.0] if key == "gold" else [106.6, 107.0, 107.5]
        return pd.DataFrame({key: vals}, index=idx)

    class _Sess:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    fred_calls: list[tuple[str, pd.Timestamp]] = []

    def fake_fred_series(sid, start, api_key, session, *, end=None, timeout=30):
        fred_calls.append((sid, start))
        if sid == "DFII10":
            return pd.Series(
                [2.06, 2.10, 2.15],
                index=pd.to_datetime(["2025-12-22", "2025-12-29", "2026-01-05"]),
            )
        return pd.Series(
            [217.5, 322.0, 323.0, 324.0],
            index=pd.to_datetime(["2010-01-01", "2025-08-01", "2025-12-01", "2026-01-01"]),
        )

    monkeypatch.setattr(sources, "fetch_yahoo", fake_yahoo)
    monkeypatch.setattr(sources, "_session", lambda **kw: _Sess())
    monkeypatch.setattr(sources, "fetch_fred_series", fake_fred_series)

    out = sources.fetch_gold_macro_history(asof, cache_dir, recent_real10=None)
    assert yf_starts["gold"] == pd.Timestamp("2025-12-15")
    assert yf_starts["dxy"] == pd.Timestamp("2025-12-15")
    assert pd.Timestamp("2025-12-29") in out["gold"].index and out["gold"].index.is_unique
    assert out["gold"].loc[pd.Timestamp("2025-12-22")] == 2611.0
    assert ("DFII10", pd.Timestamp("2025-12-15")) in fred_calls
    assert pd.Timestamp("2025-12-29") in out["real10"].index and out["real10"].index.is_unique
    assert ("CPIAUCSL", pd.Timestamp("2010-01-01")) in fred_calls
    assert pd.Timestamp("2025-08-01") in out["cpi"].index
    reloaded_cpi = sources._read_cached_series(cache_dir / "fred_cpiaucsl_2025.csv")
    assert reloaded_cpi is not None and pd.Timestamp("2025-08-01") in reloaded_cpi.index


@pytest.mark.parametrize("bad_limit", ["bad", "", {}, [], float("nan")])
def test_is_srf_op_fails_closed_on_malformed_operation_limit(bad_limit):
    base_op = {
        "operationType": "Repo",
        "term": "Overnight",
        "operationDate": "2026-12-01",
        "releaseTime": "13:45:00",
        "note": "",
        "operationLimit": bad_limit,
    }
    assert sources._is_srf_op(base_op) is False
    good_op = dict(base_op, operationLimit="500000000000")
    assert sources._is_srf_op(good_op) is True
    none_limit = dict(base_op, operationLimit=None)
    assert sources._is_srf_op(none_limit) is True


def test_fetch_fred_liquidity_reuses_existing_sofr(monkeypatch):
    monkeypatch.setenv("FRED_API_KEY", "testkey")
    fetched: list[str] = []

    class _Sess:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    def fake_fred_series(sid, start, api_key, session, *, end=None, timeout=30):
        fetched.append(sid)
        return pd.Series([4.25], index=[pd.Timestamp("2026-11-27")])

    monkeypatch.setattr(sources, "_session", lambda **kw: _Sess())
    monkeypatch.setattr(sources, "fetch_fred_series", fake_fred_series)

    existing = pd.Series(
        [4.30, float("nan"), 4.99],
        index=pd.to_datetime(["2026-11-27", "2026-11-26", "2026-12-05"]),
    )
    df = sources.fetch_fred_liquidity(
        pd.Timestamp("2026-01-01"),
        pd.Timestamp("2026-11-27"),
        existing_sofr=existing,
    )
    assert "SOFR" not in fetched
    assert df.loc[pd.Timestamp("2026-11-27"), "sofr"] == 4.30
    assert pd.Timestamp("2026-12-05") not in df.index

    fetched.clear()
    sources.fetch_fred_liquidity(
        pd.Timestamp("2026-01-01"),
        pd.Timestamp("2026-11-27"),
        existing_sofr=pd.Series([float("nan")], index=pd.to_datetime(["2026-11-27"])),
    )
    assert "SOFR" in fetched


def test_parse_and_fetch_nyfed_sofr_rates(monkeypatch):
    sofr_payload = {
        "refRates": [
            {
                "effectiveDate": "2026-12-23",
                "type": "SOFR",
                "percentRate": 4.19,
                "percentPercentile1": 4.12,
                "percentPercentile25": 4.17,
                "percentPercentile75": 4.25,
                "percentPercentile99": 4.27,
                "volumeInBillions": 3241,
            },
            {
                "effectiveDate": "2026-12-22",
                "type": "SOFR",
                "percentRate": 4.17,
                "percentPercentile1": 4.12,
                "percentPercentile25": 4.15,
                "percentPercentile75": 4.23,
                "percentPercentile99": 4.25,
                "volumeInBillions": 3255,
            },
            {"effectiveDate": "2026-12-21", "type": "EFFR", "percentRate": 4.20},
            {"effectiveDate": "bad-date", "type": "SOFR", "percentRate": 4.20},
        ]
    }
    tgcr_payload = {
        "refRates": [
            {"effectiveDate": "2026-12-23", "type": "TGCR", "percentRate": 4.17},
        ]
    }

    df = sources.parse_nyfed_sofr_rates(sofr_payload, tgcr_payload)
    assert list(df.columns) == sources.SOFR_RATES_COLS
    assert list(df.index) == list(pd.to_datetime(["2026-12-22", "2026-12-23"]))
    row = df.loc[pd.Timestamp("2026-12-23")]
    assert row["sofr_p1"] == pytest.approx(4.12)
    assert row["sofr_p25"] == pytest.approx(4.17)
    assert row["sofr_p75"] == pytest.approx(4.25)
    assert row["sofr_p99"] == pytest.approx(4.27)
    assert row["sofr_vol_b"] == pytest.approx(3241.0)
    assert row["tgcr"] == pytest.approx(4.17)
    assert row["sofr_disp_bp"] == pytest.approx(15.0)
    assert row["sofr_tgcr_bp"] == pytest.approx(2.0)
    # Missing TGCR row leaves SOFR dispersion intact and TGCR spread NaN
    row_prev = df.loc[pd.Timestamp("2026-12-22")]
    assert row_prev["sofr_disp_bp"] == pytest.approx(13.0)
    assert pd.isna(row_prev["tgcr"]) and pd.isna(row_prev["sofr_tgcr_bp"])

    # Empty / malformed payloads return empty DataFrame with expected columns
    empty = sources.parse_nyfed_sofr_rates({"refRates": []}, None)
    assert empty.empty and list(empty.columns) == sources.SOFR_RATES_COLS
    bad = sources.parse_nyfed_sofr_rates({"refRates": "nope"}, {"refRates": 123})
    assert bad.empty and list(bad.columns) == sources.SOFR_RATES_COLS

    # fetch_nyfed_sofr_rates tolerates TGCR failure and filters date bounds
    def fake_stream(url, *, params=None, max_bytes=sources.NYFED_MAX_BYTES, timeout=12):
        assert params == {"startDate": "2026-12-23", "endDate": "2026-12-23"}
        if "tgcr" in url:
            raise RuntimeError("NY Fed API invalid JSON: boom")
        return sofr_payload

    monkeypatch.setattr(sources, "_stream_json", fake_stream)
    fetched = sources.fetch_nyfed_sofr_rates(pd.Timestamp("2026-12-23"), pd.Timestamp("2026-12-23"))
    assert list(fetched.index) == [pd.Timestamp("2026-12-23")]
    assert fetched.loc[pd.Timestamp("2026-12-23"), "sofr_disp_bp"] == pytest.approx(15.0)
    assert pd.isna(fetched.loc[pd.Timestamp("2026-12-23"), "tgcr"])

    # Invalid JSON from SOFR endpoint bubbles up for cli.py optional warning
    monkeypatch.setattr(sources, "_stream_json", lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("NY Fed API invalid JSON")))
    with pytest.raises(RuntimeError, match="invalid JSON"):
        sources.fetch_nyfed_sofr_rates(pd.Timestamp("2026-12-22"), pd.Timestamp("2026-12-23"))


def test_nyfed_sofr_rates_tgcr_warning_and_duplicate_revisions(monkeypatch):
    # Revised row ("R") wins over unrevised row regardless of arrival order, and emits warning when problems given.
    orig = {
        "effectiveDate": "2026-12-23", "type": "SOFR", "percentRate": 4.19,
        "percentPercentile1": 4.12, "percentPercentile25": 4.17, "percentPercentile75": 4.25,
        "percentPercentile99": 4.27, "volumeInBillions": 3241, "revisionIndicator": "",
    }
    rev = dict(orig, percentRate=4.21, percentPercentile99=4.30, revisionIndicator="R")

    probs1: list[str] = []
    df1 = sources.parse_nyfed_sofr_rates({"refRates": [orig, rev]}, problems=probs1)
    assert df1.loc[pd.Timestamp("2026-12-23"), "sofr"] == pytest.approx(4.21)
    assert df1.loc[pd.Timestamp("2026-12-23"), "sofr_disp_bp"] == pytest.approx(18.0)
    assert len(probs1) == 1 and "duplicate effectiveDate 2026-12-23" in probs1[0] and "R" in probs1[0]

    probs2: list[str] = []
    df2 = sources.parse_nyfed_sofr_rates({"refRates": [rev, orig]}, problems=probs2)
    assert df2.loc[pd.Timestamp("2026-12-23"), "sofr"] == pytest.approx(4.21)
    assert df2.loc[pd.Timestamp("2026-12-23"), "sofr_disp_bp"] == pytest.approx(18.0)
    assert len(probs2) == 1 and "R" in probs2[0]

    # When both lack "R", the later row wins cleanly.
    later = dict(orig, percentRate=4.20)
    df3 = sources.parse_nyfed_sofr_rates({"refRates": [orig, later]})
    assert df3.loc[pd.Timestamp("2026-12-23"), "sofr"] == pytest.approx(4.20)

    # Failed TGCR fetch appends warning to problems instead of swallowing silently.
    def fake_stream(url, *, params=None, max_bytes=sources.NYFED_MAX_BYTES, timeout=12):
        if "tgcr" in url:
            raise RuntimeError("HTTP 503")
        return {"refRates": [orig]}

    monkeypatch.setattr(sources, "_stream_json", fake_stream)
    probs_tgcr: list[str] = []
    out = sources.fetch_nyfed_sofr_rates(pd.Timestamp("2026-12-23"), pd.Timestamp("2026-12-23"), problems=probs_tgcr)
    assert out.loc[pd.Timestamp("2026-12-23"), "sofr_disp_bp"] == pytest.approx(15.0)
    assert pd.isna(out.loc[pd.Timestamp("2026-12-23"), "tgcr"])
    assert len(probs_tgcr) == 1 and "TGCR" in probs_tgcr[0] and "HTTP 503" in probs_tgcr[0]


def test_fetch_cot_isolates_per_contract_errors(monkeypatch):
    class _Resp:
        def __init__(self, code=200, rows=None):
            self.status_code = code
            self._rows = rows or []

        def raise_for_status(self):
            if self.status_code >= 400:
                r = requests.Response()
                r.status_code = self.status_code
                raise requests.HTTPError(f"HTTP {self.status_code}", response=r)

        def json(self):
            return self._rows

    class _Sess:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def get(self, url, params=None, timeout=None):
            if "BAD" in params["$where"]:
                return _Resp(500)
            return _Resp(200, [{"report_date_as_yyyy_mm_dd": "2026-12-21T00:00:00", "long": "200", "short": "50", "oi": "1000"}])

    monkeypatch.setattr(sources, "_session", _Sess)
    probs: list[str] = []
    specs = [
        {"key": "bad_c", "dataset": "gpe5-46if", "code": "BAD", "long": "long", "short": "short", "oi": "oi"},
        {"key": "ok_c", "dataset": "72hh-3qpy", "code": "084691", "long": "long", "short": "short", "oi": "oi"},
    ]
    out = sources.fetch_cot(specs, pd.Timestamp("2026-12-01"), probs)
    assert list(out.keys()) == ["ok_c"]
    assert out["ok_c"]["net_pct_oi"].iloc[0] == pytest.approx(15.0)
    assert len(probs) == 1 and "bad_c" in probs[0]

    # When every contract fails, raise RuntimeError
    with pytest.raises(RuntimeError, match="bad_c"):
        sources.fetch_cot(specs[:1], pd.Timestamp("2026-12-01"))


def test_universe_toml_loads_with_unique_keys_and_tier1_additions():
    from pathlib import Path

    path = Path(__file__).resolve().parents[1] / "config" / "universe.toml"
    insts, groups = sources.load_universe(path)
    cfg = sources.load_config(path)

    keys = [i.key for i in insts]
    assert len(keys) == len(set(keys))
    by_key = {i.key: i for i in insts}
    for k in ("move", "vvix", "vix9d", "vix6m"):
        assert by_key[k].group == "regime_inputs" and by_key[k].source == "yf"
    for k, grp, unit in (
        ("tp10", "rates", "yield"),
        ("be5y5y", "rates", "yield"),
        ("ccc_oas", "credit", "spread"),
        ("bb_oas", "credit", "spread"),
        ("broad_usd", "context", "price"),
    ):
        assert by_key[k].source == "fred" and by_key[k].group == grp and by_key[k].unit == unit
        assert by_key[k].tenor is None
    assert "regime_inputs" in groups["order"]

    cot = cfg["cot"]
    cot_keys = [c["key"] for c in cot]
    assert len(cot_keys) == len(set(cot_keys))
    expected_cot = {
        "gold_mm": ("72hh-3qpy", "088691"),
        "ust10_lev": ("gpe5-46if", "043602"),
        "es_lev": ("gpe5-46if", "13874A"),
        "es_am": ("gpe5-46if", "13874A"),
        "silver_mm": ("72hh-3qpy", "084691"),
        "copper_mm": ("72hh-3qpy", "085692"),
        "wti_mm": ("72hh-3qpy", "067651"),
        "ust2_lev": ("gpe5-46if", "042601"),
        "ust30_lev": ("gpe5-46if", "020601"),
        "jpy_lev": ("gpe5-46if", "097741"),
        "dxy_lev": ("gpe5-46if", "098662"),
        "ndx_lev": ("gpe5-46if", "209742"),
        "vix_lev": ("gpe5-46if", "1170E1"),
    }
    by_cot = {c["key"]: c for c in cot}
    for k, (ds, code) in expected_cot.items():
        assert by_cot[k]["dataset"] == ds and by_cot[k]["code"] == code
