# Macro Research Hub — House Style Guide (`style_guide.md` — v4.1)

Shared editorial contract for **all 6 weekly macro desks** (`equities`, `rates`, `credit-vol`, `liquidity`, `gold-metals`, `global-macro`). Keep writing lean, concrete, mechanics-first, and human.

---

## 1. Protect List (Never Flatten These)

Inspired by `anti-slop`'s protect-list seam: when pruning or polishing, **preserve** these qualities — never sanitize them into bland corporate mush:
1. **Specific tension & causal verbs:** *"Repo tails pulled apart"*, *"rolled off"*, *"drains"*, *"clears"*, *"breached"*.
2. **Proportional honesty caveats (spoken once, plainly):**
   - Reporting offsets (`<date>` repo vs `<date+1>` SRF quote) and market segmentation (non-dealers lack SRF access; minimum-bid stigma).
   - Historical vs routine context (`15 bp` sits below recent 30d highs like `28 bp` and prior year-end SRF peaks like `$74.6B`).
   - Data lags (`Q3 2026 GDP` — never say `"2026-07-01 stamp"`).
   - Non-forecast arithmetic (`"illustrative, not a forecast"`, stated **once** — never repeated 3×!).
3. **Falsifiable numeric triggers** bound strictly to `snapshot.json` macro/index/spread thresholds.
4. **Natural spoken rhythm:** short punchy sentences mixed with measured 16–22 word explanations; contractions are fine in spoken audio when natural.

---

## 2. Single Precision Table (Thumbnail · Video · Storyboard · Blog)

Use **one** display format everywhere so `video_thumb.jpg`, `storyboard.json`, Remotion scenes, and `{desk}.html` never disagree:

| Metric Type | Display Format | Spoken Format (Ear) | Avoid |
|---|---|---|---|
| Integer-bp spreads / dispersion (`SOFR−IORB`, `p99−p1`, `IQR`, `2s10s`, `OAS`) | **`15 bp`**, **`+4 bp`**, **`+2 bp`**, **`8 bp`** | `"fifteen basis points"`, `"four basis points"` | Mixing `15.0 bp` on thumb and `15 bp` on card |
| Policy / Treasury / SOFR rates | **`4.19%`**, **`4.15%`**, **`4.25%`**, **`4.27%`** | `"four point one nine percent"` | Dropping trailing zero (`4.2%`) on bp-quoted rates |
| Ratios (`Reserves/GDP`, returns) | **`9.06%`** (`0.01%` precision when level matters) | `"just over nine percent"` or `"nine point zero six percent"` | Trailing raw `9.0593%` |
| Dollar billions (`SRF`, `TGA`, `ON RRP`, `Net Liq` deltas) | **`$0`**, **`$1.0B`**, **`$74.6B`**, **`$924B`**, **`−$104B`**, **`+$55B`** | `"zero dollars"`, `"one billion dollars"`, `"seventy-five billion"` *(or exact `"seventy-four point six billion"`)* | Robotic **`$0.00B`** in prose; `$3.241B` typo for **`$3.24T`**! |
| Dollar trillions (`WALCL`, `Net Liq`, `Reserves`, `SOFR vol`) | **`$6.75T`**, **`$5.49T`**, **`$3.00T`**, **`$2.49T`**, **`$3.24T`** | `"six point seven five trillion"`, `"two point five trillion"` | Reciting 4 trillion-dollar numbers in one breath |
| Percentiles | **`73rd pct`**, **`93rd pct`** *(or `92.6th` inside table)* | `"seventy-third percentile"` | Unexplained `"p73"` without context |
| GDP quarter label | **`Q3 2026 GDP`** | `"lagged third-quarter GDP"` | **`(2026-07-01 stamp)`**, `"stamped July first"` |

---

## 3. Calibrated Status Rubric (All Desks)

Status badges MUST match actual 1y and seasonal/turn history — **never cry wolf** on routine prints:

| Badge | Rule | Illustrative Example (Liquidity) |
|---|---|---|
| **`● Normal`** (`#2F5D50`) | `< 60th pct` of 1y history, OR well inside neutral/ample zone | `Reserves/GDP 9.06%` vs `< 8%` · `Ex-turn SRF $0` vs `≥ $1B` · `13w Net Liq +$55B` vs `±$165B` |
| **`◐ Mild drift`** (`#5B6270`) | `60th–90th pct`, OR inside neutral band approaching an edge / routine seasonal friction | `SOFR−IORB +2 bp` 5d regular-day med vs `> +5 bp` · `SOFR tail disp 15 bp` (`73rd pct`, below recent `28 bp` max!) |
| **`▲ Deviation`** (`#A64632` + `#F8ECE9` tint) | `> 90th pct` **AND** meaningfully unusual vs recent 30d/prior-turn peak, **OR** beyond a live trigger | Reserved for true outliers (never a `15 bp` print shortly after `28 bp`!) |

