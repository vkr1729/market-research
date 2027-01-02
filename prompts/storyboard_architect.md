# Storyboard Architect Prompt (`storyboard_architect.md` — v4.1)

Convert a **verified `context_pack.json` + approved `desks/<desk_id>.json`** into:
1. the `video` key inside `reports/<WEEK>/desks/<desk_id>.json` (never alter any essay field)
2. a lean, strictly typed **`reports/<WEEK>/video/desks/<desk_id>/storyboard.json`** (`schema_version: "4.0"`)

> **Catalog & Zod rule:** `storyboard.json` is validated directly against `video/src/storyboardSchema.ts` (Zod). Use the **exact** field names, enum values, and limits below — never invent fields.

---

## 1. Exact Zod Schemas for All 7 Archetypes (`props`)

Shared scene envelope (every element of `scenes[]`):
- `id`: `^[a-z0-9_]+$` (unique across the desk page; also SVG `idPrefix`)
- `archetype`: one of the 7 literals below
- `chapter`: string (`""` on `hook_title` — never `"Cold Open"` or `"SECTION 2"`)
- `start_cue`: verbatim phrase from `video.beats[].spoken_text`, or `null`
- `headline`: string, **`<= 7` words on EVERY scene** (not just `hook_title`!)
- `reveals`: `[{ "cue_word": "<verbatim phrase in spoken_text>", "target": "<id/label>" }]` (use `[]` when none)
- `blog_embed`: boolean (`false` on `hook_title`, `true` on blog diagrams)
- `props`: object matching the archetype schema below

| Archetype | Required `props` | Optional `props` |
|---|---|---|
| **`hook_title`** | `headline` (string, `<= 7w` question, zero spoiler) | `kicker` (string), `veo_theme` (string \| null), `duration_s` (number > 0), `aria_desc` |
| **`flow_waterfall`** | `steps`: 2–8 items of `{ id, label, value (number), display (string), kind: "start"\|"subtract"\|"add"\|"subtotal"\|"wedge"\|"end" }` | `unit`, `floor_line: { value, label, bar_index? }`, `callout`, `aria_desc`; per step: `sublabel`, `highlight` (bool), `note` |
| **`corridor_whisker`** | `domain: [min, max]` (2 numbers), `floor: { value, label }`, `ceiling: { value, label }`, `median: { value, label }` | `orientation: "horizontal"\|"vertical"`, `unit` (default `"%"`), `whisker: { low, high, low_label, high_label, iqr_low?, iqr_high?, iqr_label? }`, `scored_marker: { value, label }`, `overhang_label`, `note`, `aria_desc` |
| **`annotated_series`** | `x_labels`: string[] (min 2), `series`: 1–4 items of `{ id, label, values: (number\|null)[] }` | `kind: "bar"\|"line"`, `x_mode: "date"\|"tenor"\|"category"`, `unit`, `y_domain: [min, max]`, `thresholds: [{ value, label, tone?: "accent"\|"muted"\|"deviation", dash? }]`, `annotations: [{ index, value?, label, sublabel?, tone?: "accent"\|"muted"\|"deviation"\|"ink", align?: "left"\|"center"\|"right", offset_y? }]`, `drift_line: { start_index, start_value, end_index, end_value, label }`, `aria_desc`; per series: `color_role: "accent"\|"muted"\|"deviation"\|"ink"\|"inactive"`, `dash`, `highlight_indices`, `muted_indices`, `end_label` |
| **`release_timeline`** | `past`: 1–6 items of `{ date, label }` (`upcoming`: 0–5 items of `{ date, label }`) | `divider_label` (default `"Today"`), `note`, `aria_desc`; per item: `detail`, `tone: "accent"\|"muted"\|"deviation"\|"ink"` |
| **`threshold_scorecard`** | `rows`: 1–4 items of `{ metric, current, trigger, state: "normal"\|"drift"\|"deviation" }` | `banner`, `verdict`, `aria_desc`; per row: `status_label`, `detail` |
| **`shift_bars`** | `domain: [min, max]`, `items`: 1–5 items of `{ label, from (number), to (number) }` | `mode: "dumbbell"\|"bars"` (default `"dumbbell"`), `unit`, `zero_line` (bool), `from_label`, `to_label`, `aria_desc`; per item: `from_display`, `to_display`, `delta_label`, `state: "normal"\|"drift"\|"deviation"`, `note` |

