# Market Research — Cross-Asset Data Pipeline & Synthesis Architecture

> **Core design principle:** Code computes every price, return, yield, spread, Z-score, correlation, and regime signal deterministically from primary market feeds. AI agents synthesize the narrative, storyboard, and causal links **only** from that verified facts sheet and primary publisher citations—enforced by automated validation gates and filesystem write locks.

**Live published dashboard:** https://weekly-market-dashboard.vercel.app *(latest edition, weekly desk essays with inline vector diagrams, interactive charts, and per-week YouTube video playlists — stripped of local review controls and experimental forecasts)*

This repository powers a weekly cross-asset market briefing across **6 dedicated desks** (`equities`, `rates`, `credit-vol`, `liquidity`, `gold-metals`, `global-macro`), **companion dual-mode video essays** rendered in Remotion from the exact same pure-SVG scene components embedded in the blog, an optional mid-week trap screen, and an empirically scored forecast calibration ledger.

---

## 1. End-to-End Architecture & Data Lineage

Every weekly report separates **quantitative data ingestion & aggregation** (Python, deterministic math) from **qualitative event synthesis** (AI research agent under hard guardrails):

```mermaid
flowchart LR
    classDef feed fill:#e0e7ff,stroke:#4f46e5,color:#1e1b4b
    classDef quant fill:#d1fae5,stroke:#059669,color:#064e3b
    classDef guard fill:#fef3c7,stroke:#d97706,color:#451a03
    classDef out fill:#f1f5f9,stroke:#475569,color:#0f172a

    subgraph EXT["1. External Data Feeds (Primary & Market APIs)"]
        YF["Yahoo Finance (yfinance)<br/>70 daily series + 10 CBOT ZQ contracts<br/>+ cached 2010+ GC=F / DX-Y.NYB"]:::feed
        FRED["FRED API (St. Louis Fed)<br/>15 daily yields/OAS + 8 macro series<br/>+ 7 liquidity/CPI series (RPONTTLD fallback)"]:::feed
        NYFED["NY Fed Markets API<br/>Daily overnight SRF ($B, unauth.)"]:::feed
        TREAS["U.S. Treasury CSV<br/>Same-day yield curve top-up (10 tenors)"]:::feed
        CFTC["CFTC Socrata API<br/>4 Commitments of Traders contracts"]:::feed
        NEWS["Primary & Tier-1 Web<br/>BLS, BEA, SEC, Fed, Reuters, FT, WSJ"]:::feed
    end

    subgraph QUANT["2. Deterministic Quantitative Engine (src/market_research)"]
        ING["sources.py<br/>Fetch, retry/backoff, Treasury top-up,<br/>NY Fed filter & .cache/liquidity/"]:::quant
        MET["metrics.py<br/>Outer-join align, 6 derived series,<br/>W-FRI resample, Z-scores, SMA/RSI, 8-signal Regime"]:::quant
        ANA["analytics.py<br/>Macro pulse, Fed path, COT pctiles,<br/>52w Diversification, Watch scorecard"]:::quant
        LIQ["liquidity.py<br/>4-signal plumbing, curve regime,<br/>Δ26w + level gold benchmark, INR gold"]:::quant
        FACTS["facts.py (mr facts)<br/>Canonical, citation-ready numeric sheet"]:::quant
    end

    subgraph AI["3. Controlled AI Synthesis & Governance"]
        AGENT["Research Agent (Agy / Claude)<br/>Reads facts sheet + news; writes 4 story files"]:::guard
        LOCK["Guard / mr verify<br/>Snapshots repo; reverts edits outside story files"]:::guard
        CHK["check.py & storymap.py (mr check)<br/>Blocks unresolved redirects, missing |z|>=2 moves,<br/>missing chart backing data, schema errors"]:::guard
    end

    subgraph OUT["4. Outputs & Distribution"]
        DASH["render.py<br/>Interactive HTML (Plotly + Mermaid)<br/>Lazy details for deep plumbing/level charts"]:::out
        LOCAL["mr serve (127.0.0.1:8777)<br/>Token-gated local review"]:::out
        PUB["publish.py (Vercel + SMTP)<br/>Stripped static public site (no local controls)"]:::out
        FC["forecast.py<br/>40 frozen calls scored vs 2008+ baselines"]:::out
    end

    YF --> ING
    FRED --> ING
    NYFED --> ING
    TREAS --> ING
    CFTC --> ING
    ING --> MET --> ANA --> FACTS
    ING --> LIQ --> FACTS
    FACTS --> AGENT
    NEWS --> AGENT
    AGENT --> LOCK --> CHK
    CHK -->|"Pass"| DASH
    CHK -.->|"Fail: max 2 fix rounds"| AGENT
    DASH --> LOCAL
    DASH --> PUB
    FACTS --> FC
```

---

## 2. Data Sources Inventory

All quantitative instruments and parameters are declared in [`config/universe.toml`](config/universe.toml) and ingested by [`src/market_research/sources.py`](src/market_research/sources.py). In total, the pipeline tracks **94 configured market series** (**74** Yahoo Finance + **20** FRED, including Tier-1 volatility surface and credit/rates feeds) and generates **12 derived cross-asset series** (**106 series** in `snapshot.json` / `weekly_closes.csv`), plus **10 CBOT futures contracts**, **8 macro/stress releases**, **13 CFTC positioning contracts**, and **NY Fed secured repo rate percentiles/volume (`SOFR`/`TGCR`)**.

