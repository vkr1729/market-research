from datetime import date, datetime, timedelta

import pytest

from market_research import autopilot as ap
from market_research.agent_io import AgentResult, parse_agy_stream
from market_research.notify import send_once
from market_research.stages import Runner, StageError, Waiting

FRIDAY = date(2027, 1, 1)
RECEIPT_ONLY = ("publish", "email", "upload", "playlist", "republish")


def sgt(day, hour, minute=0):
    return datetime(2027, 1, day, hour, minute, tzinfo=ap.SGT)


class FakeWork:
    def __init__(self, root, bad=(), wait=()):
        self.root, self.bad, self.wait, self.log, self.now = root, bad, wait, [], sgt(2, 12)

    def do(self, step, desk):
        name = f"{desk}:{step}" if desk else step
        self.log.append(name)
        if name in self.wait:
            raise Waiting("no quota", self.now + timedelta(days=4))
        if name in self.bad:
            raise StageError(f"broken {name}")
        for p in self.writes(step, desk):
            p.parent.mkdir(exist_ok=True)
            p.write_text(name)

    def reads(self, step, desk):
        return ()

    def writes(self, step, desk):
        return () if step in RECEIPT_ONLY else [self.root / "week" / f"{desk}-{step}"]

    def until(self, end):
        """Tick every 30 minutes, like the timer."""
        stages, out = ap.build_stages(self), None
        while self.now <= end:
            out = Runner(None, stages, self.root / "job", self.root, now=lambda: self.now, log=lambda _: None, cutoffs=ap.cutoffs(FRIDAY)).run()
            self.now += timedelta(minutes=30)
        return out, ap.alerts("W53", out)


def test_edition_window_and_cutoffs():
    times = [sgt(1, 23), sgt(2, 11, 59), sgt(2, 12), sgt(4, 17, 59), sgt(4, 18), sgt(9, 12)]
    assert [ap.edition_date(t) for t in times] == [None, None, FRIDAY, FRIDAY, None, date(2027, 1, 8)]
    assert ap.cutoffs(FRIDAY)["edition"] == sgt(3, 23, 30) and ap.cutoffs(FRIDAY)["video"] == sgt(4, 17)


def test_normal_week_runs_every_stage_once_and_stays_silent(tmp_path):
    w = FakeWork(tmp_path)
    out, alerts = w.until(sgt(2, 12))
    assert len(w.log) == len(set(w.log)) == len(out.done) == 65 and alerts == []


def test_two_failed_desks_still_publish_with_one_alert(tmp_path):
    w = FakeWork(tmp_path, bad=("rates:write", "liquidity:review"))
    out, alerts = w.until(sgt(2, 15))
    assert "republish" in out.done and w.log.count("publish") == 1 and w.log.count("rates:write") == 3
    assert [a[1] for a in alerts] == ["W53 is live without rates, liquidity"] and "broken rates:write" in alerts[0][2]


def test_three_failed_desks_do_not_publish(tmp_path):
    w = FakeWork(tmp_path, bad=("rates:write", "liquidity:write", "equities:write"))
    _, alerts = w.until(sgt(2, 15))
    assert "publish" not in w.log and len(alerts) == 1 and "only 3 of 6 are ready" in alerts[0][2]


def test_late_desk_is_dropped_on_sunday_evening(tmp_path):
    w = FakeWork(tmp_path, wait=("gold-metals:write",))
    _, alerts = w.until(sgt(3, 17))
    assert "publish" not in w.log and alerts == []
    _, alerts = w.until(sgt(3, 19))
    assert "publish" in w.log and "without gold-metals" in alerts[0][1]


def test_lost_diagrams_or_videos_never_touch_the_essays(tmp_path):
    w = FakeWork(tmp_path, bad=("rates:board", "equities:upload"))
    out, alerts = w.until(sgt(2, 18))
    assert "publish" in out.done and [a[1] for a in alerts] == ["W53: no video for equities, rates"]


def test_late_data_is_not_a_failure(tmp_path):
    w = FakeWork(tmp_path, wait=("fetch",))
    assert w.until(sgt(2, 14))[1] == [] and w.log == ["fetch"]


class FakeContext:
    min_quota_pct = 15

    def __init__(self, target, *answers, left=80):
        self.target, self.answers, self.left, self.asked, self.enforced = target, list(answers), left, [], 0

    def quota(self):
        return self.left, None

    def now(self):
        return sgt(2, 12)

    def guard(self, _outputs):
        return self

    def enforce(self):
        self.enforced += 1

    def agent(self, prompt, **kw):
        self.asked.append((prompt, kw["conversation"]))
        result, text = self.answers.pop(0)
        if isinstance(result, Exception):
            raise result
        if text:
            self.target.write_text(text)
        return result

    def note(self, _label, _result):
        pass


OK = AgentResult(ok=True, reason="ok", conversation_id="c1")


def call(ctx):
    check = lambda _r: [] if ctx.target.read_text() == "good" else ["p2: '5 bp' has no source"]
    return ap.agent_stage(ctx, "desk", "PROMPT", [ctx.target], check)


def test_repair_continues_the_conversation_with_only_the_errors(tmp_path):
    ctx = FakeContext(tmp_path / "f", (OK, "bad"), (OK, "good"))
    call(ctx)
    prompt, conversation = ctx.asked[1]
    assert conversation == "c1" and "'5 bp' has no source" in prompt and "PROMPT" not in prompt and ctx.enforced == 2


def test_agent_problems_become_failures_or_waits(tmp_path):
    f = tmp_path / "f"
    refused = AgentResult(ok=True, reason="ok", refused=["write_file denied"])
    with pytest.raises(StageError, match="was not written"):
        call(FakeContext(f, *[(refused, None)] * 3))
    with pytest.raises(StageError, match="left after 2 repairs"):
        call(FakeContext(f, *[(OK, "bad")] * 3))
    with pytest.raises(Waiting, match="3%"):
        call(FakeContext(f, left=3))
    with pytest.raises(Waiting):
        call(FakeContext(f, (AgentResult(reason="quota exceeded", quota=True), None)))
    ctx = FakeContext(f, (RuntimeError("crash"), None))
    with pytest.raises(RuntimeError):
        call(ctx)
    assert ctx.enforced == 1  # the write lock also works after a crash


def test_agy_stream():
    lines = ['{"event":"init","conversation_id":"c3","init":{}}', "write_file requires approval; permission denied",
             '{"event":"result","result":{"status":"SUCCESS","structured_output":{"a":1},"usage":{"total_tokens":5}}}']
    r = parse_agy_stream(lines, 0)
    assert r.ok and r.conversation_id == "c3" and r.structured == {"a": 1} and len(r.refused) == 1
    r = parse_agy_stream(['{"event":"result","result":{"status":"ERROR","error":"weekly quota exceeded"}}'], 1)
    assert not r.ok and r.quota
    assert parse_agy_stream([], None).reason == "timed out" and not parse_agy_stream([], 0).ok


def test_alert_is_sent_once_but_repeated_if_sending_failed(tmp_path):
    sent, state = [], tmp_path / "alerts.json"

    def broken(_s, _b):
        raise OSError("mail server down")

    with pytest.raises(OSError):
        send_once("k", "s", "b", state=state, send=broken)
    assert send_once("k", "s", "b", state=state, send=lambda *a: sent.append(a))
    assert not send_once("k", "s", "b", state=state, send=lambda *a: sent.append(a)) and len(sent) == 1
