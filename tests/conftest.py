"""Synthetic sample week & benchmark fixtures for tests (independent of local reports/)."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from market_research import metrics, render, sources

ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = ROOT / "src" / "market_research" / "templates"
PLAYBOOK = ROOT / "content" / "playbook.md"

FIXTURE_UNIVERSE_TOML = """
[groups]
order = ["equities_us", "sectors", "equities_global", "megacap_tech", "industries", "precious", "gold_miners", "industrial", "rates", "credit", "bond_etfs", "context", "pharma", "breadth", "regime_inputs"]

[groups.labels]
equities_us = "US equities"
sectors = "S&P 500 sectors"
equities_global = "Global equities"
precious = "Gold & precious metals"
industrial = "Industrial metals"
rates = "US Treasury yields"
credit = "Credit spreads"
bond_etfs = "Bond ETFs (total return)"
context = "Dollar, FX & oil"
megacap_tech = "Top tech stocks"
industries = "Industry ETFs"
gold_miners = "Gold miners"
regime_inputs = "Regime inputs"
pharma = "Pharma"
breadth = "Breadth inputs"

[[instrument]]
key = "spx"
label = "S&P 500"
symbol = "^GSPC"
source = "yf"
group = "equities_us"
unit = "price"

[[instrument]]
key = "ndx"
label = "Nasdaq 100"
symbol = "^NDX"
source = "yf"
group = "equities_us"
unit = "price"

[[instrument]]
key = "dji"
label = "Dow Jones"
symbol = "^DJI"
source = "yf"
group = "equities_us"
unit = "price"

[[instrument]]
key = "rut"
label = "Russell 2000"
symbol = "^RUT"
source = "yf"
group = "equities_us"
unit = "price"

[[instrument]]
key = "vix"
label = "VIX"
symbol = "^VIX"
source = "yf"
group = "equities_us"
unit = "price"

[[instrument]]
key = "vix3m"
label = "VIX 3-month"
symbol = "^VIX3M"
source = "yf"
group = "regime_inputs"
unit = "price"

[[instrument]]
key = "xlk"
label = "Technology (XLK)"
symbol = "XLK"
source = "yf"
group = "sectors"
unit = "price"

[[instrument]]
key = "xlc"
label = "Communication (XLC)"
symbol = "XLC"
source = "yf"
group = "sectors"
unit = "price"

[[instrument]]
key = "xly"
label = "Cons. discretionary (XLY)"
symbol = "XLY"
source = "yf"
group = "sectors"
unit = "price"

[[instrument]]
key = "xlf"
label = "Financials (XLF)"
symbol = "XLF"
source = "yf"
group = "sectors"
unit = "price"

[[instrument]]
key = "xli"
label = "Industrials (XLI)"
symbol = "XLI"
source = "yf"
group = "sectors"
unit = "price"

[[instrument]]
key = "xlv"
label = "Health care (XLV)"
symbol = "XLV"
source = "yf"
group = "sectors"
unit = "price"

[[instrument]]
key = "xlp"
label = "Cons. staples (XLP)"
symbol = "XLP"
source = "yf"
group = "sectors"
unit = "price"

[[instrument]]
key = "xle"
label = "Energy (XLE)"
symbol = "XLE"
source = "yf"
group = "sectors"
unit = "price"

[[instrument]]
key = "xlb"
label = "Materials (XLB)"
symbol = "XLB"
source = "yf"
group = "sectors"
unit = "price"

[[instrument]]
key = "xlu"
label = "Utilities (XLU)"
symbol = "XLU"
source = "yf"
group = "sectors"
unit = "price"

[[instrument]]
key = "xlre"
label = "Real estate (XLRE)"
symbol = "XLRE"
source = "yf"
group = "sectors"
unit = "price"

[[instrument]]
key = "smh"
label = "Semiconductors (SMH)"
symbol = "SMH"
source = "yf"
group = "industries"
unit = "price"

[[instrument]]
key = "pave"
label = "Infrastructure (PAVE)"
symbol = "PAVE"
source = "yf"
group = "industries"
unit = "price"