| Source | Endpoint / Interface | Scope & Series Count | Cadence & History Window | Lag Handling & Fallbacks |
| :--- | :--- | :--- | :--- | :--- |
| **Yahoo Finance** | `yfinance.download(..., auto_adjust=True)` | **74 daily price series**: 5 US indices (`^GSPC`, `^NDX`, `^DJI`, `^RUT`, `^VIX`), 5 volatility regime inputs (`^VIX3M`, `^VIX9D`, `^VIX6M`, `^MOVE`, `^VVIX`), 11 SPDR sectors, 13 industry ETFs, 8 global indices, 11 mega-cap tech stocks, 4 precious metals & GLD (5 series), 2 gold miners, 2 industrial metals, 2 pharma, 4 bond ETFs (total return), breadth (`RSP`, `SPY`), DXY, JPY/INR FX, WTI | Daily dividend/split-adjusted closes; **760-day** lookback (~2 years) | Uses `value_on_or_before(asof)` so timezone/holiday close differences never drop a series; prints >3 days old are flagged **stale**, and US equity/ETF lags on an open SPX day emit a warning |
| **CBOT Fed Funds Futures** | Yahoo Finance (`ZQ<M><YY>.CBT`) | **10 monthly contracts** (`0` to `9` months ahead from `asof`) | Daily closes over a **65-day** lookback | Implied policy rate computed as `100.0 - close`; optional add-on (failures emit a snapshot warning instead of crashing) |
| **FRED API** | `api.stlouisfed.org/fred/series/observations` | **20 daily series**: 9 nominal Treasury tenors (`DGS3MO`–`DGS30`), 10Y TIPS real (`DFII10`), 10Y breakeven (`T10YIE`), `5y5y` forward inflation (`T5YIFR`), 10Y term premium (`THREEFYTP10`), `EFFR`, `SOFR`, ICE BofA `IG` (`BAMLC0A0CM`), `BB` (`BAMLH0A1HYBB`), `HY` (`BAMLH0A0HYM2`), `CCC` (`BAMLH0A3HYC`) OAS, broad trade-weighted USD (`DTWEXBGS`) | Business-day observations; **760-day** lookback | Requires free `FRED_API_KEY`; ICE `BAMLH0A*` series carry a rolling 3-year FRED cap (Apr 2026+); `DTWEXBGS` lags ~1 week; exponential-backoff retries on 429/5xx |
| **FRED Macro Pulse** | `api.stlouisfed.org/fred/series/observations` | **8 macro & stress series**: Initial Claims (`ICSA`), Payrolls (`PAYEMS`), Unemployment (`UNRATE`), CPI (`CPIAUCSL`), Core CPI (`CPILFESL`), Core PCE (`PCEPILFE`), Chicago Fed `NFCI`, St. Louis Fed `STLFSI4` | Weekly / monthly releases; **4-year** lookback | Non-daily cadence detected automatically (`median gap > 20 days`); uses latest revised FRED series |
| **U.S. Treasury** | `home.treasury.gov` daily curve CSVs | **10 yield series** (`3 Mo`–`30 Yr` nominal + `10 YR` real) plus derived `be10` (`ust10 - real10`) | Daily curve top-up for dates after FRED's last print up to `asof` | Compensates for FRED's ~1-day H.15 lag; patched prints marked **P** (preliminary). If Treasury.gov returns 404/error, skips gracefully with a warning |
| **CFTC COT** | `publicreporting.cftc.gov/resource/{dataset}.json` | **13 positioning contracts**: managed money (`72hh-3qpy`: gold, silver, copper, WTI); leveraged funds / asset managers (`gpe5-46if`: 2y/10y/30y T-notes, S&P e-mini lev & AM, Nasdaq 100, JPY, DXY, VIX) | Weekly Tuesday positions (released Fridays); **3-year + 2-week** lookback | Per-contract errors isolated into warnings; duplicate dates summed; computes `net = long - short`, `% of OI`, `3y` z-score/pctile, and `Δ4w × Price` quadrant |
| **NY Fed Markets API + FRED Liquidity** | `markets.newyorkfed.org/api/rp/` & `/api/rates/secured/{sofr,tgcr}/search.json` (unauth.) + FRED | **Funding plumbing & balance sheet**: `IORB`, `SOFR` + `p1/p25/p75/p99` dispersion/volume & `TGCR`, `WRESBAL` (`$M` weekly avg), `WALCL`/`WDTGAL`/`WLRRAL` (`$M` H.4.1 Wed levels), `GDP` (`$B` SAAR quarterly), daily overnight SRF accepted (`$B`, AM+PM summed), plus 2010+ `GC=F`, `DX-Y.NYB`, `DFII10`, and `CPIAUCSL` atomically cached under `.cache/liquidity/` | Daily / weekly H.4.1 (Thu 16:30 ET) / quarterly `GDP` / monthly `CPI` | Strict release-lag gates (`H.4.1`, `GDP` ≥125d, `CPI` ≥45d), `allow_redirects=False` + 10 MB body cap, `$0` vs `NaN`, `RPONTTLD` fallback (`$B`), turn-spike tagging, TGCR failure warning isolation |
| **Web Research** | Agent search + [`mr resolve`](src/market_research/cli.py) | Catalysts, central bank actions, SEC filings, BLS/BEA/RBI/Eurostat releases, earnings & consensus calendars | Weekly or mid-week event window | Must cite **>= 10** direct publisher URLs (weekly) or **>= 5** (pulse); `vertexaisearch` grounding redirects must be resolved and are blocked by `mr check` |

---

## 3. Quantitative Aggregation & Signal Engine

The aggregation pipeline turns raw asynchronous time series into standardized cross-asset analytics inside [`metrics.py`](src/market_research/metrics.py) and [`analytics.py`](src/market_research/analytics.py):

