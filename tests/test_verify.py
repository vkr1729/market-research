"""`mr verify`: the lock for interactive (Antigravity app) runs."""

import os
import subprocess

from market_research.verify import classify, git_changes, ignored_changes, report, save_baseline


def test_classify_story_code_and_frozen_forecasts():
    res = classify([
        ("M", "reports/2026-W49/narrative.md"), ("??", "reports/2026-W49/map.json"),
        ("M", "reports/2026-W49/dashboard.html"), ("M", "reports/index.html"),
        ("??", "forecasts/2026-12-04.json"), ("M", "forecasts/scores.json"),
        ("M", "reports/2026-W48/narrative.md"),
        ("M", "src/market_research/check.py"), ("M", "prompts/weekly_refresh.md"),
        ("M", "forecasts/2026-11-27.json"), ("??", "reports/2026-W49/notes.txt"),
    ], week="2026-W49", mode="weekly")
    assert len(res["ok"]) == 4
    assert len(res["warnings"]) == 1 and "another week" in res["warnings"][0]
    errs = " | ".join(res["errors"])
    assert "check.py" in errs and "weekly_refresh.md" in errs and "protected forecasts directory" in errs and "notes.txt" in errs


def test_classify_pulse_and_cross_mode_isolation():
    res = classify([("??", "reports/pulse/2026-12-02/pulse.md"), ("M", "reports/pulse/2026-11-25/pulse.md")],
                   week=None, pulse="2026-12-02", mode="pulse")
    assert len(res["ok"]) == 1 and len(res["warnings"]) == 1 and not res["errors"]

    cross_pulse = classify([("M", "reports/2026-W49/narrative.md"), ("M", "forecasts/scores.json"),
                            ("M", "reports/index.html")], week=None, pulse="2026-12-02", mode="pulse")
    assert len(cross_pulse["errors"]) == 3

    cross_week = classify([("M", "reports/pulse/2026-12-02/pulse.md")], week="2026-W49", mode="weekly")
    assert len(cross_week["errors"]) == 1 and "weekly mode" in cross_week["errors"][0]


def test_git_changes_handles_z_renames_and_quotes(tmp_path):
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.name", "Tester"], cwd=tmp_path, check=True)
    (tmp_path / 'a "quote" file.txt').write_text("hi\n", encoding="utf-8")
    (tmp_path / "old name.txt").write_text("move\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=tmp_path, check=True)
    (tmp_path / 'a "quote" file.txt').write_text("changed\n", encoding="utf-8")
    subprocess.run(["git", "mv", "old name.txt", "new name.txt"], cwd=tmp_path, check=True)
    changes = dict((p, s) for s, p in git_changes(tmp_path))
    assert changes['a "quote" file.txt'] == "M"
    assert changes["new name.txt"] == "R"


def test_baseline_detects_ignored_tampering_and_symlinks(tmp_path, capsys):
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.name", "Tester"], cwd=tmp_path, check=True)
    (tmp_path / ".gitignore").write_text(".env\n.cache/\nreports/\nforecasts/\nbenchmarks/\ncontent/reader_profile.md\n", encoding="utf-8")
    subprocess.run(["git", "add", ".gitignore"], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "ignore"], cwd=tmp_path, check=True)

    (tmp_path / "reports" / "2026-W48").mkdir(parents=True)
    (tmp_path / "reports" / "2026-W48" / "narrative.md").write_text("old", encoding="utf-8")
    (tmp_path / "benchmarks" / "2026-W48-opus").mkdir(parents=True)
    (tmp_path / "benchmarks" / "2026-W48-opus" / "narrative.md").write_text("bench", encoding="utf-8")
    (tmp_path / "forecasts").mkdir()
    (tmp_path / "forecasts" / "2026-11-27.json").write_text("{}", encoding="utf-8")
    (tmp_path / "content").mkdir()
    (tmp_path / "content" / "reader_profile.md").write_text("profile", encoding="utf-8")
    (tmp_path / ".env").write_text("SECRET=1\n", encoding="utf-8")

    save_baseline("weekly", "2026-W49", tmp_path)
    (tmp_path / "reports" / "2026-W49").mkdir(parents=True)
    (tmp_path / "reports" / "2026-W49" / "narrative.md").write_text("new story", encoding="utf-8")
    assert report("2026-W49", root=tmp_path, mode="weekly") == 0

    (tmp_path / "forecasts" / "2026-11-27.json").write_text('{"tampered": true}', encoding="utf-8")
    (tmp_path / "content" / "reader_profile.md").write_text("tampered", encoding="utf-8")
    os.symlink(tmp_path / ".env", tmp_path / "reports" / "2026-W49" / "leak.md")
    assert report("2026-W49", root=tmp_path, mode="weekly") == 1
    out = capsys.readouterr().out
    assert "protected forecasts directory changed" in out
    assert "content/reader_profile.md" in out
    assert "symlink not allowed" in out
    assert ignored_changes("weekly", "2026-W49", tmp_path)