[[instrument]]
key = "sx5e"
label = "Euro Stoxx 50"
symbol = "^STOXX50E"
source = "yf"
group = "equities_global"
unit = "price"

[[instrument]]
key = "n225"
label = "Nikkei 225"
symbol = "^N225"
source = "yf"
group = "equities_global"
unit = "price"

[[instrument]]
key = "nifty"
label = "Nifty 50"
symbol = "^NSEI"
source = "yf"
group = "equities_global"
unit = "price"

[[instrument]]
key = "kospi"
label = "KOSPI"
symbol = "^KS11"
source = "yf"
group = "equities_global"
unit = "price"

[[instrument]]
key = "hsi"
label = "Hang Seng"
symbol = "^HSI"
source = "yf"
group = "equities_global"
unit = "price"

[[instrument]]
key = "eem"
label = "Emerging mkts (EEM)"
symbol = "EEM"
source = "yf"
group = "equities_global"
unit = "price"

[[instrument]]
key = "gold"
label = "Gold ($/oz, front fut.)"
symbol = "GC=F"
source = "yf"
group = "precious"
unit = "price"

[[instrument]]
key = "silver"
label = "Silver ($/oz, front fut.)"
symbol = "SI=F"
source = "yf"
group = "precious"
unit = "price"

[[instrument]]
key = "gld"
label = "Gold ETF (GLD)"
symbol = "GLD"
source = "yf"
group = "precious"
unit = "price"

[[instrument]]
key = "copper"
label = "Copper ($/lb, COMEX fut.)"
symbol = "HG=F"
source = "yf"
group = "industrial"
unit = "price"

[[instrument]]
key = "gdx"
label = "Gold miners (GDX)"
symbol = "GDX"
source = "yf"
group = "gold_miners"
unit = "price"

[[instrument]]
key = "gdxj"
label = "Junior gold miners (GDXJ)"
symbol = "GDXJ"
source = "yf"
group = "gold_miners"
unit = "price"

[[instrument]]
key = "ust3m"
label = "3-month"
symbol = "DGS3MO"
source = "fred"
group = "rates"
unit = "yield"
tenor = 0.25

[[instrument]]
key = "ust2"
label = "2-year"
symbol = "DGS2"
source = "fred"
group = "rates"
unit = "yield"
tenor = 2

[[instrument]]
key = "ust10"
label = "10-year"
symbol = "DGS10"
source = "fred"
group = "rates"
unit = "yield"
tenor = 10

[[instrument]]
key = "ust30"
label = "30-year"
symbol = "DGS30"
source = "fred"
group = "rates"
unit = "yield"
tenor = 30

[[instrument]]
key = "real10"
label = "10-year real (TIPS)"
symbol = "DFII10"
source = "fred"
group = "rates"
unit = "yield"

[[instrument]]
key = "be10"
label = "10-year breakeven"
symbol = "T10YIE"
source = "fred"
group = "rates"
unit = "yield"

[[instrument]]
key = "effr"
label = "Effective fed funds"
symbol = "EFFR"
source = "fred"
group = "rates"
unit = "yield"

[[instrument]]
key = "ig_oas"
label = "US IG corporate OAS"
symbol = "BAMLC0A0CM"
source = "fred"
group = "credit"
unit = "spread"

[[instrument]]
key = "hy_oas"
label = "US high-yield OAS"
symbol = "BAMLH0A0HYM2"
source = "fred"
group = "credit"
unit = "spread"

[[instrument]]
key = "ief"
label = "7-10y Treasuries (IEF)"
symbol = "IEF"
source = "yf"
group = "bond_etfs"
unit = "price"

[[instrument]]
key = "hyg"
label = "High yield (HYG)"
symbol = "HYG"
source = "yf"
group = "bond_etfs"
unit = "price"

[[instrument]]
key = "dxy"
label = "US Dollar Index (DXY)"
symbol = "DX-Y.NYB"
source = "yf"
group = "context"
unit = "price"

