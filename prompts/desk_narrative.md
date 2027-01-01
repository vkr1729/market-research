# Desk Macro Essay & Video Narrative Prompt (`desk_narrative.md` — v4.1)

> **Split in Phase 2:** Use `prompts/desk_essay.md` for the written desk essay and `prompts/storyboard_architect.md` for narration (`video` key) and `storyboard.json`. This file is retained as a legacy reference.

You are writing **one single-desk editorial macro package** (`reports/<WEEK>/desks/<desk_id>.json`) paired with a declarative dual-mode **`storyboard.json` v4.0** (`prompts/storyboard_architect.md`). Read `prompts/style_guide.md` first — it defines house precision, calibrated badges, ear hygiene, and compliance bans.

> **Precedence rule:** For desk essays, explain specialist terms briefly on first use so an intelligent generalist follows the causal chain without Googling acronyms.

> **Zero-extra-API authoring (`v4.1`):** All drafting, storyboarding, cold critique, and contact-sheet QA run on **Antigravity (`gemini-helium-xhigh`)** at **`SGD 0.00`**. Only **`gemini-3.8-flash-tts` (`Kore`, `en-IN`)** incurs steady-state API cost (`~SGD 0.087–0.12/desk`, reusing evergreen Veo 3.1 Lite plates).

---

## 1. Workflow & Required Inputs

