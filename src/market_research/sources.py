"""Data fetchers: Yahoo Finance (prices), FRED (rates/credit), Treasury.gov (same-day yield top-up)."""

from __future__ import annotations

import io
import os
import time
import tomllib
from dataclasses import dataclass
from pathlib import Path

import pandas as pd
import requests

FRED_URL = "https://api.stlouisfed.org/fred/series/observations"
TREASURY_URL = (
    "https://home.treasury.gov/resource-center/data-chart-center/interest-rates/"
    "daily-treasury-rates.csv/{year}/all?type={kind}&field_tdr_date_value={year}&page&_format=csv"
)

# FRED series id -> (Treasury.gov curve type, column name). FRED's DGS*/DFII* are published from
# these same Treasury curves, roughly one business day later.
TREASURY_TOPUP = {
    "DGS3MO": ("daily_treasury_yield_curve", "3 Mo"),
    "DGS6MO": ("daily_treasury_yield_curve", "6 Mo"),
    "DGS1": ("daily_treasury_yield_curve", "1 Yr"),
    "DGS2": ("daily_treasury_yield_curve", "2 Yr"),
    "DGS5": ("daily_treasury_yield_curve", "5 Yr"),
    "DGS7": ("daily_treasury_yield_curve", "7 Yr"),
    "DGS10": ("daily_treasury_yield_curve", "10 Yr"),
    "DGS20": ("daily_treasury_yield_curve", "20 Yr"),
    "DGS30": ("daily_treasury_yield_curve", "30 Yr"),
    "DFII10": ("daily_treasury_real_yield_curve", "10 YR"),
}


@dataclass(frozen=True)
class Instrument:
    key: str
    label: str
    symbol: str
    source: str  # "yf" | "fred" | "derived"
    group: str
    unit: str  # "price" | "yield" | "spread"
    tenor: float | None = None


def load_universe(path: Path) -> tuple[list[Instrument], dict]:
    with open(path, "rb") as f:
        cfg = tomllib.load(f)
    instruments = [Instrument(**row) for row in cfg["instrument"]]
    return instruments, cfg["groups"]


def _yf_download(tickers: list[str], **kwargs) -> pd.DataFrame:
    import yfinance as yf

    last_exc: Exception | None = None
    for attempt in range(3):
        try:
            raw = yf.download(tickers, **kwargs)
            if raw is not None and not raw.empty:
                return raw
        except Exception as exc:  # noqa: BLE001 — yfinance raises varied network/parse errors
            last_exc = exc
        if attempt < 2:
            time.sleep(0.5 * (attempt + 1))
    if last_exc is not None:
        raise last_exc
    return pd.DataFrame()


def _normalize_yf_close(raw: pd.DataFrame, symbol_map: dict[str, str]) -> pd.DataFrame:
    if raw is None or raw.empty:
        return pd.DataFrame(index=pd.DatetimeIndex([]), columns=list(symbol_map.values()))
    if isinstance(raw.columns, pd.MultiIndex):
        close = raw["Close"].rename(columns=symbol_map)
    elif "Close" in raw.columns:
        only_sym = next(iter(symbol_map))
        close = raw[["Close"]].rename(columns={"Close": symbol_map[only_sym]})
    else:
        return pd.DataFrame(index=pd.DatetimeIndex([]), columns=list(symbol_map.values()))
    idx = pd.to_datetime(close.index)
    if idx.tz is not None:
        idx = idx.tz_convert("America/New_York").tz_localize(None)
    close.index = idx.normalize()
    return close.reindex(columns=list(symbol_map.values()))


def fetch_yahoo(instruments: list[Instrument], start: pd.Timestamp, end: pd.Timestamp) -> pd.DataFrame:
    """Daily closes (dividend/split adjusted) keyed by instrument key. `end` is inclusive."""
    symbols = {i.symbol: i.key for i in instruments if i.source == "yf"}
    if not symbols:
        return pd.DataFrame(index=pd.DatetimeIndex([]))
    raw = _yf_download(
        list(symbols),
        start=start.strftime("%Y-%m-%d"),
        end=(end + pd.Timedelta(days=1)).strftime("%Y-%m-%d"),
        auto_adjust=True,
        progress=False,
        threads=True,
    )
    return _normalize_yf_close(raw, symbols)


def _session() -> requests.Session:
    """Session that retries transient failures (timeouts, 429, 5xx) with backoff."""
    from requests.adapters import HTTPAdapter
    from urllib3.util.retry import Retry

    retry = Retry(total=4, connect=4, read=4, backoff_factor=1.5, status_forcelist=(429, 500, 502, 503, 504))
    s = requests.Session()
    s.mount("https://", HTTPAdapter(max_retries=retry))
    # Keep requests' default User-Agent: FRED's edge drops connections from unrecognised UAs.
    return s