```mermaid
flowchart TD
    classDef pipe fill:#e0e7ff,stroke:#4f46e5,color:#1e1b4b
    classDef metric fill:#d1fae5,stroke:#059669,color:#064e3b
    classDef engine fill:#fef3c7,stroke:#d97706,color:#451a03

    RAW["Daily Outer Join (yf_df + fred_df, index <= asof)<br/>85 raw series across 760-day history"]:::pipe
    DER["add_derived() -> 91 total series<br/>gold/silver, copper/gold x1000, GDX/gold x1000,<br/>RSP/SPY x100, 2s10s & 3m10y spreads"]:::pipe
    RES["Weekly Resampling & Point-in-Time Alignment<br/>resample('W-FRI').last() + value_on_or_before()"]:::pipe

    subgraph BASE["Core Instrument Metrics (metrics.py)"]
        CHG["Returns & Changes<br/>1W (7d), 1M, 3M, YTD (prior Dec 31), 1Y<br/>% for prices | bp (diff * 100) for yields/spreads"]:::metric
        Z["52-Week Rolling Z-Score<br/>z = (chg_1w - mean_52w) / std_52w<br/>Flags notable outliers where |z| >= 2.0"]:::metric
        TECH["Technicals & Cross-Asset Stats<br/>50d/200d SMA, 20d 200SMA slope, 14d Wilder RSI<br/>26w return correlation matrix, 52w miner beta"]:::metric
    end

    subgraph L2["Second-Layer Engines (analytics.py & metrics.py)"]
        REG["8-Signal Market Regime [-8 to +8]<br/>Trend, Breadth, VIX, Term Structure, Credit, 2Y Policy<br/>>= +3 Risk-on | <= -3 Risk-off | 52w weekly history"]:::engine
        SETUP["50-Day Setup & Rotation Screen (26 ETFs)<br/>50d range width pctile over 504d + 4w/13w RS vs SPX<br/>Breaking out | Coiled | Basing | Uptrend | Breaking down"]:::engine
        MACRO["Macro, Fed Path & Positioning<br/>Macro level/diff/yoy | ZQ hikes vs EFFR<br/>CFTC net % OI + 3-year rolling percentile"]:::engine
        DIV["Diversification & Watch Scorecard<br/>52w weekly corr vs base | Ann. vol | 2Y max DD<br/>Evaluates prior week's watch.json triggers"]:::engine
    end

    RAW --> DER --> RES
    RES --> CHG & Z & TECH
    CHG & Z & TECH --> REG & SETUP & MACRO & DIV
```

- **Cross-Asset Technical Analytics & Cockpit (`metrics.py`, `analytics.py`, `charts.py`, `dashboard.html.j2`):**
  - **6 additional diagnostic `DERIVED` series** (excluded from `notable`/`surprises`): `2s5s10s` butterfly (`bfly_2s5s10s`), `SOFR − EFFR`, `2Y − EFFR`, `HY / IG` ratio, `CCC − BB` spread, and `Nifty / USD` (`nifty_usd`).
  - **Vol, correlation & breadth engines:** SPX `RV20` / `VRP` (`VIX − RV20`) + `VIX/VIX3M` / `MOVE` / `VVIX` gauges (`vol_panel`), non-overlapping 13w vs prior 52w Fisher-*z* correlation breaks (`corr_breaks` + `corr_regimes` rolling 26w `ρ` & 52w `β(GDX, Gold)`), breadth internals (`% > 50d/200d`, 4w Δ, sector dispersion SD/MAD, avg 13w `ρ`, 52w Hi−Lo), 4-week RRG breadcrumb trails (`rotation_trails`), CFTC `Δ4w OI × Price` quadrant phase (`cot_phase`), Gold `Δ26w` OLS factor attribution waterfall (`gold_waterfall`), **Contradictions** strip, and **WoW State-Change Ledger**.
  - **Visual cockpit & power-user UX:** Hero Thesis + Regime/Liquidity/2s10s cards, Cross-Asset State Matrix (52w pctile bar + 12w sparkline), 3-row synchronized `week_context`, `z_dist` diverging bar chart, 12w `regime_heatmap` cascade, Thread Lifecycle Ribbon, Forecast Accountability Strip, `<abbr>` hover glosses, sortable/filterable tables, `Only changed` / `Active setups` toggles, keyboard nav (`j`/`k`, `1–9`, `[`/`]`), light/dark theme toggle, and print CSS.
  - **Compact JSON & strict register:** `charts.to_json()` strips default `layout.template` and serializes only rendered/`story.used` figures; `storymap.py` supports optional node `mechanism` and edge `polarity`/`weight`/`feedback` fields; prompts (`weekly_refresh.md`, `editor_review.md`, `pulse.md`) and `playbook.md` use concise **technical strategist** register.

### Key Aggregation Mechanics

