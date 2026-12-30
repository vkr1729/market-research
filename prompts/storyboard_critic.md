# Cold Storyboard & Script Critic Prompt (`storyboard_critic.md` — v4.1)

Run **zero-context** inside Antigravity (`SGD 0.00`) at **two** gates:
1. **Pre-TTS Script Gate** (before synthesizing a single audio token).
2. **Pre-Render Storyboard + Contact-Sheet Gate** (after `storyboard.json` + `npx remotion still` contact sheet, before full MP4 render).

Return strict JSON:
```json
{
  "gate": "pre_tts" | "storyboard",
  "gates": {
    "no_spoiler_no_cry_wolf": { "pass": true, "notes": "" },
    "eye_not_ear_zero_chrome": { "pass": true, "notes": "" },
    "one_idea_dwell_honesty": { "pass": true, "notes": "" }
  },
  "pass": true,
  "fixes": []
}
```

---

## The 3 Non-Negotiable Critic Gates

### Gate 1 — No Spoiler / No Cry-Wolf
- **Hook check:** `hook_title` + opening spoken line pose the tension/question (`<= 7` words on screen, `~6–10s`) **without** spoiling the ending (`"normal"`, `"zero"`, `"no breach"`, `"stays calm"` = **FAIL**).
- **Calibration check:** Every `▲ Deviation` badge or alarming title word is verified against **recent 30d max AND prior month-end / year-end turn peak** in `context_pack.json`. Calling a `15 bp` dispersion print red `▲ Deviation` 13 days after `28 bp` = **FAIL** (use `◐ Mild drift` or `● Normal`).
- **Calendar honesty:** Upcoming major turn (e.g., `Dec 31` year-end within `10bd`) is named when deterministic — **zero** hallucinated auction/tax dates or `"we expect a spike"` forecasts.

### Gate 2 — Eye ≠ Ear + Zero Floating Chrome
- **Complementary split:** Video audio is written **for the ear** (natural story length — no artificial 3.5-min cap; 2.5 min to 10 min is fine if every minute earns its place! Clean signposting, `<= 1`–`2` spoken dates per act, zero repeated reassurance, zero triple-repeated `"not a forecast"`, no back-to-back stitched repeats). Essay adds deeper numbers, `SOFR−TGCR` / `IQR` non-moves, historical turns, and concise *"What didn't move / Desk implication"* for readers who want data lookup.
- **Zero floating chrome on video:** No `Cold Open`, no `SECTION 2/3/4` numbering, no static 2-minute caption, no `10px` footnote clutter, no `frozen` / `Archive · W52`, no `2026-07-01 stamp`, no raw JSON paths (`liquidity.series`, `.accepted_b[`). Check `end_slate.sources[]` contains **only** sources actually used in this desk!
- **Precision & unit check:** Flag any mismatch (`15.0 bp` vs `15 bp`, `$3.241B` vs `$3.24T`, `$0.00B` in prose).
- **Ear/ASR traps:** Check `SO-fer` pronunciation hint, `<= 2` uses of `"ex-turn"` (alternate `"regular-day"` / `"routine"`), zero `"floor reading"` / `"scarce line"` / rushed `"rate corridor"`, URL not cold-read as raw `.vercel.app` subdomain.

### Gate 3 — One Idea Per Scene + Dwell / Honesty Floor
- **One causal claim per scene:** `6–8` scenes drawn strictly from the 7 catalog archetypes (`hook_title`, `flow_waterfall`, `annotated_series`, `corridor_whisker`, `release_timeline`, `threshold_scorecard`, `shift_bars`) + `end_slate`. Chapter bar matches the exact active scene (`chapter` never stale!).
- **Dwell & motion check (contact sheet):** No scene frozen `> 18–22s` without a `reveal` step; zero ghost cross-fade overlaps between transition cards and incoming headers; inactive red/rust elements desaturated so the active subject owns focus; zero clipped rounded-corner top bars; mobile-safe `~780–820px` `viewBox` on every `blog_embed: true` SVG.
- **Honesty floor:** Key caveats (**1-day reporting offset + market segmentation/stigma**, **release lags / lagged Q3 GDP**, **non-forecast trailing pace**, **missing historical `Dec 23` SRF rate not claimed**, **`out_of_domain` benchmark where applicable**) remain spoken **once** plainly in audio — never hidden solely inside `<details>`.
