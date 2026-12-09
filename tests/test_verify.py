"""`mr verify`: the lock for interactive (Antigravity app) runs."""

from market_research.verify import classify


def test_classify_story_code_and_frozen_forecasts():
    res = classify([
        ("M", "reports/2026-W49/narrative.md"), ("??", "reports/2026-W49/map.json"),
        ("M", "reports/2026-W49/dashboard.html"), ("M", "reports/index.html"),
        ("??", "forecasts/2026-12-04.json"), ("M", "forecasts/scores.json"),
        ("M", "reports/2026-W48/narrative.md"),
        ("M", "src/market_research/check.py"), ("M", "prompts/weekly_refresh.md"),
        ("M", "forecasts/2026-11-27.json"), ("??", "reports/2026-W49/notes.txt"),
    ], week="2026-W49")
    assert len(res["ok"]) == 6
    assert len(res["warnings"]) == 1 and "another week" in res["warnings"][0]
    errs = " | ".join(res["errors"])
    assert "check.py" in errs and "weekly_refresh.md" in errs and "frozen forecast" in errs and "notes.txt" in errs


def test_classify_pulse():
    res = classify([("??", "reports/pulse/2026-12-02/pulse.md"), ("M", "reports/pulse/2026-11-25/pulse.md")],
                   week="2026-W49", pulse="2026-12-02")
    assert len(res["ok"]) == 1 and len(res["warnings"]) == 1 and not res["errors"]