def fetch_fred_series(series_id: str, start: pd.Timestamp, api_key: str, session: requests.Session) -> pd.Series:
    try:
        resp = session.get(
            FRED_URL,
            params={
                "series_id": series_id,
                "api_key": api_key,
                "file_type": "json",
                "observation_start": start.strftime("%Y-%m-%d"),
            },
            timeout=30,
        )
    except requests.RequestException as exc:
        # requests/urllib3 messages embed the full URL, which carries the API key; drop them.
        raise RuntimeError(f"FRED {series_id}: {type(exc).__name__} after retries") from None
    if resp.status_code != 200:
        # Never echo the request URL: it carries the API key.
        raise RuntimeError(f"FRED {series_id}: HTTP {resp.status_code}: {resp.text[:200]}")
    try:
        obs = resp.json().get("observations", [])
    except ValueError:
        raise RuntimeError(f"FRED {series_id}: invalid JSON response") from None
    pts = {pd.Timestamp(o["date"]): float(o["value"]) for o in obs if o.get("value") not in (".", "", None)}
    if not pts:
        return pd.Series(dtype="float64", index=pd.DatetimeIndex([]))
    return pd.Series(pts, dtype="float64").sort_index()


def fetch_fred(instruments: list[Instrument], start: pd.Timestamp) -> pd.DataFrame:
    api_key = os.environ.get("FRED_API_KEY", "").strip()
    if not api_key:
        raise SystemExit("FRED_API_KEY is not set. Copy .env.example to .env and add your free FRED key.")
    fred_insts = [i for i in instruments if i.source == "fred"]
    if not fred_insts:
        return pd.DataFrame(index=pd.DatetimeIndex([]))
    with _session() as session:
        cols = {i.key: fetch_fred_series(i.symbol, start, api_key, session) for i in fred_insts}
    return pd.DataFrame(cols)


def fetch_treasury_curve(kind: str, years: list[int]) -> pd.DataFrame:
    frames = []
    last_exc: Exception | None = None
    with _session() as session:
        for year in years:
            try:
                resp = session.get(TREASURY_URL.format(year=year, kind=kind), timeout=30)
                resp.raise_for_status()
                if not resp.text.strip():
                    continue
                df = pd.read_csv(io.StringIO(resp.text))
                df.index = pd.to_datetime(df.pop("Date"), format="%m/%d/%Y")
                for col in df.columns:
                    df[col] = pd.to_numeric(df[col], errors="coerce")
                frames.append(df)
            except (requests.RequestException, ValueError, KeyError, pd.errors.ParserError) as exc:
                last_exc = exc
    if not frames:
        if last_exc is not None:
            raise last_exc
        return pd.DataFrame()
    return pd.concat(frames).sort_index()


def treasury_topup(
    fred: pd.DataFrame, instruments: list[Instrument], asof: pd.Timestamp, problems: list[str] | None = None
) -> tuple[pd.DataFrame, dict[str, list[str]]]:
    """Fill dates after FRED's last observation (up to `asof`) from Treasury.gov.

    Returns the patched frame and {instrument key: [patched ISO dates]}. The top-up is optional: if Treasury.gov
    fails, FRED's values are kept (about a day behind) and the reason is appended to `problems`.
    """
    by_symbol = {i.symbol: i.key for i in instruments if i.source == "fred"}
    wanted = {by_symbol[sid]: spec for sid, spec in TREASURY_TOPUP.items() if sid in by_symbol}
    years = sorted({asof.year, (asof - pd.Timedelta(days=14)).year})
    curves = {}
    for kind in {k for k, _ in wanted.values()}:
        try:
            curves[kind] = fetch_treasury_curve(kind, years)
        except (requests.RequestException, ValueError, KeyError) as exc:
            reason = f"HTTP {exc.response.status_code}" if getattr(exc, "response", None) is not None else type(exc).__name__
            if problems is not None:
                problems.append(f"Treasury.gov same-day yields unavailable ({kind}: {reason}); "
                                "yields are FRED's latest, which can lag a day.")

    fred = fred.copy()
    patched: dict[str, list[str]] = {}
    for key, (kind, column) in wanted.items():
        curve = curves.get(kind)
        if curve is None or curve.empty or column not in curve:
            continue
        last = fred[key].last_valid_index() if key in fred else None
        extra = pd.to_numeric(curve[column], errors="coerce").dropna()
        extra = extra[(extra.index <= asof) & ((last is None) | (extra.index > last))]
        for date, value in extra.items():
            fred.loc[date, key] = float(value)
        if len(extra):
            patched[key] = [d.strftime("%Y-%m-%d") for d in extra.index]

    # FRED's T10YIE is defined as DGS10 - DFII10; extend it the same way on patched dates.
    if "be10" in fred and {"ust10", "real10"} <= set(fred):
        last_be = fred["be10"].last_valid_index()
        both = fred[["ust10", "real10"]].dropna()
        new = both[(both.index <= asof) & ((last_be is None) | (both.index > last_be))]
        for date, row in new.iterrows():
            fred.loc[date, "be10"] = round(row["ust10"] - row["real10"], 2)
        if len(new):
            patched["be10"] = [d.strftime("%Y-%m-%d") for d in new.index]

    return fred.sort_index(), patched