- **Point-in-time date alignment (`value_on_or_before`):** Global equity markets, bond desks, and futures settle across different time zones and holiday schedules. Rather than forward-filling gaps blindly across holidays, [`metrics.py`](src/market_research/metrics.py) takes the last non-null observation `<= target_date` for `1W` (`asof - 7 days`), `1M`, `3M`, `YTD` (prior Dec 31), and `1Y` lookbacks, and explicitly records `last_date` so lagging series appear in the dashboard's exception notes.
- **Weekly resampling (`W-FRI`):** Daily closes are resampled to Monday–Friday weeks (`last` available print) so `z_1w` compares the current week's change against the preceding **52 weekly moves** (requiring >= 20 valid weeks).
- **8-Signal Rules-Based Market Regime (`regime_signals`):** Each week (and recomputed historically across the prior 52 Fridays for regime flip tracking) scores eight non-optimized rules (`+1` supportive, `0` neutral, `-1` caution), yielding an aggregate score in `[-8, +8]` (`>= +3` **Risk-on**, `<= -3` **Risk-off**, otherwise **Mixed / transitional**):
  1. **Long-term trend:** S&P 500 vs 200-day SMA and 20-day slope of the 200-day SMA.
  2. **Short-term trend:** S&P 500 vs 50-day SMA (`±1%` neutral band).
  3. **Drawdown:** S&P 500 vs 52-week high (`>-5%` supportive, `-5%` to `>-10%` neutral, `<=-10%` caution).
  4. **Breadth:** Share of the **11** S&P 500 sector ETFs trading above their 200-day SMA (`>=70%` supportive, `<40%` caution).
  5. **Volatility:** VIX spot level (`<18` supportive, `18–25` neutral, `>25` caution).
  6. **Volatility term structure:** `VIX / VIX3M` ratio (`<0.90` contango/supportive, `>1.00` backwardation/caution).
  7. **Credit:** 4-week change in ICE BofA US High-Yield OAS (`<-15 bp` supportive, `>+25 bp` caution).
  8. **Monetary policy:** 3-month change in the 2-year Treasury yield (`<-25 bp` supportive, `>+25 bp` caution).
- **50-Day Consolidation & Setup Screen (`setup_metrics` / `classify_setup`):** Screens **26** sector, industry, and gold-miner ETFs by computing their 50-trading-day rolling price range width (`(max - min) / midpoint`), ranking pre-breakout tightness percentile over **504 trading days** (~2 years), measuring 4-week and 13-week relative strength vs the S&P 500 (`Leading`, `Weakening`, `Improving`, `Lagging`, `n/a`), and classifying setups deterministically (`Breaking out`, `Coiled near highs`, `Basing, RS turning up`, `Coiled near lows`, `Breaking down`, `Uptrend`, `No setup`, `n/a`).
- **10-Year Yield Decomposition:** Breaks weekly nominal 10-year yield moves (`DGS10`) into real yield changes (`DFII10`) and breakeven inflation changes (`T10YIE`).

### Liquidity Plumbing & Pre-2022 Gold Macro Benchmark (`liquidity.py`)

Kept strictly separate from the 8-signal Market Regime (`±8`) so historical regime scores remain directly comparable, and presented as educational context (no timing, leverage, or "fair value target" guidance):

- **4-Signal Liquidity & Funding Score (`−4…+4`):** Each signal scores `+1` supportive, `0` neutral, or `−1` caution (`cutoff = max(1, round(n × 2 / 4))` → **Ample / easy**, **Mixed / transitional**, or **Tight / stressed**; `n < 3` renders **Incomplete** rather than `Mixed (0)`):
  1. **`SOFR − IORB` spread (bp):** Exact-date inner join only (no independent `ffill`), scored on trailing 5-day ex-turn median (`≤0 bp` supportive, `0 to +5 bp` neutral, `>+5 bp` caution), displayed alongside the raw latest print.
  2. **SRF usage (`$B`):** NY Fed AM+PM accepted overnight repo ops (`$0B` preserved, never `ffill`), scored on the latest ex-turn day within the trailing 5 sessions (`<$1B` supportive, `$1B–$10B` neutral, `>$10B` caution).
  3. **Reserves / GDP (`%`):** `WRESBAL / (GDP × 10)` (`≥10%` supportive, `8%–10%` neutral, `<8%` caution), showing both series' as-of dates and a coarse illustrative trailing 26-week pace (`< 6 mo`, `6–12 mo`, `> 12 mo`) only when declining above `8%`.
  4. **Fed Net Liquidity (`$T`):** `(WALCL − WDTGAL − WLRRAL) / 1e6` (consistent H.4.1 Wednesday levels, no double-counting of foreign RRP), scored on 13-week change against a dynamic **`±0.5%` of lagged GDP** band (fallback `±$150B`).
  *(Signals 1–2 track overnight repo price/quantity and signals 3–4 track Fed balance-sheet quantity; `NFCI` and `STLFSI4` remain cross-referenced from Macro pulse above.)*
- **Descriptive Curve Regime (`2s10s`, unscored):** Classifies 3-month moves (`±5 bp` flat band) into **Bear flattening**, **Bull flattening**, **Bear steepening**, **Bull steepening**, **Twist flattening** / **Twist steepening** (opposite-sign `2Y` and `10Y` moves), or **Flat / sideways**, with strict **`Inverted · `** precedence whenever `2s10s < 0`.
- **Turn-Spike Calendar:** Tags the **last and first bond business day** of each month, quarter, and year (catching T+1 spillover and bond-desk holidays Columbus/Veterans Day; Dec 31 remains active when Jan 1 falls on Saturday), plus mid-month corporate tax/settlement dates (Mar/Apr/Jun/Sep/Dec 15th shifted to business day).
- **Pre-2022 Gold Macro Benchmark & Gold in INR:** Zero-look-ahead OLS trained exclusively on `2010–2021` CPI-deflated gold (`log(gold_real) ~ 1 + log(DXY) + real10`, with `cpi_ref` aligned to the latest merged row):
  - **Primary visible chart (`gold_fv`):** Stationary **6-month (`Δ26w`)** real-gold change (`merged.asfreq("W-FRI").diff(26)`) vs model, with pure-OOS simple-`%` RMSE gated strictly past `2021-12-31 + 26 weeks`.
  - **Collapsed `<details>` companion (`gold_fv_level` + `gold_dxy`):** CPI-adjusted level benchmark displaying `R²`, lag-1 residual autocorrelation (`ρ₁`), simple-`%` OOS RMSE, structural-break caveat, and an automatic **`out of domain`** badge whenever `real10` falls outside its `2010–2021` training range.
  - **Gold in INR:** `1W` and `YTD` USD vs INR returns compounded via `USD/INR`.
