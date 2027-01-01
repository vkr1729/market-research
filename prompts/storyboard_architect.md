# Storyboard Architect Prompt (`storyboard_architect.md` — v4.1)

Convert a **verified `context_pack.json` + approved `desks/<desk_id>.json` (`spoken_text`)** into a lean, declarative **`reports/<WEEK>/video/desks/<desk_id>/storyboard.json`** (`schema_version: "4.0"`).

> **Catalog rule:** Pick **only** from the 7 registered pure React+SVG archetypes below plus `end_slate`. Never invent new component names, arbitrary SVG markup, CSS styles, or floating date-stamp footers.

---

## 1. Seven Universal Archetypes

| Archetype | Role | Required `props` Core | Blog Export (`blog_embed`) |
|---|---|---|---|
| **`hook_title`** | `6–10s` sunlit tension/question opening (**zero** spoiler, **zero** standfirst, **zero** date chrome) | `veo_theme`, `kicker` (optional desk name only), `title` (`<= 7w` question) | `false` (video only) |
| **`flow_waterfall`** | Additive/subtractive plumbing or attribution bridge | `unit` (`"$T"` / `"bp"` / `"%"`), `steps[]` (`{ label, value, kind: "start"|"add"|"sub"|"total"|"wedge"|"end", note? }`), `callout?` | `true` (hero blog diagram!) |
| **`annotated_series`** | Time-series (or multi-series tenor curve for `rates`) with direct labels & historical event markers (zero colliding legends!) | `series[]` (`{ label, color, points: [{ x, y }], dashed? }`), `markers[]` (`{ x, y, label, tone }`), `hlines[]` (`{ y, label, dashed? }`), `unit`, `y_domain?` | `true` |
| **`corridor_whisker`** | Policy/valuation/spread ruler comparing bounds, median, and extreme tail | `min`, `max`, `unit`, `bands[]` (`{ from, to, label }`), `points[]` (`{ value, label, tone, sub? }`), `whisker?` (`{ low, mid, high, label, breach_note? }`) | `true` |
| **`release_timeline`** | Left: staggered reporting dates. Right: deterministic upcoming turn / calendar (`15–20s` max, zero hallucinated auctions!) | `past_releases[]` (`{ date_label, name, note? }`), `upcoming[]` (`{ date_label, name, tone? }`), `gap_note?` | `true` (optional compact) |
| **`threshold_scorecard`** | Compact `Current vs Trigger` payoff (`<= 4` rows, calibrated badges!) | `rows[]` (`{ label, current, trigger, state: "normal"|"drift"|"deviation", note? }`), `verdict?` | `true` |
| **`shift_bars`** | Horizontal comparison bars or paired dot-arrow regime flips (`<= 5` pairs — ideal for `equities` breadth & `global-macro` `corr_breaks`!) | `mode: "bars"|"paired"`, `unit`, `items[]` (`{ label, from?, to, delta_label?, tone? }`) | `true` (blog extra or video) |

*(Every pure scene uses a **`~780–820px` `viewBox`**, hardcoded light hexes `#FAFAF8 / #F3F2EF / #FFFFFF / #E2E0DB / #1E2022 / #5C6166 / #3D4F44 / #8C3B2B`, zero `<style>` tags, zero `remotion` imports, and `idPrefix={scene.id}` matching `^[a-z0-9_]+$`.)*

---

## 2. Minimal `storyboard.json` v4.0 Schema (~10 Fields)

```json
{
  "schema_version": "4.0",
  "desk_id": "liquidity",
  "week": "<WEEK>",
  "fps": 24,
  "scenes": [
    {
      "id": "hook_01",
      "archetype": "hook_title",
      "chapter": "",
      "start_cue": null,
      "headline": "Repo Tails Widened. Did Cash Freeze?",
      "reveals": [],
      "props": {
        "veo_theme": "atrium_dawn",
        "kicker": "LIQUIDITY & FUNDING"
      },
      "blog_embed": false
    },
    {
      "id": "tank_waterfall",
      "archetype": "flow_waterfall",
      "chapter": "Plumbing Tank",
      "start_cue": "Federal Reserve assets",
      "headline": "From Fed Assets to Bank Reserves",
      "reveals": [
        { "cue_word": "checking account", "target": "tga" },
        { "cue_word": "other liabilities", "target": "other_liab" },
        { "cue_word": "nine percent", "target": "reserves" }
      ],
      "props": { "...archetype props..." },
      "blog_embed": true
    }
  ],
  "end_slate": {
    "title": "<Desk Label> · <WEEK>",
    "url": "weekly-market-dashboard.vercel.app/<WEEK>/<desk_id>.html",
    "data_dates_summary": "<Source dates · H.4.1 <date> · <GDP quarter>>",
    "sources": [
      { "name": "NY Fed Reference Rates (SOFR / TGCR)", "date": "<YYYY-MM-DD>" }
    ]
  }
}
```

