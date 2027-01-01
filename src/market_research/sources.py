"""Data fetchers: Yahoo Finance (prices), FRED (rates/credit), Treasury.gov (same-day yield top-up)."""

from __future__ import annotations

import html
import io
import json
import logging
import os
import re
import tempfile
import time
import tomllib
from dataclasses import dataclass
from pathlib import Path

import pandas as pd
import requests

FRED_URL = "https://api.stlouisfed.org/fred/series/observations"
NYFED_SEARCH_URL = "https://markets.newyorkfed.org/api/rp/results/search.json"
NYFED_LAST2W_URL = "https://markets.newyorkfed.org/api/rp/repo/all/results/lastTwoWeeks.json"
NYFED_SOFR_SEARCH_URL = "https://markets.newyorkfed.org/api/rates/secured/sofr/search.json"
NYFED_TGCR_SEARCH_URL = "https://markets.newyorkfed.org/api/rates/secured/tgcr/search.json"
NYFED_MAX_BYTES = 10_000_000
_HTML_TAG_RE = re.compile(r"<[^>]+>")
logger = logging.getLogger(__name__)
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
    kwargs = dict(start=start.strftime("%Y-%m-%d"), end=(end + pd.Timedelta(days=1)).strftime("%Y-%m-%d"),
                  auto_adjust=True, progress=False)
    close = _normalize_yf_close(_yf_download(list(symbols), threads=True, **kwargs), symbols)
    missing = {s: k for s, k in symbols.items() if k not in close or close[k].isna().all()}
    for sym, key in (missing.items() if len(missing) <= 25 else ()):  # more than that is an outage
        try:
            one = _normalize_yf_close(_yf_download([sym], threads=False, **kwargs), {sym: key})
        except Exception:  # noqa: BLE001 — still missing; data_blockers() decides if that is fatal
            continue
        if key in one and one[key].notna().any():
            close = close.drop(columns=key, errors="ignore").join(one[[key]], how="outer")
    return close.reindex(columns=list(symbols.values()))


def _session(total: int = 4, backoff: float = 1.5) -> requests.Session:
    """Session that retries transient failures (timeouts, 429, 5xx) with backoff."""
    from requests.adapters import HTTPAdapter
    from urllib3.util.retry import Retry

    retry = Retry(total=total, connect=total, read=total, backoff_factor=backoff, status_forcelist=(429, 500, 502, 503, 504))
    s = requests.Session()
    s.mount("https://", HTTPAdapter(max_retries=retry))
    # Keep requests' default User-Agent: FRED's edge drops connections from unrecognised UAs.
    return s


def fetch_fred_series(
    series_id: str,
    start: pd.Timestamp,
    api_key: str,
    session: requests.Session,
    *,
    end: pd.Timestamp | None = None,
    timeout: int = 30,
) -> pd.Series:
    params = {
        "series_id": series_id,
        "api_key": api_key,
        "file_type": "json",
        "observation_start": start.strftime("%Y-%m-%d"),
    }
    if end is not None:
        params["observation_end"] = end.strftime("%Y-%m-%d")
    try:
        resp = session.get(FRED_URL, params=params, timeout=timeout)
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
    cols, problems = {}, []
    with _session() as session:
        for i in fred_insts:
            try:
                cols[i.key] = fetch_fred_series(i.symbol, start, api_key, session)
            except (requests.RequestException, RuntimeError) as exc:
                problems.append(f"FRED {i.symbol}: {type(exc).__name__}")  # never log the URL: it holds the key
    if problems and len(problems) > len(fred_insts) // 4:
        raise RuntimeError("; ".join(problems))
    if problems:
        logger.warning("FRED partial failures: %s", "; ".join(problems))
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


def fetch_cot(
    specs: list[dict], start: pd.Timestamp, problems: list[str] | None = None
) -> dict[str, pd.DataFrame]:
    """Weekly net positions per spec: DataFrame(index=report date, columns=[net, oi, net_pct_oi]).

    Per-contract failures are isolated so one unavailable contract does not abort the batch.
    """
    out: dict[str, pd.DataFrame] = {}
    errors: list[str] = []
    with _session() as session:
        for spec in specs:
            try:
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
                out[spec["key"]] = pd.DataFrame({
                    "net": net, "oi": oi, "net_pct_oi": net / oi * 100,
                    "long": df[spec["long"]], "short": df[spec["short"]],
                })
            except (requests.RequestException, ValueError, KeyError) as exc:
                msg = f"CFTC COT {spec.get('key', '?')} ({spec.get('code', '?')}): {exc}"
                errors.append(msg)
                if problems is not None:
                    problems.append(msg)
    if specs and not out and errors:
        raise RuntimeError("; ".join(errors))
    return out