[[instrument]]
key = "wti"
label = "WTI crude ($/bbl, front fut.)"
symbol = "CL=F"
source = "yf"
group = "context"
unit = "price"

[[instrument]]
key = "usdinr"
label = "USD/INR"
symbol = "INR=X"
source = "yf"
group = "context"
unit = "price"

[[instrument]]
key = "aapl"
label = "Apple (AAPL)"
symbol = "AAPL"
source = "yf"
group = "megacap_tech"
unit = "price"

[[instrument]]
key = "msft"
label = "Microsoft (MSFT)"
symbol = "MSFT"
source = "yf"
group = "megacap_tech"
unit = "price"

[[instrument]]
key = "nvda"
label = "Nvidia (NVDA)"
symbol = "NVDA"
source = "yf"
group = "megacap_tech"
unit = "price"

[[instrument]]
key = "googl"
label = "Alphabet (GOOGL)"
symbol = "GOOGL"
source = "yf"
group = "megacap_tech"
unit = "price"

[[instrument]]
key = "amzn"
label = "Amazon (AMZN)"
symbol = "AMZN"
source = "yf"
group = "megacap_tech"
unit = "price"

[[instrument]]
key = "meta"
label = "Meta (META)"
symbol = "META"
source = "yf"
group = "megacap_tech"
unit = "price"

[[instrument]]
key = "orcl"
label = "Oracle (ORCL)"
symbol = "ORCL"
source = "yf"
group = "megacap_tech"
unit = "price"

[[instrument]]
key = "lly"
label = "Eli Lilly (LLY)"
symbol = "LLY"
source = "yf"
group = "pharma"
unit = "price"

[[instrument]]
key = "nvo"
label = "Novo Nordisk ADR (NVO)"
symbol = "NVO"
source = "yf"
group = "pharma"
unit = "price"

[[instrument]]
key = "rsp"
label = "S&P 500 equal-weight (RSP)"
symbol = "RSP"
source = "yf"
group = "breadth"
unit = "price"

[[instrument]]
key = "spy"
label = "S&P 500 ETF (SPY)"
symbol = "SPY"
source = "yf"
group = "breadth"
unit = "price"

[watchlist]
featured = ["gold", "gdx", "spx", "nifty", "googl"]
rows = ["gold", "gld", "gdx", "spx", "nifty", "usdinr", "nvda", "msft", "aapl", "googl", "amzn", "meta", "orcl", "lly", "nvo"]

[forecast]
keys = ["spx", "ust10"]