---

## 3. Hard Authoring Rules

1. **Exact `id` hygiene:** Every scene `id` matches `^[a-z0-9_]+$` and is unique across the entire desk page (used directly as SVG `idPrefix`).
2. **Exact verbatim cues:** Every non-null `start_cue` and `reveals[].cue_word` MUST appear **verbatim** (case-insensitive) inside `desks/<desk_id>.json` `video.beats[].spoken_text`.
3. **One idea per scene & progressive disclosure:** Aim for **`6–8` scenes total** (`hook_title` + `5–6` content scenes + `end_slate`). Never leave a scene visually frozen for `> 18–22s` without a meaningful `reveal` step.
4. **Synced chapter bar:** `chapter` updates the single top-bar label automatically (`""` on `hook_title` — NEVER `"Cold Open"` or `"SECTION 2"`).
5. **No spoiler on `hook_title`:** Headline is `<= 7` words posing the tension/question; forbid `"normal"`, `"zero"`, `"no breach"`, `"stays calm"`.
6. **Zero floating chrome:** Put **all** release dates, BEA notes, and citations on `end_slate` (and never include unused sources like `H.15 UST Yields` on Liquidity). Never emit `2026-07-01 stamp`, `frozen`, `Archive · <WEEK>`, or raw JSON paths (`liquidity.series`, `.accepted_b[`).
7. **Single precision everywhere:** Follow `prompts/style_guide.md` (`15 bp`, `4.19%`, `$1.0B`, `$0`, `$3.24T` — NEVER `$3.241B` or mixing `15.0 bp` vs `15 bp`!).
8. **Calibrated focus:** Inactive elements stay neutral stone/slate (`#5B6270` / `#E5E7EB`); muted terracotta (`#A64632`) appears **strictly** on true deviations or the active highlight of a `> trigger` / `breach` note — never hijacking attention on calm scenes.
9. **Zero unverified claims:** Every point, marker, and date in `props` comes strictly from `context_pack.json` / `snapshot.json` (e.g., never invent forward auction dates, tax-receipt attributions, or historical per-day SRF offering rates absent from `snapshot.json`). Note ISO week edge cases: e.g., `2027-01-01` is **`2026-W53`**, NOT `2027-W01`.

---

## 4. Narration Rules (moved from `desk_narrative.md`)

- **No hard word or runtime cap** — follow the natural storyline (*e.g., ~2.5 min for a calm desk, 5–10 min for a dense Equities week*). Engagement is the only pacing rule.
- **Edit only `video` in `reports/<WEEK>/desks/<DESK>.json` and write `storyboard.json`.** Never alter the essay fields.
- **Active 5-act arc (hook first, verdict last):** `hook_title` question (`6–8s`, zero spoiler) → mechanism (`flow_waterfall`) → historical context (`annotated_series`) → bounds/tails (`corridor_whisker`) → staggered releases & upcoming turn (`release_timeline`) → verdict & thresholds (`threshold_scorecard`) → `"Sources are linked below."` + `6s` `end_slate`.
- **Zero disclaimers & zero score hero:** `video.disclosure = { "educational_only": true, "synthetic_media": true, "signoff_url": "weekly-market-dashboard.vercel.app", "spoken_line": "" }`.
- **Ear hygiene (`Kore`, `en-IN`):** apply `config/video.toml` `[episode.pronounce_hints]` and `prompts/style_guide.md` §4 (`SOFR`, alternate `"regular-day"` / `"routine"`).
- **Keep one idea per scene** (soft nudge at `> 140w` per beat so visuals keep moving).