Top-level `end_slate`:
```json
"end_slate": {
  "kicker": "OPTIONAL",
  "title": "<Desk Label> · <WEEK>",
  "url": "weekly-market-dashboard.vercel.app/<WEEK>/<desk_id>.html",
  "data_dates_summary": "<Source dates · H.4.1 <date> · <GDP quarter>>",
  "sources": [{ "name": "NY Fed Reference Rates (SOFR / TGCR)", "as_of": "<YYYY-MM-DD>" }]
}
```
*(Notice: `end_slate.sources[]` uses `name` + optional `as_of`, NOT `date`!)*

---

## 2. Minimal `storyboard.json` Example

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
        "kicker": "LIQUIDITY & FUNDING",
        "headline": "Repo Tails Widened. Did Cash Freeze?",
        "veo_theme": "atrium_dawn"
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
        { "cue_word": "nine percent", "target": "reserves" }
      ],
      "props": {
        "unit": "$T",
        "steps": [
          { "id": "walcl", "label": "Fed Assets", "value": 6.75, "display": "$6.75T", "kind": "start" },
          { "id": "tga", "label": "Treasury Cash", "value": -0.82, "display": "-$0.82T", "kind": "subtract" },
          { "id": "reserves", "label": "Reserves", "value": 3.05, "display": "$3.05T", "kind": "end" }
        ]
      },
      "blog_embed": true
    }
  ],
  "end_slate": {
    "title": "Liquidity & Funding · <WEEK>",
    "url": "weekly-market-dashboard.vercel.app/<WEEK>/liquidity.html",
    "data_dates_summary": "H.4.1 Dec 24 · Q3 2026 GDP",
    "sources": [{ "name": "NY Fed Reference Rates (SOFR / TGCR)", "as_of": "2026-12-31" }]
  }
}
```

---

## 3. Exact `video` Block Shape in `reports/<WEEK>/desks/<DESK>.json`

Use **flat beats** (NO `turns[]` array!):
```json
"video": {
  "selected_title": "<Desk Title · <= 90 chars>",
  "beats": [
    {
      "id": "b1",
      "chapter": "",
      "is_chapter_break": false,
      "speaker": "narrator",
      "display_text": "Clean screen captions with symbols ($6.75T, 15 bp).",
      "spoken_text": "Smooth broadcast script spoken aloud.",
      "pronounce_overrides": {},
      "hero_figure": null,
      "schematic_step": null,
      "chart_key": null,
      "veo_theme": "atrium_dawn",
      "pause_after_ms": 800,
      "flags": []
    }
  ],
  "disclosure": {
    "educational_only": true,
    "synthetic_media": true,
    "signoff_url": "weekly-market-dashboard.vercel.app",
    "spoken_line": ""
  }
}
```
Required per beat: `id`, `speaker` (`"narrator"`), `display_text`, `spoken_text`.

---

## 4. Hard Authoring & Narration Rules

1. **Exact `id` hygiene:** Every scene `id` matches `^[a-z0-9_]+$` and is unique across the desk page.
2. **Exact verbatim cues in order:** Every non-null `start_cue` and `reveals[].cue_word` MUST appear **verbatim** (case-insensitive) in chronological order inside `video.beats[].spoken_text`.
3. **One idea per scene & `<= 7w` headlines:** Aim for **`6–8` scenes total** (`hook_title` + `5–6` content scenes). Keep **every** scene `headline` to **`<= 7` words**. Never leave a scene visually frozen for `> 18–22s` without a `reveal`.
4. **No spoiler on `hook_title`:** Pose the tension/question; forbid `"normal"`, `"zero"`, `"no breach"`, `"stays calm"`.
5. **Zero floating chrome:** Put release dates and citations on `end_slate`. Never emit `2026-07-01 stamp`, `Cold Open`, `SECTION 2`, or raw JSON paths (`liquidity.series`, `.accepted_b[`).
6. **Single precision everywhere:** Follow `prompts/style_guide.md` (`15 bp`, `4.19%`, `$1.0B`, `$0`, `$3.24T` — never mix `15 bp` and `15.0 bp`).
7. **Zero unverified claims:** Every point, marker, and date in `props` comes strictly from `context_pack.json` / `snapshot.json` (use only events in `week_ahead`). Note ISO week edge cases: e.g., `2027-01-01` is **`2026-W53`**, NOT `2027-W01`.
8. **Narration arc & hygiene:** No hard word/runtime cap. `hook_title` question (`6–8s`) → mechanism → context → bounds/tails → calendar → scorecard verdict → `"Sources are linked below."` + `6s` `end_slate`. Zero disclaimers, zero score hero, apply `config/video.toml` `[episode.pronounce_hints]`.
9. **Validate before finishing:** Run `uv run mr video-check --asof <ASOF> --desk <DESK>` and repair every error.