[diversification]
base = ["spx", "nifty", "gold"]
candidates = ["spx", "nifty", "gold", "sx5e", "n225", "kospi", "hsi", "eem", "rut", "ief", "gdx"]
"""


def _build_synthetic_daily(instruments: list[sources.Instrument], asof: pd.Timestamp) -> pd.DataFrame:
    idx = pd.bdate_range(end=asof, periods=540)
    rng = np.random.default_rng(42)
    data: dict[str, np.ndarray] = {}
    base_levels = {
        "spx": 5000.0, "ndx": 18000.0, "dji": 40000.0, "rut": 2100.0, "vix": 16.0, "vix3m": 18.5,
        "gold": 2500.0, "silver": 30.0, "copper": 4.2, "nifty": 24000.0, "usdinr": 84.0,
        "googl": 180.0, "nvda": 120.0, "orcl": 150.0, "gdx": 40.0, "gld": 230.0,
    }
    for inst in instruments:
        n = len(idx)
        if inst.unit == "price":
            start = base_levels.get(inst.key, 100.0)
            rets = rng.normal(0.0003, 0.006, n)
            series = start * np.exp(np.cumsum(rets))
            if inst.key == "nvda":
                # Guarantee nvda triggers the >=5% big-mover check in Top tech stocks.
                series[-5:] = series[-6] * np.array([1.01, 1.02, 1.04, 1.06, 1.085])
            elif inst.key == "vix":
                series = np.clip(16.0 + np.sin(np.arange(n) / 15.0) * 3.0, 12.0, 28.0)
            elif inst.key == "vix3m":
                series = np.clip(18.5 + np.sin(np.arange(n) / 18.0) * 2.0, 14.0, 27.0)
            data[inst.key] = series
        elif inst.unit == "yield":
            base = 2.0 if inst.key == "real10" else 2.2 if inst.key == "be10" else 4.2
            data[inst.key] = base + np.cumsum(rng.normal(0.0, 0.015, n)) * 0.2
        else:  # spread in percentage points
            base = 1.05 if inst.key == "ig_oas" else 3.50
            data[inst.key] = np.clip(base + np.cumsum(rng.normal(0.0, 0.01, n)) * 0.3, 0.5, 6.0)
    if "ust10" in data and "real10" in data:
        data["be10"] = np.round(data["ust10"] - data["real10"], 4)
    return pd.DataFrame(data, index=idx)


def _sample_narrative(snap: dict) -> str:
    by_key = {r["key"]: r for r in snap["instruments"]}
    spx = by_key["spx"]
    nvda = by_key["nvda"]
    googl = by_key["googl"]
    gold = by_key["gold"]
    gdx = by_key["gdx"]
    nifty = by_key["nifty"]
    ust10 = by_key["ust10"]
    ust2 = by_key["ust2"]
    hy = by_key["hy_oas"]

    notable_keys = [
        k for k in dict.fromkeys(snap.get("notable", []) + snap.get("surprises", []))
        if k in by_key and by_key[k]["group"] not in ("sectors", "industries", "regime_inputs", "breadth")
    ]
    notable_names = ", ".join(by_key[k]["label"].split(" (")[0] for k in notable_keys) or "S&P 500"
    big_tech = [
        r["label"].split(" (")[0]
        for r in snap["instruments"]
        if r["group"] == "megacap_tech" and r.get("chg_1w") is not None
        and (abs(r["chg_1w"]) >= 5 or abs(r.get("z_1w") or 0) >= 1.5)
    ]
    flip_names = ", ".join(f["name"] for f in snap.get("regime_flips", [])) or "Short-term trend"

    filler = (
        "Cross-asset dispersion remained orderly across global fixed income, equity benchmarks, and commodity curves "
        "as market participants digested central-bank policy commentary alongside quarterly corporate disclosures. "
        "Systematic trend followers balanced moderate Treasury duration supply against steady corporate cash-flow margins "
        "while volatility gauges stayed contained relative to prior stress windows. "
    )

    return f"""## Thesis

Equities advanced on semiconductor strength (**{spx['chg_1w']:+.2f}%** on the S&P 500) while firm Treasury yields kept cross-asset positioning disciplined.

## Week in brief