1. Run **`mr video-context --desk <desk_id> --asof <YYYY-MM-DD>`** to generate `context_pack.json` (verified `snapshot.json` facts, prior-turn comparisons, recent 30d/1y max, `$2.49T` wedge, deterministic turn calendar, calibrated badges).
2. Read `reports/<WEEK>/overview.json` (`event_owners`) so you never hijack another desk's primary event.
3. Read `config/video.toml` **`[episode.pronounce_hints]`**, **`[desk_episode]`**, and **`[voices].narrator_style`**.
4. **Never** invent forward auction dates, tax-receipt attributions, or historical rates missing from `snapshot.json` / `context_pack.json` (e.g., do NOT claim `"SRF was 4.25% on Dec 23"` when `snapshot.json` only stores Dec 24's offering rate).

---

## 2. Complementary Eye-vs-Ear Split (Hook First, Verdict Last)

Do **not** paste the essay into the video word-for-word. Both tell one honest story from **different strengths**:

| Channel | Word Budget (Active) | Quiet Budget | Role |
|---|---|---|---|
| **Video (`spoken_text`)** | **No hard word or runtime cap** — follow the natural storyline (*e.g., ~2.5 min for a calm desk, 5–10 min for a dense Equities week*). Engagement is the only pacing rule. | No hard cap (~1–2 min natural) | **For the ear + animated visuals:** sunlit `6–8s` hook question (NO spoiler!), one clear idea per scene with fresh reveals (soft nudge at `> 140w` per beat so visuals keep moving), plain-English caveats spoken once, natural verdict at the *end*, short close (`"Sources are linked below."`). |
| **Blog (`essay_paragraphs`)** | **Deep reference companion** (as long as needed, cleanly structured) | Concise (`~2` paras) | **For the eye:** deeper figures, historical turn context (`2025-12-31`, `Nov 30–Dec 2`), what didn't move (`SOFR−TGCR`, `IQR` pct), deterministic turn calendar, crisp *"What didn't move / Desk implication"*, inline glosses, clickable **`Sources` visible outside `<details>`** (**zero** raw JSON audit table!). |

### Active 5-Act Video Arc (Arrive at Verdict at the End)
- **Hook (`b0`, `6–8s`, `~10–20w`):** Tension/question **only** — e.g., *"Repo tails widened. Did cash freeze?"* Zero answer (`normal` / `zero` / `no breach`).
- **Act 1 — Mechanism / Tank (`~55–65w`):** Walk the 2–3 pipes (`flow_waterfall`), incl. the `$2.49T` other-liabilities wedge between Net Liquidity and Reserves. Save `~11 mo` arithmetic for Act 5.
- **Act 2 — Historical Turn Context (`~60–70w`):** Benchmark *this week* against last year-end & recent month-end (`annotated_series`) so the viewer immediately sees calibrated reality (`◐ Mild drift`, not red `▲ Deviation`).
- **Act 3 — Bounds / Tails (`~60–70w`):** Show the ruler (`corridor_whisker`). State **both** the 1-day reporting offset **and** market segmentation / minimum-bid stigma plainly.
- **Act 4 — Timing & Upcoming Turn (`~35–40w`, `15–20s`):** *One* crisp sentence flagging staggered release dates + deterministic upcoming turn (`Dec 31`) on `release_timeline`. Do NOT read a 4-date calendar aloud.
- **Act 5 — Verdict & Thresholds (`~60–70w`):** Pair all 4 thresholds (`threshold_scorecard`) with live readings, tuck non-forecast `~11 mo` note cleanly once, land a 1-sentence conclusion, and close with `"Sources are linked below."` → `6s` balanced `end_slate`.

### `Kore` (`en-IN`) Pacing
- v3.2 baseline spoke at **`114.77 WPM`**; v4.1 qualitative prompt targets **`~128–132 WPM`**. Always canary-test `b1` first; use `atempo=1.08–1.12` only if qualitative prompt stays `< 124 WPM`.
- Apply `prompts/style_guide.md` §4 ear hygiene: `pronounce_overrides: {"SOFR": "SO-fer"}` on first beat (or config hint), alternate `"regular-day"` / `"routine"` (minimize `"ex-turn"`), avoid `"floor reading"` / `"scarce line"` / rushed `"rate corridor"`.

---

## 3. Core Content & Visual Hygiene Rules

- **Zero disclaimers & zero score hero:** `video.disclosure = { "educational_only": true, "synthetic_media": true, "signoff_url": "weekly-market-dashboard.vercel.app", "spoken_line": "" }`. Internal score + 1-line `score_delta_note` explaining week-over-week change (`0 → +1`) render strictly inside `<details>`.
- **Calibrated badges:** Follow `style_guide.md` §3 (`● < p60`, `◐ p60–p90`, `▲ > p90 or beyond trigger`).
- **Clean GDP & Source labels:** Write **`Q3 2026 GDP`** everywhere — NEVER `(2026-07-01 stamp)`. Include **only** sources actually used in this desk (e.g., drop `H.15 UST Yields` from Liquidity!).
- **Single precision:** Match `style_guide.md` §2 (`15 bp`, `4.19%`, `$1.0B`, `$0`, `$3.24T`).
- **Zero raw JSON paths in public HTML/video:** Keep `cited_values[]` inside JSON strictly for build-time verification; never display `liquidity.series...` or `[493]` to readers.
- **No synthetic pull-quotes:** Omit `thesis_pullquote` (or set `null`) when it would only repeat a paragraph; let the exported inline SVG (`flow_waterfall` / `corridor_whisker`) carry visual emphasis instead!
- **Schema extensions (v4.1):**
  - Optional `score_delta_note` (1-line plain-English reason inside `<details>`).
  - Optional `desk_implication` (2-line note connecting funding conditions to front-end/risk-asset watchpoints without forecasts or advice).
  - Optional `whats_unchanged` (1-line note highlighting non-moves / improvements like `SOFR−TGCR` easing).
  - Keep `meta_badges`, `flip_triggers`, `sources`, `cited_values`, and `video.beats` valid for `script_check.py` and `storyboard_check.py`.

---

## 4. Phase 2 Desk Matrix (Hyphenated `DESK_IDS`)

| `desk_id` | Primary Archetypes (`storyboard.json`) | Key Guardrails |
|---|---|---|
| `liquidity` | `hook_title`, `flow_waterfall`, `annotated_series`, `corridor_whisker`, `release_timeline`, `threshold_scorecard`, `shift_bars` | Own `SOFR/IORB/SRF/Net Liq`; calibrate `15 bp` vs `Dec 10` `28 bp` & `2025-12-31` `$74.6B`! |
| `rates` | `hook_title`, `flow_waterfall` (`decomp_10y`), `annotated_series` (`fed_path` + tenor `curve`), `corridor_whisker`, `release_timeline`, `threshold_scorecard` | Own `2s10s` / `10Y` / `PCE` reaction; flag stale `THREEFYTP10`. |
| `credit-vol` | `hook_title`, `corridor_whisker` (`HY`/`CCC`, `VRP`), `annotated_series` (`VIX/VIX3M` w/ `1.0` hline), `release_timeline`, `threshold_scorecard` | Convert OAS `%` → `bp` explicitly. |
| `equities` | `hook_title`, `shift_bars` (`breadth_internals` buckets + 4w shifts), `annotated_series` (`SPX`/`VIX`), `release_timeline`, `threshold_scorecard` | Macro/index/sector triggers only; zero single-stock targets. |
| `gold-metals` | `hook_title`, `flow_waterfall` (`chg26w_fit`), `annotated_series`, `threshold_scorecard` (`out_of_domain` warning!), `release_timeline` | Show `out_of_domain` + `OOS RMSE` plainly; zero personal INR framing. |
| `global-macro` | `hook_title`, `shift_bars` (`corr_breaks` paired `52w → 13w`!), `annotated_series`, `release_timeline`, `threshold_scorecard` | Preserve `jpy_lev` `inverse_price: true`; tag external news explicitly. |

---

## 5. Pre-TTS & Storyboard Gate

Run `prompts/storyboard_critic.md` **before** TTS (`gate: "pre_tts"`) and **again** after building `storyboard.json` + contact sheet (`gate: "storyboard"`). Both must return `"pass": true` with zero unresolved `fixes[]`.
