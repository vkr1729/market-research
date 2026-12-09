"""Data fetchers: Yahoo Finance (prices), FRED (rates/credit), Treasury.gov (same-day yield top-up)."""

from __future__ import annotations

import io
import os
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


def fetch_yahoo(instruments: list[Instrument], start: pd.Timestamp, end: pd.Timestamp) -> pd.DataFrame:
    """Daily closes (dividend/split adjusted) keyed by instrument key. `end` is inclusive."""
    import yfinance as yf

    symbols = {i.symbol: i.key for i in instruments if i.source == "yf"}
    raw = yf.download(
        list(symbols),
        start=start.strftime("%Y-%m-%d"),
        end=(end + pd.Timedelta(days=1)).strftime("%Y-%m-%d"),
        auto_adjust=True,
        progress=False,
        threads=True,
    )
    close = raw["Close"] if isinstance(raw.columns, pd.MultiIndex) else raw[["Close"]]
    close = close.rename(columns=symbols)
    close.index = pd.to_datetime(close.index).tz_localize(None).normalize()
    return close.reindex(columns=list(symbols.values()))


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
    obs = resp.json().get("observations", [])
    s = pd.Series(
        {pd.Timestamp(o["date"]): float(o["value"]) for o in obs if o["value"] not in (".", "")},
        dtype="float64",
    )
    return s.sort_index()


def fetch_fred(instruments: list[Instrument], start: pd.Timestamp) -> pd.DataFrame:
    api_key = os.environ.get("FRED_API_KEY", "").strip()
    if not api_key:
        raise SystemExit("FRED_API_KEY is not set. Copy .env.example to .env and add your free FRED key.")
    session = _session()
    cols = {i.key: fetch_fred_series(i.symbol, start, api_key, session) for i in instruments if i.source == "fred"}
    return pd.DataFrame(cols)


def fetch_treasury_curve(kind: str, years: list[int]) -> pd.DataFrame:
    frames = []
    for year in years:
        resp = requests.get(TREASURY_URL.format(year=year, kind=kind), timeout=30)
        resp.raise_for_status()
        if not resp.text.strip():
            continue
        df = pd.read_csv(io.StringIO(resp.text))
        df.index = pd.to_datetime(df.pop("Date"), format="%m/%d/%Y")
        frames.append(df)
    if not frames:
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
        extra = curve[column].dropna()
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


def fetch_fred_macro(specs: list[dict], start: pd.Timestamp) -> pd.DataFrame:
    """Non-daily FRED series (claims, CPI, payrolls, financial-conditions indices), raw levels."""
    api_key = os.environ.get("FRED_API_KEY", "").strip()
    if not api_key:
        raise SystemExit("FRED_API_KEY is not set. Copy .env.example to .env and add your free FRED key.")
    session = _session()
    return pd.DataFrame({m["key"]: fetch_fred_series(m["symbol"], start, api_key, session) for m in specs})


# ---------------- Fed funds futures (CBOT ZQ, via Yahoo) ----------------
MONTH_CODES = "FGHJKMNQUVXZ"


def fed_futures_symbols(asof: pd.Timestamp, months_ahead: int) -> dict[str, str]:
    """{'2026-11': 'ZQX26.CBT', ...} from the as-of month forward."""
    out = {}
    for i in range(months_ahead + 1):
        d = (asof.to_period("M") + i).to_timestamp()
        out[d.strftime("%Y-%m")] = f"ZQ{MONTH_CODES[d.month - 1]}{d.year % 100:02d}.CBT"
    return out


def fetch_fed_futures(asof: pd.Timestamp, months_ahead: int, lookback_days: int = 45) -> pd.DataFrame:
    """Implied average fed funds rate (100 - price) per contract month, daily. Columns = 'YYYY-MM'."""
    import yfinance as yf

    symbols = fed_futures_symbols(asof, months_ahead)
    raw = yf.download(list(symbols.values()),
                      start=(asof - pd.Timedelta(days=lookback_days)).strftime("%Y-%m-%d"),
                      end=(asof + pd.Timedelta(days=1)).strftime("%Y-%m-%d"),
                      auto_adjust=False, progress=False, threads=True)
    close = raw["Close"] if isinstance(raw.columns, pd.MultiIndex) else raw[["Close"]]
    close.index = pd.to_datetime(close.index).tz_localize(None).normalize()
    inv = {v: k for k, v in symbols.items()}
    return (100.0 - close.rename(columns=inv)).reindex(columns=list(symbols))


# ---------------- CFTC Commitments of Traders ----------------
COT_URL = "https://publicreporting.cftc.gov/resource/{dataset}.json"


def fetch_cot(specs: list[dict], start: pd.Timestamp) -> dict[str, pd.DataFrame]:
    """Weekly net positions per spec: DataFrame(index=report date, columns=[net, oi, net_pct_oi])."""
    session = _session()
    out: dict[str, pd.DataFrame] = {}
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
        df = df.groupby(level=0).sum()  # guard against duplicate rows per date
        net = df[spec["long"]] - df[spec["short"]]
        out[spec["key"]] = pd.DataFrame({"net": net, "oi": df[spec["oi"]], "net_pct_oi": net / df[spec["oi"]] * 100})
    return out