- **Dashboard & Size Hygiene:** Legacy weeks (`2026-W46`–`W51` without new fields) stay cleanly guarded with `{% if %}`; `net_liquidity`, `curve_2s10s`, `gold_fv_level`, and `gold_dxy` render lazily inside closed `<details>` blocks, and `check.py` enforces non-empty backing `dates` for all 7 liquidity/gold `STATIC_CHARTS` (while `facts.py` keeps non-instrument metrics unbracketed so agents never pass invalid keys to `watch.json` / `map.json`).

---

## 4. AI Governance, Validation & Guardrail Loop

To ensure an AI model cannot invent prices, alter aggregation code, or leave unverified citations in stakeholder reports, every run passes through strict structural and security boundaries:

```mermaid
flowchart LR
    classDef data fill:#d1fae5,stroke:#059669,color:#064e3b
    classDef gov fill:#fef3c7,stroke:#d97706,color:#451a03
    classDef pub fill:#e0e7ff,stroke:#4f46e5,color:#1e1b4b

    FACTS["mr facts<br/>Exports immutable numbers & regime flips"]:::data
    PERM["Scoped Agent Runtime<br/>Allowed shell: safe uv run mr subcommands<br/>Denied: .env, privileged mr commands, arbitrary bash"]:::gov
    WRITE["Agent Outputs (4 files + optional notes)<br/>narrative.md, watch.json,<br/>threads.json, map.json"]:::gov
    GUARD["Guard / mr verify<br/>Snapshots code, configs, prompts, data inputs, forecasts<br/>Reverts unauthorized edits & blocks symlinks"]:::gov
    CHECK["check.py & storymap.py (mr check)<br/>- 15 required H2 sections, <= 3,100 words<br/>- >= 10 resolved publisher URLs (0 redirects)<br/>- Covers all |z|>=2 moves, flips, big tech movers<br/>- Validates map.json schema (mr render fills moves)"]:::gov
    RENDER["mr render / mr publish<br/>Sanitized Plotly + Mermaid static HTML<br/>Strips local refresh controls & /api/ tokens"]:::pub

    FACTS --> PERM --> WRITE --> GUARD --> CHECK
    CHECK -->|"0 errors"| RENDER
    CHECK -.->|"Errors found: up to 2 fix rounds"| PERM
```

Key controls in [`jobs.py`](src/market_research/jobs.py), [`check.py`](src/market_research/check.py), [`storymap.py`](src/market_research/storymap.py), [`server.py`](src/market_research/server.py), and [`publish.py`](src/market_research/publish.py):

- **Write-Path Isolation (`Guard` & `mr verify`):** Before a headless agent executes, `Guard` snapshots `src/`, `prompts/`, `config/`, `content/`, `scripts/`, `tests/`, `benchmarks/`, `forecasts/`, `.agents/`, `.claude/`, root files, `snapshot.json`, `weekly_closes.csv`, and `forecast_inputs.json` (preserving permission modes and blocking symlinks). After each agent invocation, any unauthorized edit is reverted and archived to `reports/.jobs/<id>/guard/`. For interactive runs, `mr fetch` / `mr pulse-fetch` save pre-run SHA-256 baselines under `.cache/verify/` so `mr verify` detects edits across both git-tracked and gitignored paths with strict weekly vs pulse mode separation.
- **Deterministic Number Injection (`storymap.py`):** In the causal graph (`map.json`), the agent specifies event nodes (with mandatory ISO dates and publisher URLs), channel nodes, and asset keys; `mr check` validates the schema via `storymap.validate()`, and `mr render` injects the actual 1W/WTD moves from `snapshot.json` into Mermaid source with risk-on/risk-off coloring.
- **Citation & Coverage Auditing (`check.py` & `cli.py`):** Google search grounding redirects (`vertexaisearch.cloud.google.com`) are rejected by `mr check`; agents resolve them solely via `uv run mr resolve`, which reads the HTTP `Location` header for that single host (rejecting dot-segments, userinfo, and private IPs). Every `|z| >= 2` move, regime signal flip, and mega-cap tech move with `|1W| >= 5%` or `|z| >= 1.5` must be discussed.
- **Local Server & Public Bundle Isolation (`server.py` & `publish.py`):** The local dashboard server binds exclusively to `127.0.0.1`, validates `Host` and `Origin` headers to block DNS rebinding/CSRF, and gates `/api/*` endpoints behind a per-process cryptographic token (`secrets.token_urlsafe(24)`). Public deployments via `mr publish` build a stripped static site (`render_public_site`) omitting local controls, mid-week pulses, and job logs, and emit `robots.txt` (`Disallow: /`).

---

## 5. Data Quality Caveats & Known Lags (Risk Disclosure)

Risk and governance reviewers should note the following structural data behaviors built into the system:

1. **FRED H.15 Publication Lag & Treasury.gov Fallback:** FRED typically publishes daily H.15 Treasury yields (`DGS*`, `DFII10`) one business day late. Weekend runs attempt to fill Friday prints from Treasury.gov CSVs and flag patched values with **`P`** (preliminary). If Treasury.gov is unavailable or returns HTTP 404, the pipeline logs a snapshot warning and retains FRED's latest print rather than failing or fabricating numbers.
2. **Continuous Futures Roll Distortions:** Gold (`GC=F`), silver (`SI=F`), platinum (`PL=F`), palladium (`PA=F`), copper (`HG=F`), aluminum (`ALI=F`), and WTI crude (`CL=F`) come from Yahoo Finance continuous front-month contracts; contract roll dates can introduce artificial 1W price jumps unrelated to spot returns.
3. **Macro Series Revisions:** The Macro Pulse uses FRED's latest available series (`ICSA`, `PAYEMS`, `UNRATE`, `CPIAUCSL`, etc.). Backfilling historical weeks will reflect subsequent statistical agency revisions rather than unrevised vintage prints.
4. **CFTC Reporting Cadence:** Commitments of Traders data reflects Tuesday open-interest snapshots released by the CFTC on Friday afternoons; late Friday or holiday schedules naturally show the prior Tuesday's positioning (`last_date` displayed alongside percentiles).
5. **Local-Currency Diversification Calculations:** The 52-week Diversification Lens computes weekly return correlations, annualized volatility, and 2-year maximum drawdowns in each asset's native/quoted currency unless FX-adjusted externally (`USD/INR` is tracked separately for FX impact awareness).
6. **Stale Print Flagging:** Any instrument whose latest observation precedes `asof` by more than `STALE_DAYS = 3` calendar days is flagged `stale` (`S`) in dashboard tables and surfaced in snapshot warnings.
7. **H.4.1 / GDP / CPI Lag Gates & Revised Vintages:** H.4.1 series (`WRESBAL`, `WALCL`, `WDTGAL`, `WLRRAL`) are gated to the latest Wednesday released on/before `asof` (Thu 16:30 ET, shifting past Thursday bond holidays like Thanksgiving/Juneteenth). Quarterly `GDP` is gated `≥125 days` and monthly `CPIAUCSL` `≥45 days` to block unreleased stamps on `--asof` backfills, though historical runs still reflect latest revised FRED vintages rather than ALFRED point-in-time snapshots.
8. **NY Fed SRF Schema Shift & `RPONTTLD` Proxy:** On `2025-12-11`, SRF moved from Multiple Price (`minimumBidRate`) to Full Allotment (`percentOfferingRate`); the parser coalesces both keys inside `details[]`. If the NY Fed API fails or returns empty on a weekday span, fallback `RPONTTLD` (`$B`, `2021-07-28+`) includes small-value exercises and non-SRF repos with no collateral/rate breakdown and is labeled explicitly.
9. **Gold Macro Benchmark Domain & `SOFR` / Turn Nuances:** When `real10` sits outside its `2010–2021` training range, extrapolating the linear log-level fit triggers an `out of domain` warning (making the stationary `Δ26w` view the primary visual). `level_fit.resid_sd_pct` measures autocorrelated multi-year drift, not a statistical z-score. In mid-week pulses, `SOFR`, `IORB`, and `HY OAS` lag T+1 against same-day `GC=F`, `VIX`, and `DXY`. Crisis lending facilities (discount window, BTFP, SRF) sit inside `WALCL`, so stress spikes push Net Liquidity *up*.

---

## 6. Empirical Accountability: Mid-Week Pulse & Forecast Scoring

Beyond weekly reporting, two secondary modules verify thesis durability and model calibration:

- **Mid-Week Pulse ([`pulse.py`](src/market_research/pulse.py)):** Run Monday–Thursday against the latest completed New York close (`16:30 ET`), checking whether last week's thesis is **Holding**, **Bending**, or **Breaking**. Partial-week moves are normalized via random-walk session scaling (`z_wtd = (wtd - mean * f) / (std * sqrt(f))`, where `f = sessions / 5`), and a rules-based trap engine screens for failed 50-day range breakouts/breakdowns, failed 50/200-day moving-average reclaims, RSI extremes (`>=75` / `<=25`), relief rallies below the 50-day SMA, cross-asset non-confirmations (e.g., S&P 500 up while HY OAS widens `>=8 bp`; merged gold vs. real yields / DXY divergence), **cash-crunch selling** (`gold z_wtd <= -1.5` with `>=2` stress confirmations including optional `IORB` + NY Fed `lastTwoWeeks.json` funding stress — historical `--asof` uses `search.json` and `RPONTTLD` fallback — prioritized into `MUST_DISCUSS`), and 3-year CFTC positioning extremes (`>=90th` / `<=10th` percentile). The pulse template also themes secondary `yaxis2` axes properly in dark mode.
- **Experimental Forecasts ([`forecast.py`](src/market_research/forecast.py)):** After the weekly story passes validation, the agent issues **40 structured calls** (**10 assets** × **1W / 1M / 3M / 1Y** = 5, 21, 63, and 252 trading days) with direction, probability (`0.50–0.95`), volatility-scaled magnitude (`small < 0.5σ`, `medium 0.5–1.5σ`, `large >= 1.5σ`), driver tag, and invalidation level.
  - **No Look-Ahead Freezing:** Calls are frozen in `forecasts/<asof>.json` with issue-close prices and refused if issued >3 days after `asof`. Rebuilding a week never overwrites an already-frozen forecast ledger.
  - **Empirical Scoring:** Matured calls are scored via hit rate, **Brier score**, calibration bins, and **skill score** (`1 - Brier / Brier_baseline`) against two strictly out-of-sample expanding baselines computed from 2008+ daily history: the historical **base rate** and a **momentum rule**.

---

## 7. Dual-Mode Video Studio & Desk Storyboard Pipeline (v4.1)

Every weekly desk pairs a **hook-first narrated video essay** (*uncapped length — follows the natural storyline, whether `~2.5 min` for a calm desk or `5–10 min` for a dense week like Equities*) with a **complementary reference web article** — authored from one typed `storyboard.json` (`schema_version: "4.0"`) so video and blog visuals never drift:

- **7 universal pure React+SVG archetypes (`video/src/scenes/`, zero `remotion` imports, `viewBox="0 0 800 450"`, `idPrefix` isolation):**
  1. `hook_title` — `6–10s` sunlit Veo opening (`playbackRate=0.5` loop, question headline only, zero spoiler/chrome)
  2. `flow_waterfall` — additive/subtractive plumbing & attribution bridge (e.g., `WALCL − TGA − ON RRP = Net Liquidity` + other-liabilities wedge)
  3. `corridor_whisker` — floor/ceiling/median ruler with `p1–p99` tails, `IQR` box, and overhang callouts
  4. `annotated_series` — date or tenor time-series with historical turn comparisons, direct labels, and threshold pills
  5. `release_timeline` — staggered past release stamps + deterministic upcoming calendar turns
  6. `threshold_scorecard` — calibrated `≤ 4`-row `Current vs Trigger` table (`● < p60`, `◐ p60–p90`, `▲ > p90` or beyond trigger)
  7. `shift_bars` — horizontal comparison bars or paired dot-arrow regime flips (`≤ 5` pairs)
  *(Plus balanced full-width `EndSlate` holding all release dates, lags, and `Sources` cleanly with zero dashed boxes.)*
- **Single-source SVG export:** `video/scripts/export_blog_svgs.tsx` compiles via already-installed `esbuild` + React `renderToStaticMarkup` (`progress=1`) into standalone inline `<svg>`s (`4–8 KB` each, zero `<style>` / JS / ID collisions), embedded directly in `desk.html.j2` between essay paragraphs.
- **Audio & YouTube publishing:** `gemini-3.8-flash-tts` (`Kore` `en-IN`, `"measured, brisk newsroom pace"` → `~137 WPM` measured, `atempo=1.0`), 4×-oversampled true-peak limiting (`-14.0 LUFS`, `-1.6 dBFS` peak), `faster-whisper` alignment exporting both `words.json` (`display_text`) and `spoken_words.json` (`spoken_text` cues), contact-sheet pre-render QA via `npx remotion still`, and idempotent per-week YouTube playlists (`"All 6 Desks · <WEEK>"`, `4 + 2` same-day upload split across the midnight PT / `16:00 SGT` `10,000`-unit daily quota reset).
- **Zero-API storyboarding gates:** [`prompts/style_guide.md`](prompts/style_guide.md), [`prompts/storyboard_architect.md`](prompts/storyboard_architect.md), and [`prompts/storyboard_critic.md`](prompts/storyboard_critic.md) pair with [`context_pack.py`](src/market_research/video/context_pack.py) and [`storyboard_check.py`](src/market_research/video/storyboard_check.py) (enforcing monotonic cues, unique `idPrefix`, zero spoilers, zero raw JSON paths, and consistent precision).

---

## 8. Repository Map

| Path | Role |
| :--- | :--- |
| [`config/universe.toml`](config/universe.toml) | Instrument universe (94 series), watchlist views, forecast keys, diversification base/candidates, macro specs, 13 CFTC COT specs |
| [`config/refresh.toml`](config/refresh.toml) | Headless refresh settings (`agy` / `claude` model, effort floor, editor pass, forecast toggle) |
| [`content/reader_profile.example.md`](content/reader_profile.example.md) | Template reader profile (copy to gitignored `content/reader_profile.md` to customize narrative focus) |
| [`content/playbook.md`](content/playbook.md) | Educational regime interpretation and deployment framework |
| [`src/market_research/cli.py`](src/market_research/cli.py) | `mr` CLI entrypoint, agent privilege gate (`MR_AGENT_RUN=1`), and safe grounding-redirect resolver (`mr resolve`) |
| [`src/market_research/sources.py`](src/market_research/sources.py) | Data ingestion for Yahoo Finance, CBOT ZQ futures, FRED, Treasury.gov CSVs, and CFTC Socrata API |
| [`src/market_research/metrics.py`](src/market_research/metrics.py) | Daily-to-weekly aggregation, derived series, Z-scores, technicals, 50d setup classification, 8-signal regime engine |
| [`src/market_research/analytics.py`](src/market_research/analytics.py) | Macro pulse transforms, Fed path pricing, COT percentiles, 52w diversification, regime history/flips, watch scorecard |
| [`src/market_research/liquidity.py`](src/market_research/liquidity.py) | Separate 4-signal liquidity & funding engine, `2s10s` curve regime, bond turn-spike calendar, release-lag gates, deflated Pre-2022 Gold Macro Benchmark (`Δ26w` + level), and Gold in INR |
| [`src/market_research/facts.py`](src/market_research/facts.py) | Exports deterministic `mr facts` text sheet for agent grounding |
| [`src/market_research/check.py`](src/market_research/check.py) | Story validator: structural checks, citation verification, coverage rules, readability limits |
| [`src/market_research/score.py`](src/market_research/score.py) | `mr score` quantitative quality-proxy comparison against benchmark stories |
| [`src/market_research/storymap.py`](src/market_research/storymap.py) | Validates `map.json` and compiles Mermaid mind maps and data-annotated causal flowcharts |
| [`src/market_research/charts.py`](src/market_research/charts.py) | Builds interactive Plotly figures (rebased curves, rotation map, correlation heatmap, yield curve, COT) |
| [`src/market_research/render.py`](src/market_research/render.py) & [`templates/`](src/market_research/templates/) | Renders sanitized local dashboards, artifact fragments, archive index, and stripped static public site |
| [`src/market_research/pulse.py`](src/market_research/pulse.py) | Mid-week pulse data fetch, session-scaled Z-scores, trap/divergence screens, validation, and rendering |
| [`src/market_research/forecast.py`](src/market_research/forecast.py) | No-look-ahead 2008+ baselines, forecast freezing, Brier/skill scoring, and scorecard page |
| [`src/market_research/jobs.py`](src/market_research/jobs.py) | Detached job runner, `Guard` snapshot write-lock, and scoped CLI permissions |
| [`src/market_research/publish.py`](src/market_research/publish.py) | Guarded `auto-weekly` orchestrator, Vercel static deployment, and SMTP weekly email summary |
| [`src/market_research/server.py`](src/market_research/server.py) | Localhost-only HTTP server (`127.0.0.1:8777`) with Host/Origin/frame checks and per-process token auth |
| [`src/market_research/launcher.py`](src/market_research/launcher.py) | `mr open` server lifecycle manager (per-port pidfiles, stale-code restart, browser launch) |
| [`src/market_research/verify.py`](src/market_research/verify.py) | `mr verify` git-status and `.cache/` SHA-256 baseline boundary check for interactive runs |
| [`scripts/`](scripts/) & [`.claude/launch.json`](.claude/launch.json) | Desktop/app-grid launcher scripts and `mr-serve` IDE launch configuration |
| [`src/market_research/schematic.py`](src/market_research/schematic.py) | Legacy `plumbing_flow` & `simple_flow` SVG renderer and validator (fallback when no v4 storyboard SVGs exist) |
| [`src/market_research/video/`](src/market_research/video/) | Video pipeline: `config.py`, `context_pack.py`, `script_check.py`, `storyboard_check.py`, `tts.py`, `audio_mix.py`, `align.py` (`spoken_words.json`), `bundle.py`, `assets.py`, `youtube.py` (dedup + weekly playlist), `gcp.py` |
| [`video/`](video/) | Remotion studio (`DeskStoryboard`, `DeskEssay`, `Episode`), 7 pure React+SVG scenes (`src/scenes/`), and `scripts/export_blog_svgs.tsx` (`esbuild` + `renderToStaticMarkup` blog exporter) |
| [`prompts/`](prompts/) & [`.agents/workflows/`](.agents/workflows/) | Canonical prompts (`weekly_refresh.md`, `editor_review.md`, `pulse.md`, `forecast.md`, `desk_narrative.md`, `style_guide.md`, `storyboard_architect.md`, `storyboard_critic.md`) and Antigravity workflows |
| [`tests/`](tests/) | Offline pytest suite (**255 tests**) covering metrics, ingestion, liquidity/SRF/gold benchmark, storyboards, SVG/chart hygiene, validation, pulse traps, forecasting, video pipeline, publishing, and security |