# ---------------- Liquidity plumbing (FRED + NY Fed Markets API) ----------------
LIQUIDITY_FRED = {
    "iorb": "IORB",
    "sofr": "SOFR",
    "wresbal": "WRESBAL",
    "walcl": "WALCL",
    "wdtgal": "WDTGAL",
    "wlrral": "WLRRAL",
    "gdp": "GDP",
}


def _strip_html_note(raw: str | None) -> str:
    if not raw:
        return ""
    return re.sub(r"\s+", " ", html.unescape(_HTML_TAG_RE.sub(" ", str(raw)))).strip()


def _stream_json(url: str, *, params: dict | None = None, max_bytes: int = NYFED_MAX_BYTES, timeout: int = 12) -> dict:
    """GET JSON with no redirects and a strict streamed body-size cap."""
    with _session(total=2, backoff=0.8) as session:
        resp = session.get(url, params=params, timeout=timeout, allow_redirects=False, stream=True)
        try:
            if 300 <= resp.status_code < 400:
                raise RuntimeError(f"NY Fed API unexpected redirect HTTP {resp.status_code}")
            resp.raise_for_status()
            buf = bytearray()
            for chunk in resp.iter_content(chunk_size=65536):
                buf.extend(chunk)
                if len(buf) > max_bytes:
                    raise RuntimeError(f"NY Fed API response exceeded {max_bytes} bytes")
        finally:
            resp.close()
    try:
        data = json.loads(buf.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise RuntimeError(f"NY Fed API invalid JSON: {exc}") from None
    if not isinstance(data, dict):
        raise RuntimeError("NY Fed API expected JSON object")
    return data


def _is_srf_op(op: dict) -> bool:
    """Strict client-side filter isolating overnight Standing Repo Facility ops (excludes SVEs, Term, Reverse Repo)."""
    if op.get("operationType") != "Repo" or op.get("term") != "Overnight":
        return False
    note = _strip_html_note(op.get("note")).lower()
    if "small value" in note or re.search(r"\bsve\b", note):
        return False
    limit = op.get("operationLimit")
    if limit is not None:
        try:
            if not (float(limit) >= 1e9):
                return False
        except (TypeError, ValueError):
            return False
    op_date = str(op.get("operationDate") or "")
    rel = op.get("releaseTime")
    if rel is None:
        # Early SRF window (2021-07-28..2021-09-17) omitted releaseTime.
        return op_date < "2021-09-20"
    hour = str(rel)[:2]
    if hour not in ("08", "13", "14"):
        logger.warning("Dropping NY Fed overnight repo op on %s with unexpected releaseTime %r", op_date, rel)
        return False
    return True


def parse_nyfed_srf(payload: dict) -> pd.DataFrame:
    """Aggregate NY Fed repo JSON into daily $B SRF accepted amounts (AM+PM summed, $0 preserved)."""
    ops = ((payload.get("repo") or {}).get("operations")) or []
    rows: dict[pd.Timestamp, dict] = {}
    for op in ops:
        if not isinstance(op, dict) or not _is_srf_op(op):
            continue
        dt_raw = op.get("operationDate")
        if not dt_raw:
            continue
        dt = pd.Timestamp(dt_raw).normalize()
        rec = rows.setdefault(dt, {
            "accepted_usd": 0.0, "treasury_usd": 0.0, "agency_usd": 0.0, "mbs_usd": 0.0, "offering_rate": None,
        })
        acc = op.get("totalAmtAccepted")
        if acc is not None:
            rec["accepted_usd"] += float(acc)
        for d in (op.get("details") or []):
            if not isinstance(d, dict):
                continue
            sec = str(d.get("securityType") or "").lower()
            d_acc = float(d.get("amtAccepted") or 0.0)
            if "treasury" in sec:
                rec["treasury_usd"] += d_acc
            elif "mortgage" in sec or "mbs" in sec:
                rec["mbs_usd"] += d_acc
            elif "agency" in sec:
                rec["agency_usd"] += d_acc
            # Coalesce schema shift: minimumBidRate (<= 2025-12-10) -> percentOfferingRate (>= 2025-12-11)
            rate = d.get("percentOfferingRate")
            if rate is None:
                rate = d.get("minimumBidRate")
            if rate is not None:
                rec["offering_rate"] = float(rate)
    if not rows:
        return pd.DataFrame(columns=["accepted_b", "treasury_b", "agency_b", "mbs_b", "offering_rate"], index=pd.DatetimeIndex([]))
    out = []
    for dt in sorted(rows):
        r = rows[dt]
        out.append({
            "date": dt,
            "accepted_b": r["accepted_usd"] / 1e9,
            "treasury_b": r["treasury_usd"] / 1e9,
            "agency_b": r["agency_usd"] / 1e9,
            "mbs_b": r["mbs_usd"] / 1e9,
            "offering_rate": r["offering_rate"],
        })
    return pd.DataFrame(out).set_index("date")


def fetch_nyfed_srf(start: pd.Timestamp, end: pd.Timestamp, *, last_two_weeks: bool = False) -> pd.DataFrame:
    """Fetch overnight SRF operations from NY Fed Markets API (free, unauthenticated)."""
    if last_two_weeks:
        payload = _stream_json(NYFED_LAST2W_URL)
    else:
        payload = _stream_json(
            NYFED_SEARCH_URL,
            params={
                "startDate": start.strftime("%Y-%m-%d"),
                "endDate": end.strftime("%Y-%m-%d"),
                "operationTypes": "Repo",  # plural required; singular is a silent no-op
            },
        )
    df = parse_nyfed_srf(payload)
    if df.empty:
        return df
    return df[(df.index >= start.normalize()) & (df.index <= end.normalize())]


SOFR_RATES_COLS = [
    "sofr", "sofr_p1", "sofr_p25", "sofr_p75", "sofr_p99", "sofr_vol_b", "tgcr", "sofr_disp_bp", "sofr_tgcr_bp",
]


def _coerce_float(val) -> float:
    num = pd.to_numeric(val, errors="coerce")
    return float(num) if pd.notna(num) else float("nan")


def _extract_ref_rates(
    payload: dict | None, expected_type: str, problems: list[str] | None = None
) -> dict[pd.Timestamp, dict]:
    if not isinstance(payload, dict):
        return {}
    rows = payload.get("refRates") or []
    if not isinstance(rows, list):
        return {}
    out: dict[pd.Timestamp, dict] = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        rtype = row.get("type")
        if rtype is not None and str(rtype).upper() != expected_type:
            continue
        dt_raw = row.get("effectiveDate")
        if not dt_raw:
            continue
        dt = pd.to_datetime(dt_raw, errors="coerce")
        if pd.isna(dt):
            continue
        key = pd.Timestamp(dt).normalize()
        if key in out:
            rev_old = str(out[key].get("revisionIndicator") or "").strip().upper()
            rev_new = str(row.get("revisionIndicator") or "").strip().upper()
            keep_new = (rev_new == "R") or (rev_old != "R")
            if keep_new:
                out[key] = row
                kept = rev_new or "latest"
            else:
                kept = rev_old
            if problems is not None:
                problems.append(f"NY Fed {expected_type} duplicate effectiveDate {key:%Y-%m-%d}; kept revision {kept}.")
        else:
            out[key] = row
    return out


def parse_nyfed_sofr_rates(
    sofr_payload: dict | None,
    tgcr_payload: dict | None = None,
    problems: list[str] | None = None,
) -> pd.DataFrame:
    """Parse NY Fed SOFR + optional TGCR refRates JSON into daily dispersion & bilateral-spread metrics."""
    sofr_rows = _extract_ref_rates(sofr_payload, "SOFR", problems=problems)
    if not sofr_rows:
        return pd.DataFrame(columns=SOFR_RATES_COLS, index=pd.DatetimeIndex([]))
    tgcr_rows = _extract_ref_rates(tgcr_payload, "TGCR", problems=problems)
    records = []
    for dt in sorted(sofr_rows):
        sr = sofr_rows[dt]
        tr = tgcr_rows.get(dt) or {}
        sofr = _coerce_float(sr.get("percentRate"))
        p1 = _coerce_float(sr.get("percentPercentile1"))
        p25 = _coerce_float(sr.get("percentPercentile25"))
        p75 = _coerce_float(sr.get("percentPercentile75"))
        p99 = _coerce_float(sr.get("percentPercentile99"))
        vol_b = _coerce_float(sr.get("volumeInBillions"))
        tgcr = _coerce_float(tr.get("percentRate"))
        records.append({
            "date": dt,
            "sofr": sofr,
            "sofr_p1": p1,
            "sofr_p25": p25,
            "sofr_p75": p75,
            "sofr_p99": p99,
            "sofr_vol_b": vol_b,
            "tgcr": tgcr,
            "sofr_disp_bp": (p99 - p1) * 100.0 if pd.notna(p99) and pd.notna(p1) else float("nan"),
            "sofr_tgcr_bp": (sofr - tgcr) * 100.0 if pd.notna(sofr) and pd.notna(tgcr) else float("nan"),
        })
    return pd.DataFrame(records).set_index("date")[SOFR_RATES_COLS]


def fetch_nyfed_sofr_rates(
    start: pd.Timestamp, end: pd.Timestamp, problems: list[str] | None = None
) -> pd.DataFrame:
    """Fetch SOFR percentiles/volume and TGCR from NY Fed Markets API (free, unauthenticated)."""
    params = {
        "startDate": start.strftime("%Y-%m-%d"),
        "endDate": end.strftime("%Y-%m-%d"),
    }
    sofr_payload = _stream_json(NYFED_SOFR_SEARCH_URL, params=params)
    try:
        tgcr_payload = _stream_json(NYFED_TGCR_SEARCH_URL, params=params)
    except (requests.RequestException, RuntimeError, ValueError) as exc:
        tgcr_payload = None
        if problems is not None:
            problems.append(f"NY Fed TGCR unavailable ({exc}); SOFR-TGCR spread omitted.")
    df = parse_nyfed_sofr_rates(sofr_payload, tgcr_payload, problems=problems)
    if df.empty:
        return df
    return df[(df.index >= start.normalize()) & (df.index <= end.normalize())]


def fetch_fred_liquidity(
    start: pd.Timestamp,
    asof: pd.Timestamp,
    problems: list[str] | None = None,
    *,
    include_fallback_repo: bool = False,
    existing_sofr: pd.Series | None = None,
) -> pd.DataFrame:
    """Fetch optional liquidity plumbing FRED series with tighter retry/timeout budget (never SystemExit)."""
    api_key = os.environ.get("FRED_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("FRED_API_KEY is not set.")
    specs = dict(LIQUIDITY_FRED)
    if include_fallback_repo:
        specs["rponttld"] = "RPONTTLD"
    cols: dict[str, pd.Series] = {}
    if existing_sofr is not None:
        s = existing_sofr.dropna().sort_index()
        s = s[s.index <= asof]
        if not s.empty:
            cols["sofr"] = s
    errors: list[str] = []
    with _session(total=2, backoff=0.8) as session:
        for key, sid in specs.items():
            if key in cols:
                continue
            try:
                cols[key] = fetch_fred_series(sid, start, api_key, session, end=asof, timeout=12)
            except (RuntimeError, ValueError) as exc:
                errors.append(str(exc))
                if problems is not None:
                    problems.append(str(exc))
    if not cols and errors:
        raise RuntimeError("; ".join(errors))
    return pd.DataFrame(cols)


def fetch_rponttld_fallback(start: pd.Timestamp, asof: pd.Timestamp) -> pd.DataFrame:
    """Fallback daily overnight repo proxy ($B, includes SVEs & non-SRF ops; 2021-07-28+ only)."""
    api_key = os.environ.get("FRED_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("FRED_API_KEY is not set.")
    eff_start = max(start.normalize(), pd.Timestamp("2021-07-28"))
    with _session(total=2, backoff=0.8) as session:
        s = fetch_fred_series("RPONTTLD", eff_start, api_key, session, end=asof, timeout=12)
    if s.empty:
        return pd.DataFrame(columns=["accepted_b"], index=pd.DatetimeIndex([]))
    return pd.DataFrame({"accepted_b": s.values}, index=s.index)


def fetch_iorb_optional(start: pd.Timestamp, asof: pd.Timestamp) -> pd.Series:
    """Fetch IORB safely for optional callers (raises RuntimeError rather than SystemExit)."""
    api_key = os.environ.get("FRED_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("FRED_API_KEY is not set.")
    with _session(total=2, backoff=0.8) as session:
        return fetch_fred_series("IORB", start, api_key, session, end=asof, timeout=12)


# ---------------- Long-history cache for Gold Macro Benchmark ----------------
def _read_cached_series(path: Path) -> pd.Series | None:
    if not path.exists():
        return None
    try:
        df = pd.read_csv(path, index_col=0)
        if df.empty:
            return None
        s = pd.to_numeric(df.iloc[:, 0], errors="coerce")
        s.index = pd.to_datetime(df.index, format="ISO8601", errors="coerce")
        s = s[s.index.notna()].dropna()
        if s.empty:
            return None
        s = s.groupby(level=0).last().sort_index()
        return s if not s.empty else None
    except (OSError, ValueError, pd.errors.ParserError):
        return None


def _write_cached_series(path: Path, s: pd.Series) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
            encoding="utf-8",
        ) as fh:
            tmp_path = Path(fh.name)
            s.dropna().sort_index().to_frame("value").to_csv(fh, index_label="date")
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, path)
        tmp_path = None
    finally:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)


def fetch_gold_macro_history(
    asof: pd.Timestamp,
    cache_dir: Path,
    recent_real10: pd.Series | None = None,
    problems: list[str] | None = None,
) -> dict[str, pd.Series]:
    """Fetch 2010+ GC=F, DX-Y.NYB, DFII10, CPIAUCSL, caching immutable completed prior years under .cache/liquidity/."""
    start = pd.Timestamp("2010-01-01")
    hist_end = pd.Timestamp(year=asof.year - 1, month=12, day=31)
    out: dict[str, pd.Series] = {}

    # 1. Yahoo Finance: GC=F & DX-Y.NYB (split immutable history through prior Dec 31 + live tail)
    for key, sym in (("gold", "GC=F"), ("dxy", "DX-Y.NYB")):
        cpath = cache_dir / f"yf_{key}_{hist_end.year}.csv"
        cached = _read_cached_series(cpath)
        if cached is not None and cached.index.min() <= pd.Timestamp("2010-01-10") and cached.index.max() >= hist_end - pd.Timedelta(days=10):
            tail_start = min(hist_end + pd.Timedelta(days=1), cached.index.max() - pd.Timedelta(days=7))
            tail_df = fetch_yahoo([Instrument(key, key, sym, "yf", "context", "price")], tail_start, asof)
            tail = tail_df[key].dropna() if key in tail_df else pd.Series(dtype="float64")
            s = pd.concat([cached, tail]).groupby(level=0).last().sort_index()
        else:
            full_df = fetch_yahoo([Instrument(key, key, sym, "yf", "context", "price")], start, asof)
            s = full_df[key].dropna() if key in full_df else pd.Series(dtype="float64")
            past = s[s.index <= hist_end]
            if not past.empty and asof.year > 2010:
                _write_cached_series(cpath, past)
        out[key] = s[s.index <= asof]

    # 2. FRED: DFII10 & CPIAUCSL (reuse recent_real10 tail when passed to avoid duplicate live fetch / top-up drift)
    api_key = os.environ.get("FRED_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("FRED_API_KEY is not set.")
    with _session(total=2, backoff=0.8) as session:
        # DFII10
        r_path = cache_dir / f"fred_dfii10_{hist_end.year}.csv"
        r_cached = _read_cached_series(r_path)
        if r_cached is None or r_cached.index.min() > pd.Timestamp("2010-01-15") or r_cached.index.max() < hist_end - pd.Timedelta(days=10):
            r_hist = fetch_fred_series("DFII10", start, api_key, session, end=hist_end, timeout=12)
            if not r_hist.empty:
                _write_cached_series(r_path, r_hist)
        else:
            r_hist = r_cached
        r_tail = recent_real10.dropna() if recent_real10 is not None else pd.Series(dtype="float64")
        r_tail = r_tail[r_tail.index <= asof] if not r_tail.empty else r_tail
        if not r_tail.empty:
            out["real10"] = pd.concat([r_hist[r_hist.index < r_tail.index.min()], r_tail]).groupby(level=0).last().sort_index()
        else:
            r_tail_start = min(hist_end + pd.Timedelta(days=1), r_hist.index.max() - pd.Timedelta(days=7)) if not r_hist.empty else start
            r_tail = fetch_fred_series("DFII10", r_tail_start, api_key, session, end=asof, timeout=12)
            out["real10"] = pd.concat([r_hist, r_tail]).groupby(level=0).last().sort_index()

        # CPIAUCSL
        c_path = cache_dir / f"fred_cpiaucsl_{hist_end.year}.csv"
        c_cached = _read_cached_series(c_path)
        if (
            c_cached is None
            or c_cached.index.min() > pd.Timestamp("2010-02-01")
            or c_cached.index.max() < hist_end - pd.Timedelta(days=60)
        ):
            try:
                c_all = fetch_fred_series("CPIAUCSL", start, api_key, session, end=asof, timeout=12)
                if not c_all.empty:
                    _write_cached_series(c_path, c_all[c_all.index <= hist_end])
                out["cpi"] = c_all
            except (RuntimeError, ValueError) as exc:
                if problems is not None:
                    problems.append(str(exc))
                out["cpi"] = pd.Series(dtype="float64", index=pd.DatetimeIndex([]))
        else:
            try:
                c_tail = fetch_fred_series("CPIAUCSL", hist_end - pd.Timedelta(days=60), api_key, session, end=asof, timeout=12)
                out["cpi"] = pd.concat([c_cached, c_tail]).groupby(level=0).last().sort_index()
            except (RuntimeError, ValueError) as exc:
                if problems is not None:
                    problems.append(str(exc))
                out["cpi"] = c_cached
    return out
