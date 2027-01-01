# Edition plan

Plan the six desks for {WEEK} (week ending {ASOF}). Write one file: `reports/{WEEK}/overview.json`. Change nothing else.

Read first:
- `uv run mr facts --asof {ASOF}`: every number you may use, with data warnings at the top
- `reports/{WEEK}/narrative.md`, `watch.json`, `threads.json`: this week's story
- `reports/{PREV_WEEK}/desks/*.json`, if present: what readers were told last week

Decide for each event of the week which one desk explains it. Other desks may mention it in half a sentence.

| Desk | Owns |
|---|---|
| equities | indexes, breadth, sectors, CFTC equity positions |
| rates | Treasury yields, curve, auctions, Fed path, inflation data |
| credit-vol | credit spreads, VIX, volatility of bonds |
| liquidity | Fed balance sheet, reserves, repo, year-end and quarter-end funding |
| gold-metals | gold, miners, silver, copper |
| global-macro | dollar, currencies, oil, growth, trade, rest of the world |

```json
{"week": "{WEEK}", "asof": "{ASOF}",
 "headline": "at most 12 words, one claim",
 "lede": "at most 45 words: what happened and why it matters",
 "bullets": ["Label: text", "Label: text", "Label: text"],
 "why_it_matters": "at most 50 words",
 "event_owners": {"short_event_key": "desk-id"},
 "desk_angles": {"desk-id": {"question": "the one question this desk answers", "quiet": false}},
 "week_ahead": [{"event_id": "id copied from week_ahead in the facts", "why": "at most 20 words", "level_key": "instrument key or null", "level": null}]}
```

Rules:
- Exactly 3 bullets. 3 to 6 `week_ahead` items, only with ids from the facts. Leave the list empty if the facts hold no events.
- A desk with little news gets `"quiet": true` and will be short. Do not invent importance.
- No forecasts, odds, advice or price targets. Do not write about the reader's holdings.
- Do not write `desk_cards`. Code fills them in.
