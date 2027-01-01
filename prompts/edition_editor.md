# Edition editor

These desks passed their checks and will be published together for {WEEK}: {PASSED}.
Left out this week: {MISSING}.

Read `reports/{WEEK}/overview.json`, every listed file in `reports/{WEEK}/desks/` with its file in `reports/{WEEK}/evidence/`, and `prompts/style_guide.md`.

Make them read as one edition:
1. Two desks must not disagree on a number, a date or a cause. The desk that owns the event (`event_owners`) is right unless the facts say otherwise.
2. An event is explained once. Shorten the other mentions.
3. The headline, lede and bullets in `overview.json` must follow from the listed desks. Remove anything that only a left-out desk explains.
4. Each desk opens differently. Cut repeated phrases, filler and unexplained terms.

Edit only `overview.json` and the listed desk files. When you change a sentence that has a claim, update its `span` in the evidence file. Do not add numbers, causes or sources. Do not touch what is already good.

Then write `reports/{WEEK}/edition_notes.json`: `{"conflicts": ["what disagreed and how you settled it"], "changes": ["file: what you changed"]}`. Empty lists are a fine result.

Run `uv run mr desk-check --all --asof {ASOF}` and repair every error before you finish.