Include a 1-line rubric note inside `<details>` so readers see how badges are calibrated.

---

## 4. Ear Hygiene (`Kore` `en-IN` TTS Traps)

- **`SOFR`:** Override or hint **`"SO-fer"`** on first use so ASR doesn't hear `"sofa"` vs `"S-O-F-R"`.
- **`ex-turn`:** Reads homophonously as `"extern"` when repeated — use **`"regular-day"`** or **`"routine"`** in speech (save `ex-turn` for chart/table labels, max 1–2 spoken uses with clear gloss).
- **Slur traps to avoid in `spoken_text`:**
  - Avoid `"floor reading"` (`-r` + `r-` merges to `"flow reading"`) → use `"steady floor"`.
  - Avoid `"scarce line"` (`-ce` + `l-` blurs to `"scare line"`) → use `"eight percent stress floor"` or `"eight percent threshold"`.
  - Avoid `"rate corridor"` rushed into `"raid corridor"` → use `"policy corridor"` or `"Fed's rate band"`.
  - Avoid `"104 billion"` clipped → write `"one hundred and four billion"` cleanly.
  - Never cold-read raw `.vercel.app` subdomains aloud → end with `"Sources are linked below."` (URL sits cleanly on the End Slate!).

---

## 5. `COMPLIANCE_BANS` & Zero-Leak Hygiene (Hard Errors)

- **Zero personal framing:** never `"your watchlist"`, `"your holdings"`, `"your core trio"`, `"your portfolio"`, `"US holdings"`, `"India-based holders"`, `"my position"`, `"my book"`, `"my holdings"`.
- **Zero forecasts / predictions / advice:** never cite `forecast.json`, never write `"wrong if"`, `"base case"`, `"% odds"`, `"we expect ... to"` (incl. **`"we expect a spike on turn date"`**!), `"odds of ..."`, `"implied probability"`, `"buy signal"`, `"sell signal"`, `"price target"`, `"entry level"`, `"stop-loss at"`, `"watch above/below $<n>"`, or trade verbs (`buy`/`sell`/`add`/`trim`/`hedge`/`short`).
- **Zero boilerplate disclaimers** on desk pages, video Cold Open, `EndSlate`, spoken audio, or desk YouTube descriptions (`disclosure.spoken_line == ""`, `containsSyntheticMedia: true` on YouTube API only).
- **Zero score hero above the fold** (`+1/4`, `0/4`, `"score"` live strictly inside `<details>` with a 1-line `score_delta_note` explaining what flipped!).
- **Zero pipeline leaks in public HTML/video:** never show `2026-07-01 stamp`, `Cold Open`, `SECTION 2`, `frozen`, `Archive · <WEEK>`, `Generated ... UTC`, `(MACRO / INDEX / SPREAD ONLY)`, `(P-prelim)` (use **`(P)`**), or raw JSON paths (`liquidity.series.srf.accepted_b[493]`).
- **ISO week & holiday rollover:** `2027-01-01` belongs to **`2026-W53`** (NOT `2027-W01`); US equity/Treasury closes remain on `2026-12-31`, so label annual return columns **`FY 2026`** when `asof` is a Jan 1 US holiday.

---

## 6. Anti-AI-Slop Banlist (Zero Tolerance)

- **Podcast/chat fillers:** `"Great point"`, `"Fascinating"`, `"Totally agree"`, `"Let's unpack"`, `"Let's dive into"`, `"Welcome back"`, `"In this next section"`, `"As we saw earlier"`, stage directions (`[pause]`, `[music]`, `Host:`).
- **Editorial clichés:** `"It's worth noting"`, `"Crucially"`, `"At its core"`, `"Against this backdrop"`, `"Only time will tell"`, `"A tale of two"`, `"Calm before the storm"`, `"Here's the catch"`, `"Not so fast"`, `"Taken together"`, `"That said"` (`>1×`).
- **Stiff synthetic lines to avoid:** unattributed pull-quotes repeating paragraph 3; `"the week's main mechanical shift"`; `"four thresholds bound this steady-floor reading"`; repeating `"illustrative arithmetic, not a forecast"` more than once.
- **Rhetorical fragment triplets:** `"Not X. Not Y. Just Z."`