- **Semiconductor leadership.** Nvidia (**{nvda['chg_1w']:+.2f}%**) led mega-cap technology higher after updating data-center demand expectations ([Reuters](https://example.org/site1/chips)).
- **Rates hold steady.** The 2-year Treasury yield finished near **{ust2['last']:.2f}%** as policy pricing remained anchored ahead of next week's inflation data ([Bloomberg](https://example.org/site2/rates)).
- **Metals and breadth.** Gold (**{gold['chg_1w']:+.2f}%**) and miners balanced firmer real yields with steady central-bank accumulation ([FT](https://example.org/site3/gold)).

## Timeline

- **2026-11-23** — Chip guidance lift: Nvidia outlined stronger accelerator shipment visibility ([SEC](https://example.org/site4/nvda)).
- **2026-11-24** — Policy minutes published: Federal Reserve officials emphasized data dependence on services inflation ([Federal Reserve](https://example.org/site5/fomc)).
- **2026-11-25** — Core PCE release: Monthly inflation matched consensus at 2.8% year-over-year ([BEA](https://example.org/site6/pce)).
- **2026-11-27** — Metals rebound: Precious and industrial metals closed firmer in holiday-shortened trading ([WSJ](https://example.org/site7/metals)).

## Transmission

- Chip demand guidance raised → Nvidia **{nvda['chg_1w']:+.2f}%** → S&P 500 **{spx['chg_1w']:+.2f}%** → broader technology participation
- Core PCE release → policy path steady → 10-year yield **{ust10['last']:.2f}%** → balanced cross-asset risk appetite

## Your watchlist

- **Gold and GLD:** Gold moved **{gold['chg_1w']:+.2f}%** alongside GLD as real yields stayed anchored ([Kitco](https://example.org/site8/bullion)). **Read.** Consolidating near moving averages while awaiting the next policy catalyst.
- **GDX:** Gold miners moved **{gdx['chg_1w']:+.2f}%**, tracking bullion volatility with operating leverage. **Read.** Relative strength remains tied to spot gold stability.
- **S&P 500:** Finished **{spx['chg_1w']:+.2f}%** ({spx['vs_200d']:+.1f}% vs 200-day, RSI {spx['rsi14']:.0f}), with last week's watch levels framing near-term support. **Read.** Trend participation holds above key averages.
- **Nifty 50:** Moved **{nifty['chg_1w']:+.2f}%** while USD/INR remained orderly on balanced domestic flows ([Economic Times](https://example.org/site9/nifty)). **Read.** Local breadth buffers external rate volatility.
- **Alphabet:** Gained **{googl['chg_1w']:+.2f}%** on cloud-infrastructure demand commentary ([CNBC](https://example.org/site10/googl)). **Read.** Institutional flows remain focused on capex efficiency.
- **Eli Lilly / Novo Nordisk:** Eli Lilly and Novo Nordisk traded steadily on GLP-1 manufacturing updates ([BioSpace](https://example.org/site11/pharma)). **Read.** Healthcare leadership provides defensive ballast.

## Diversification lens

- **KOSPI volatility profile:** KOSPI warrants close attention because higher annualized volatility and sharper two-year drawdowns can raise portfolio risk even when equity correlations appear moderate ([Nikkei](https://example.org/site12/kospi)).
- **Cross-asset correlations:** Nifty 50 and gold continue to exhibit lower weekly correlation to US large-cap equities than developed European benchmarks. **Read.** Diversifying across independent macro drivers remains preferable to adding correlated equity beta.

## Macro & the Fed

{{{{chart:fed_path}}}}

- **Policy and data:** Initial jobless claims stayed subdued alongside balanced inflation readings, keeping the futures-implied Fed path stable ([BLS](https://example.org/site13/jobs)).
- **Credit spreads:** US high-yield OAS closed near **{hy['last']*100:.0f} bp** with orderly investment-grade issuance. **Read.** Credit markets are not pricing acute funding stress.

## Regime: what changed

{{{{chart:regime_history}}}}

- **Regime gauge:** The rules-based score tracks trend, breadth, volatility, credit, and policy signals; shifts around {flip_names} remain the primary barometer. **Read.** Confirmation across breadth and credit governs durability.

## Equities

- **Global breadth:** Notable movers this week included {notable_names}, while equal-weight vs cap-weight S&P 500 breadth stayed constructive ([AP](https://example.org/site14/equities)). **Read.** Broad participation lowers single-stock concentration risk.

## Top tech stocks

- **Nvidia ({nvda['chg_1w']:+.2f}%):** Led semiconductor momentum after detailing stronger multi-quarter accelerator demand ({', '.join(big_tech) or 'Nvidia'}).
- **Alphabet ({googl['chg_1w']:+.2f}%):** Tracked cloud-compute sentiment higher.
- **Others:** Remaining mega-cap software and hardware names traded within normal weekly bands. **Read.** Hardware leadership outpaced software.

## Sectors at an inflection

- **Rotation and setups:** Cyclicals and technology ETFs tested upper consolidation ranges while defensive utilities held steady. **Read.** Watch 50-day range breakouts for sector follow-through.

## Gold, miners & metals

- **Bullion and industrial metals:** Gold, silver, copper, and miners reflected steady physical and industrial demand alongside CFTC managed-money positioning. **Read.** Real-yield direction remains the primary driver.

## Deep dive: Sample credit and rates transmission

{filler}{filler}{filler}{filler}{filler}{filler}{filler}

{{{{chart:credit}}}}

{filler}{filler}{filler}Additional evidence from primary macro releases ([FRED](https://example.org/site15/fred)) and market structure updates ([Treasury](https://example.org/site16/treasury)) shows that steady corporate spreads allow equity multiples to absorb gradual rate repricing. **Read.** Monitoring credit spreads alongside 10-year real yields provides an early warning for regime shifts.

## Next week

- **Wed 2026-12-02:** Manufacturing survey and Treasury supply calendar.
- **If** core inflation prints above expectations **→** front-end yields test higher resistance; **watch** whether high-yield spreads widen above **380 bp**.
- **If** growth surveys remain firm with calm spreads **→** equity breadth expands; **watch** whether the S&P 500 holds above its 200-day average.

## Sources

Quantitative series come from Yahoo Finance, FRED, U.S. Treasury daily curves, CBOT fed funds futures, and CFTC Commitments of Traders; synthetic sample story links above illustrate publisher citation validation.
"""


def _sample_watch(snap: dict) -> dict:
    by_key = {r["key"]: r for r in snap["instruments"]}
    return {
        "week": "2026-W48",
        "items": [
            {"label": "S&P 500 holds support", "key": "spx", "op": "close_above",
             "level": round(by_key["spx"]["last"] * 0.98, 2), "why": "Trend support."},
            {"label": "10y yield below ceiling", "key": "ust10", "op": "close_below",
             "level": round(by_key["ust10"]["last"] + 0.25, 2), "why": "Rate stability."},
            {"label": "HY OAS below 380 bp", "key": "hy_oas", "op": "close_below",
             "level": 380, "why": "Credit confirmation."},
            {"label": "Gold holds support", "key": "gold", "op": "close_above",
             "level": round(by_key["gold"]["last"] * 0.97, 2), "why": "Metal trend."},
            {"label": "Alphabet holds support", "key": "googl", "op": "trade_above",
             "level": round(by_key["googl"]["last"] * 0.96, 2), "why": "Tech leadership."},
        ],
    }


def _sample_threads() -> dict:
    return {
        "week": "2026-W48",
        "threads": [
            {
                "id": "fed-policy-path",
                "title": "Fed policy path",
                "status": "building",
                "since": "2026-10-01",
                "updates": [{"week": "2026-W48", "status": "building", "text": "Front-end rates held steady into inflation data."}],
            },
            {
                "id": "ai-capex-cycle",
                "title": "AI infrastructure cycle",
                "status": "stable",
                "since": "2026-10-15",
                "updates": [{"week": "2026-W48", "status": "stable", "text": "Semiconductor demand updates supported mega-cap dispersion."}],
            },
            {
                "id": "gold-real-rates",
                "title": "Gold vs real yields",
                "status": "stable",
                "since": "2026-11-01",
                "updates": [{"week": "2026-W48", "status": "stable", "text": "Bullion consolidated alongside anchored TIPS yields."}],
            },
        ],
    }


def _sample_map() -> dict:
    return {
        "mindmap": {
            "center": "Sample rally meets firm rates",
            "branches": [
                {"label": "Fed and rates", "items": ["Core PCE matches consensus", "Front-end yields stay firm"]},
                {"label": "Equities and tech", "items": ["Semiconductors lead weekly gains", "Breadth stays constructive"]},
                {"label": "Metals and credit", "items": ["Gold consolidates near averages", "Credit spreads stay orderly"]},
                {"label": "Your holdings", "items": ["S&P 500 advances on tech", "Gold and Alphabet hold ground"]},
            ],
        },
        "causal": {
            "nodes": [
                {"id": "pce", "type": "event", "label": "Core PCE 2.8%", "date": "2026-11-25", "source": "https://example.org/bea/pce"},
                {"id": "fomc", "type": "event", "label": "FOMC minutes released", "date": "2026-11-24", "source": "https://example.org/fed/minutes"},
                {"id": "nvda_news", "type": "event", "label": "Chip demand guidance raised", "date": "2026-11-23", "source": "https://example.org/sec/nvda"},
                {"id": "hikes", "type": "channel", "label": "Rate expectations firm"},
                {"id": "tech_bid", "type": "channel", "label": "Semis lift equity bid"},
                {"id": "spx", "type": "asset", "key": "spx", "label": "S&P 500"},
                {"id": "gold", "type": "asset", "key": "gold", "label": "Gold"},
                {"id": "googl", "type": "asset", "key": "googl", "label": "Alphabet"},
                {"id": "ust10", "type": "asset", "key": "ust10", "label": "10y Treasury"},
            ],
            "edges": [
                {"from": "pce", "to": "hikes", "label": "sticky inflation"},
                {"from": "fomc", "to": "hikes"},
                {"from": "hikes", "to": "ust10"},
                {"from": "hikes", "to": "gold"},
                {"from": "nvda_news", "to": "tech_bid"},
                {"from": "tech_bid", "to": "spx"},
                {"from": "tech_bid", "to": "googl"},
            ],
        },
    }


@pytest.fixture(scope="session")
def sample_dirs(tmp_path_factory) -> tuple[Path, Path]:
    """Create self-contained synthetic 2026-W48 week and benchmark directories."""
    base = tmp_path_factory.mktemp("synthetic_market")
    w48 = base / "reports" / "2026-W48"
    bench = base / "benchmarks" / "2026-W48-opus"
    w48.mkdir(parents=True)
    bench.mkdir(parents=True)

    universe_path = base / "universe.toml"
    universe_path.write_text(FIXTURE_UNIVERSE_TOML, encoding="utf-8")
    cfg = sources.load_config(universe_path)
    instruments, groups = sources.load_universe(universe_path)
    asof = pd.Timestamp("2026-11-27")
    daily = _build_synthetic_daily(instruments, asof)
    snap, weekly = metrics.build_snapshot(daily, instruments, groups, asof, cfg=cfg)

    snap["macro"] = [{
        "key": "claims", "label": "Initial jobless claims (k)", "digits": 0,
        "last": 205.0, "prev": 210.0, "chg": -5.0, "avg_12": 208.0, "period": "w/e Nov 21",
        "date": "2026-11-21",
        "series": {"dates": ["2026-11-14", "2026-11-21"], "values": [210.0, 205.0]},
    }]
    snap["fed_path"] = {
        "months": ["2026-12", "2027-03"],
        "labels": ["Dec 26", "Mar 27"],
        "series": {"now": [4.0, 4.15], "1W ago": [3.95, 4.10], "4W ago": [3.90, 4.00]},
        "effr": 3.875,
        "hikes_priced": [0.5, 1.1],
        "chg_1w_bp": [5.0, 5.0],
    }
    snap["positioning"] = [{
        "key": "gold_mm", "label": "Gold: managed money net", "date": "2026-11-17",
        "net": 95000.0, "net_pct_oi": 24.5, "chg_1w_pct_oi": -1.2, "pctile_3y": 35.0,
        "series": {"dates": ["2026-11-10", "2026-11-17"], "values": [25.7, 24.5]},
    }]
    snap["watch_scorecard"] = {"week": "2026-W47", "items": []}
    snap = metrics.to_jsonable(snap)

    weekly.round(4).to_csv(w48 / "weekly_closes.csv", index_label="week_ending")
    (w48 / "snapshot.json").write_text(json.dumps(snap, indent=1))

    story_files = {
        "narrative.md": _sample_narrative(snap),
        "watch.json": json.dumps(_sample_watch(snap), indent=1),
        "threads.json": json.dumps(_sample_threads(), indent=1),
        "map.json": json.dumps(_sample_map(), indent=1),
    }
    for name, content in story_files.items():
        (w48 / name).write_text(content)
        (bench / name).write_text(content)

    render.render_week(w48, TEMPLATES, PLAYBOOK)
    return w48, bench


@pytest.fixture(scope="session")
def sample_w48(sample_dirs) -> Path:
    return sample_dirs[0]


@pytest.fixture(scope="session")
def sample_bench(sample_dirs) -> Path:
    return sample_dirs[1]