---

## 9. Setup & CLI Reference

### Installation

```bash
uv sync
cp .env.example .env                                   # Set FRED_API_KEY (free from St. Louis Fed)
cp content/reader_profile.example.md content/reader_profile.md  # Optional: customize watchlist focus (gitignored)
./scripts/install-launcher.sh                          # Optional: install desktop/app launcher (Linux)
```

Optional environment variables in [`.env.example`](.env.example):
- **Core data:** `FRED_API_KEY` (required for FRED rates, credit spreads, and macro pulse)
- **Static publishing (`mr publish`):** `VERCEL_TOKEN`, `VERCEL_PROJECT`, `VERCEL_TEAM_ID`
- **Email summary (`mr email` / `--email`):** `SMTP_SERVER`, `SMTP_PORT`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `SENDER_EMAIL`, `RECIPIENT_EMAIL`

### Running & Testing

```bash
# Launch local dashboard (starts 127.0.0.1:8777 if needed and opens latest week) or run server directly
uv run mr open
uv run mr serve --port 8777

# Manual weekly data + facts + validation + render + quality score pipeline (`mr weekly` runs fetch + render)
uv run mr fetch && uv run mr facts
uv run mr check && uv run mr render
uv run mr weekly
uv run mr score

# Interactive workflow helpers (filled prompts, grounding redirect resolution, and boundary verification)
uv run mr prompt weekly
uv run mr resolve https://vertexaisearch.cloud.google.com/grounding-api-redirect/...
uv run mr verify

# Mid-week pulse (Mon–Thu NY close)
uv run mr pulse-fetch --asof 2026-11-25
uv run mr pulse-facts --asof 2026-11-25
uv run mr pulse-check --asof 2026-11-25 && uv run mr pulse-render --asof 2026-11-25

# Experimental forecasts (fetch inputs, validate draft, freeze ledger, score matured calls)
uv run mr forecast-fetch && uv run mr forecast-facts
uv run mr forecast-check && uv run mr forecast-issue && uv run mr forecast-score

# Build & deploy stripped public static bundle to Vercel, send email summary, or run full headless Saturday flow
uv run mr publish
uv run mr publish --email
uv run mr email
uv run mr auto-weekly

# Desk video & dual-mode storyboard pipeline (v4.1)
uv run mr video-context --desk liquidity --asof 2026-12-25
uv run mr video-check --desk liquidity --asof 2026-12-25
uv run mr video-build --desk liquidity --asof 2026-12-25          # add --audio-only or --skip-tts as needed
uv run mr video-publish --desk liquidity --asof 2026-12-25 --privacy public --approve --skip-deploy
uv run mr video-weekly-playlist --asof 2026-12-25 --approve       # syncs "All 6 Desks · <WEEK>" playlist

# Export standalone inline blog SVGs from a desk's storyboard.json
(cd video && ./node_modules/.bin/esbuild scripts/export_blog_svgs.tsx --bundle --platform=node --format=cjs --outfile=/tmp/export_blog_svgs.cjs \
  && node /tmp/export_blog_svgs.cjs ../reports/2026-W52/video/desks/liquidity/storyboard.json ../reports/2026-W52/video/desks/liquidity/svgs)

# Run full offline test suite
uv run pytest
```

See [`CLAUDE.md`](CLAUDE.md) for the detailed operational runbook.