def load_config(path: Path) -> dict:
    with open(path, "rb") as f:
        return tomllib.load(f)


def fetch_fred_macro(specs: list[dict], start: pd.Timestamp, problems: list[str] | None = None) -> pd.DataFrame:
    """Non-daily FRED series (claims, CPI, payrolls, financial-conditions indices), raw levels."""
    api_key = os.environ.get("FRED_API_KEY", "").strip()
    if not api_key:
        raise SystemExit("FRED_API_KEY is not set. Copy .env.example to .env and add your free FRED key.")
    if not specs:
        return pd.DataFrame(index=pd.DatetimeIndex([]))
    cols: dict[str, pd.Series] = {}
    errors: list[str] = []
    with _session() as session:
        for m in specs:
            try:
                cols[m["key"]] = fetch_fred_series(m["symbol"], start, api_key, session)
            except (RuntimeError, ValueError) as exc:
                errors.append(str(exc))
                if problems is not None:
                    problems.append(str(exc))
    if not cols and errors:
        raise RuntimeError("; ".join(errors))
    return pd.DataFrame(cols)


# ---------------- Fed funds futures (CBOT ZQ, via Yahoo) ----------------
MONTH_CODES = "FGHJKMNQUVXZ"


def fed_futures_symbols(asof: pd.Timestamp, months_ahead: int) -> dict[str, str]:
    """{'2026-11': 'ZQX26.CBT', ...} from the as-of month forward."""
    out = {}
    for i in range(months_ahead + 1):
        d = (asof.to_period("M") + i).to_timestamp()
        out[d.strftime("%Y-%m")] = f"ZQ{MONTH_CODES[d.month - 1]}{d.year % 100:02d}.CBT"
    return out


def fetch_fed_futures(asof: pd.Timestamp, months_ahead: int, lookback_days: int = 65) -> pd.DataFrame:
    """Implied average fed funds rate (100 - price) per contract month, daily. Columns = 'YYYY-MM'."""
    symbols = fed_futures_symbols(asof, months_ahead)
    if not symbols:
        return pd.DataFrame(index=pd.DatetimeIndex([]))
    inv = {v: k for k, v in symbols.items()}
    raw = _yf_download(
        list(symbols.values()),
        start=(asof - pd.Timedelta(days=lookback_days)).strftime("%Y-%m-%d"),
        end=(asof + pd.Timedelta(days=1)).strftime("%Y-%m-%d"),
        auto_adjust=False,
        progress=False,
        threads=True,
    )
    close = _normalize_yf_close(raw, inv).reindex(columns=list(symbols))
    return 100.0 - close


# ---------------- CFTC Commitments of Traders ----------------
COT_URL = "https://publicreporting.cftc.gov/resource/{dataset}.json"


def fetch_cot(specs: list[dict], start: pd.Timestamp) -> dict[str, pd.DataFrame]:
    """Weekly net positions per spec: DataFrame(index=report date, columns=[net, oi, net_pct_oi])."""
    out: dict[str, pd.DataFrame] = {}
    with _session() as session:
        for spec in specs:
            params = {
                "$where": f"cftc_contract_market_code='{spec['code']}' AND "
                          f"report_date_as_yyyy_mm_dd >= '{start:%Y-%m-%d}T00:00:00'",
                "$select": f"report_date_as_yyyy_mm_dd,{spec['long']},{spec['short']},{spec['oi']}",
                "$order": "report_date_as_yyyy_mm_dd",
                "$limit": 5000,
            }
            resp = session.get(COT_URL.format(dataset=spec["dataset"]), params=params, timeout=60)
            resp.raise_for_status()
            rows = resp.json()
            if not rows:
                continue
            df = pd.DataFrame(rows)
            df.index = pd.to_datetime(df.pop("report_date_as_yyyy_mm_dd")).dt.normalize()
            df = df.apply(pd.to_numeric, errors="coerce")
            df = df.groupby(level=0).sum(min_count=1)  # preserve all-NaN rows instead of coercing to 0.0
            oi = df[spec["oi"]].where(df[spec["oi"]] > 0)
            net = df[spec["long"]] - df[spec["short"]]
            out[spec["key"]] = pd.DataFrame({"net": net, "oi": oi, "net_pct_oi": net / oi * 100})
    return out
