import json
from datetime import datetime, timedelta, timezone

import pytest

from market_research.stages import Runner, Stage, StageError, Waiting

START = datetime(2027, 1, 2, 4, 0, tzinfo=timezone.utc)


class Crash(BaseException):
    """Stands for a power cut: nothing in the engine may catch it."""


class World:
    """A small edition: three stages edit the same desk file, as in the real one."""

    def __init__(self, root):
        self.root, self.dir, self.now = root, root / "week", START
        self.calls, self.fault, self.essay = [], {}, "essay"
        self.dir.mkdir()
        (root / "prompt.md").write_text("v1")

    def desk(self):
        return json.loads((self.dir / "desk.json").read_text())

    def add(self, key):
        (self.dir / "desk.json").write_text(json.dumps({**self.desk(), key: 1}))

    def stage(self, sid, action=lambda: None, **kw):
        def run(_ctx):
            self.calls.append(sid)
            if sid in self.fault:
                fault = self.fault[sid]
                raise fault() if callable(fault) else fault
            action()
        return Stage(sid, run, **kw)

    def stages(self):
        d = self.dir
        return [
            self.stage("fetch", lambda: (d / "data").write_text("1"), writes=lambda _: [d / "data"]),
            self.stage("write", lambda: (d / "desk.json").write_text(json.dumps({"text": self.essay})), needs=("fetch",),
                       reads=lambda _: [self.root / "prompt.md"], writes=lambda _: [d / "desk.json"], agent=True),
            self.stage("other", lambda: (d / "other").write_text("o"), needs=("fetch",), writes=lambda _: [d / "other"], agent=True),
            self.stage("edition", lambda: self.add("edited"), needs=("write", "other"), writes=lambda _: [d / "desk.json"], agent=True),
            self.stage("board", lambda: self.add("video"), needs=("edition",), writes=lambda _: [d / "desk.json"], agent=True),
            self.stage("publish", needs=("board",)),
            self.stage("film", lambda: (d / "film.mp4").write_text("f"), needs=("publish",), writes=lambda _: [d / "film.mp4"], keep=False),
            self.stage("upload", needs=("film",)),
        ]

    def run(self, stages=None, **kw):
        self.calls.clear()
        self.runner = Runner(None, stages or self.stages(), self.root / "job", self.root, now=lambda: self.now, log=lambda _: None, **kw)
        return self.runner.run()


ALL = ["fetch", "write", "other", "edition", "board", "publish", "film", "upload"]


def test_second_run_repeats_nothing_even_after_shared_edits_and_pruning(tmp_path):
    w = World(tmp_path)
    assert w.run().done == ALL and w.calls == ALL
    (w.dir / "film.mp4").unlink()
    w.run()
    assert w.calls == []


def test_changed_prompt_reruns_later_stages_only_when_the_result_changes(tmp_path):
    w = World(tmp_path)
    w.run()
    (tmp_path / "prompt.md").write_text("v2")
    w.run()
    assert w.calls == ["write"]
    (tmp_path / "prompt.md").write_text("v3")
    w.essay = "new essay"
    w.run()
    assert w.calls == ["write", "edition", "board", "publish", "film"]  # same film, so no second upload
    assert w.desk() == {"text": "new essay", "edited": 1, "video": 1}


def test_crash_restores_the_shared_file_and_continues(tmp_path):
    w = World(tmp_path)

    def crash():
        (w.dir / "desk.json").write_text("{half")
        return Crash()

    w.fault = {"board": crash}
    with pytest.raises(Crash):
        w.run()
    w.fault = {}
    w.run()
    assert w.calls == ["board", "publish", "film", "upload"]
    assert w.desk() == {"text": "essay", "edited": 1, "video": 1}


def test_endless_crashes_end_in_failure(tmp_path):
    w = World(tmp_path)
    w.fault = {"fetch": Crash}
    for _ in range(6):
        with pytest.raises(Crash):
            w.run()
    assert "fetch" in w.run().failed


def test_failure_waits_then_gives_up_and_new_input_starts_again(tmp_path):
    w = World(tmp_path)
    w.fault = {"write": StageError("bad")}
    out = w.run()
    assert w.calls == ["fetch", "write", "other"] and "write" in out.waiting and "edition" in out.blocked
    w.run()
    assert w.calls == []
    for _ in range(2):
        w.now += timedelta(minutes=31)
        out = w.run()
        assert w.calls == ["write"]
    assert out.failed == {"write": "StageError: bad"} and out.gone["publish"] == "needs board"
    w.fault = {}
    (tmp_path / "prompt.md").write_text("repaired")
    assert w.run().done[-1] == "upload"


def test_quota_stops_all_agents_without_using_attempts(tmp_path):
    w = World(tmp_path)
    w.fault = {"write": Waiting("quota at 3%", START + timedelta(hours=2), all_agents=True)}
    out = w.run()
    assert w.calls == ["fetch", "write"] and set(out.waiting) == {"write", "other"}
    assert w.runner.rec("write")["attempts"] == 0
    w.now, w.fault = START + timedelta(hours=2, minutes=1), {}
    assert w.run().done[-1] == "upload"


def test_a_stage_that_writes_nothing_has_failed(tmp_path):
    w = World(tmp_path)
    out = w.run([w.stage("write", writes=lambda _: [w.dir / "desk.json"])])
    assert "expected output missing" in out.waiting["write"]


def test_lost_media_is_made_again_only_when_needed(tmp_path):
    w = World(tmp_path)
    w.fault = {"upload": StageError("network")}
    w.run()
    (w.dir / "film.mp4").unlink()
    w.now, w.fault = START + timedelta(minutes=31), {}
    w.run()
    assert w.calls == ["film", "upload"]


def test_file_repaired_by_hand_can_be_adopted(tmp_path):
    w = World(tmp_path)
    w.run()
    (w.dir / "desk.json").write_text('{"text": "by hand"}')
    w.runner.adopt("write")
    w.run()
    assert w.calls == ["edition", "board", "publish", "film"] and w.desk()["text"] == "by hand"


def desks(w, *, bad=(), slow=()):
    w.fault = {d: StageError("bad") for d in bad} | {d: Waiting("quota", START + timedelta(days=9)) for d in slow}
    names = [f"d{i}" for i in range(6)]
    made = [w.stage(n, lambda n=n: (w.dir / n).write_text(n), writes=lambda _, n=n: [w.dir / n], cutoff="desk", max_attempts=1) for n in names]

    def join():
        (w.dir / "edition").write_text(",".join(n for n in names if (w.dir / n).exists()))

    return [*made, w.stage("edition", join, soft=tuple(names), min_soft=4, writes=lambda _: [w.dir / "edition"]),
            w.stage("publish", needs=("edition",))]


def test_four_of_six_desks_are_enough_and_three_are_not(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    w = World(tmp_path / "a")
    out = w.run(desks(w, bad=("d1", "d4")))
    assert "publish" in out.done and set(out.gone) == {"d1", "d4"} and (w.dir / "edition").read_text() == "d0,d2,d3,d5"
    w = World(tmp_path / "b")
    out = w.run(desks(w, bad=("d1", "d4", "d5")))
    assert out.failed["edition"] == "only 3 of 6 are ready, 4 needed" and "publish" in out.gone


def test_repaired_desk_joins_the_edition_later(tmp_path):
    w = World(tmp_path)
    w.run(desks(w, bad=("d1",)))
    w.runner.reset("d1")
    w.run(desks(w))
    assert w.calls == ["d1", "edition", "publish"]


def test_late_desk_is_left_out_and_its_old_file_is_not_used(tmp_path):
    w = World(tmp_path)
    (w.dir / "d2").write_text("from an earlier edition")
    cutoffs = {"desk": START + timedelta(hours=3)}
    assert "edition" in w.run(desks(w, slow=("d2",)), cutoffs=cutoffs).blocked
    w.now = cutoffs["desk"]
    out = w.run(desks(w, slow=("d2",)), cutoffs=cutoffs)
    assert "publish" in out.done and out.gone["d2"] == "not finished in time (quota)"
    assert not (w.dir / "d2").exists() and (tmp_path / "job/backup/week/d2").read_text() == "from an earlier edition"


def test_wrong_order_is_refused(tmp_path):
    w = World(tmp_path)
    with pytest.raises(ValueError, match="must come earlier"):
        w.run([w.stage("b", needs=("a",)), w.stage("a")])
