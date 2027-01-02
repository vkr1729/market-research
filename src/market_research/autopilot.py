"""The weekly edition from data to video: what runs, in which order, and what may fail."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any, Protocol
from zoneinfo import ZoneInfo

from .agent_io import AgentResult
from .stages import Outcome, Stage, StageError, Waiting

SGT = ZoneInfo("Asia/Singapore")
DESKS = ("equities", "rates", "credit-vol", "liquidity", "gold-metals", "global-macro")
MIN_DESKS = 4  # owner's decision: one or two desks may be missing


# ---------------- time ----------------
def edition_date(now: datetime) -> date | None:
    """Friday of the edition to work on. None between Monday 18:00 and Saturday 12:00 in Singapore."""
    local = now.astimezone(SGT)
    friday = local.date() - timedelta(days=(local.weekday() - 4) % 7)
    opens = datetime.combine(friday + timedelta(days=1), time(12), SGT)
    return friday if opens <= local < opens + timedelta(hours=54) else None


def cutoffs(friday: date) -> dict[str, datetime]:
    """Nothing new is started after these times. What is missing by then is left out, not waited for.

    YouTube limits reset at midnight Pacific time, which is Monday 15:00 or 16:00 in Singapore, so videos get until 17:00.
    """
    at = lambda days, h, m=0: datetime.combine(friday + timedelta(days=days), time(h, m), SGT)  # noqa: E731
    return {"desk": at(2, 18), "art": at(2, 21), "edition": at(2, 23, 30), "video": at(3, 17)}


# ---------------- the stages ----------------
class Work(Protocol):
    """One method per stage, plus the files each one reads and writes. Implemented over the existing repo functions."""

    def do(self, step: str, desk: str | None) -> dict | None: ...
    def reads(self, step: str, desk: str | None) -> Iterable[Path]: ...
    def writes(self, step: str, desk: str | None) -> Iterable[Path]: ...


def build_stages(work: Work, *, desks: tuple[str, ...] = DESKS, min_desks: int = MIN_DESKS, videos: bool = True) -> list[Stage]:
    def mk(step: str, desk: str | None = None, prefix: str = "desk", **kw: Any) -> Stage:
        return Stage(f"{prefix}:{desk}:{step}" if desk else step, lambda _c: work.do(step, desk),
                     reads=lambda _c: work.reads(step, desk), writes=lambda _c: work.writes(step, desk), **kw)

    out = [
        mk("fetch", cutoff="edition", max_attempts=20, retry_s=1800),          # late closes and outages: keep trying
        mk("story", needs=("fetch",), cutoff="edition", agent=True),
        mk("editor", needs=("story",), cutoff="edition", agent=True),
        mk("plan", needs=("editor",), cutoff="edition", agent=True),
    ]
    for d in desks:
        out += [
            mk("pack", d, needs=("fetch",), cutoff="desk", blocks="nothing"),
            mk("write", d, needs=(f"desk:{d}:pack", "plan"), cutoff="desk", blocks="nothing", agent=True),
            mk("review", d, needs=(f"desk:{d}:write",), cutoff="desk", blocks="nothing", agent=True),
        ]
    out.append(mk("edition", soft=tuple(f"desk:{d}:review" for d in desks), min_soft=min(min_desks, len(desks)),
                  needs=("plan",), cutoff="edition", agent=True))
    for d in desks:  # a desk that loses its diagrams keeps its essay
        out += [
            mk("board", d, needs=("edition", f"desk:{d}:review"), cutoff="art", blocks="nothing", agent=True),
            mk("diagrams", d, needs=(f"desk:{d}:board",), cutoff="art", blocks="nothing"),
        ]
    out += [
        mk("render", needs=("edition",), soft=tuple(f"desk:{d}:diagrams" for d in desks), cutoff="edition"),
        mk("browser", needs=("render",), cutoff="edition"),
        mk("publish", needs=("browser",), cutoff="edition"),
        mk("email", needs=("publish",), cutoff="video", blocks="nothing"),
    ]
    if not videos:
        return out
    for d in desks:
        v = {"prefix": "video", "cutoff": "video", "blocks": "video"}
        out += [
            mk("voice", d, needs=("publish", f"desk:{d}:diagrams"), keep=False, **v),
            mk("frames", d, needs=(f"video:{d}:voice",), agent=True, **v),
            mk("film", d, needs=(f"video:{d}:frames",), keep=False, **v),
            mk("upload", d, needs=(f"video:{d}:film",), max_attempts=6, **v),
        ]
    out += [
        mk("playlist", needs=("publish",), soft=tuple(f"video:{d}:upload" for d in desks), min_soft=1, cutoff="video", blocks="video"),
        mk("republish", needs=("playlist",), cutoff="video", blocks="video"),
    ]
    return out


# ---------------- one agent call with its checks ----------------
FIX = ("Your files were checked. Fix every problem below in the same files and change nothing else. "
       "If you cannot source a statement, delete it.\n\n{errors}")


def agent_stage(ctx: Any, label: str, prompt: str, outputs: list[Path], validate: Callable[[AgentResult], list[str]], *,
                model: str | None = None, timeout_s: int = 3600, schema: dict | None = None, fix_rounds: int = 2) -> AgentResult:
    """Run an agent, undo anything it changed outside `outputs`, check the result and let it repair its own work."""
    left, resets = ctx.quota()
    if left is not None and left < ctx.min_quota_pct:
        raise Waiting(f"agent quota is at {left}%", resets or ctx.now() + timedelta(hours=1), all_agents=True)
    guard = ctx.guard(set(outputs))
    conversation, ask, errors = None, prompt, []
    for n in range(fix_rounds + 1):
        try:
            res = ctx.agent(ask, label=f"{label} #{n + 1}", writable=outputs, model=model, timeout_s=timeout_s,
                            schema=schema, conversation=conversation)
        finally:
            guard.enforce()  # also after a crash or a timeout
        ctx.note(label, res)
        if res.quota:
            raise Waiting(res.reason, ctx.quota()[1] or ctx.now() + timedelta(hours=1), all_agents=True)
        if not res.ok:
            if "auto-denied tool permission" in res.reason and n < fix_rounds:
                conversation = None
                ask = (
                    "Your previous attempt was aborted by an auto-denied tool permission in headless mode. "
                    "Do NOT run ls, cat, sed, grep, wc, python, mr --help, pipes (|), redirects (>), or chained commands (&&, ;). "
                    "Use read_file/list_dir/find_by_name/grep_search for files, and only bare 'uv run mr <subcommand> ...' commands.\n\n"
                    f"{prompt}"
                )
                continue
            raise StageError("; ".join([res.reason, *res.refused[:3]]))
        errors = [f"{p.parent.name}/{p.name} was not written" for p in outputs if not p.is_file()] or validate(res)
        if not errors:
            return res
        conversation = res.conversation_id
        ask = FIX.format(errors="\n".join(f"- {e}" for e in errors[:40]))
        if not conversation:
            ask = f"{prompt}\n\n{ask}"
    raise StageError(f"{len(errors)} problem(s) left after {fix_rounds} repairs: " + "; ".join(errors[:5]))


# ---------------- what the owner hears about ----------------
def alerts(week: str, out: Outcome, desks: tuple[str, ...] = DESKS, videos: bool = True) -> list[tuple[str, str, str]]:
    """(key, subject, text). Nothing is reported while it may still succeed."""
    fix = "See the run report: uv run mr autopilot --status"
    why = lambda sid: root_cause(out, sid)  # noqa: E731
    if "publish" in out.gone:
        return [(f"{week}:failed", f"{week} was not published",
                 f"Last week's edition is still live.\nReason: {why('publish')}\n{fix}")]
    found = []
    if "publish" in out.done:
        missing = [d for d in desks if f"desk:{d}:review" in out.gone]
        if missing:
            found.append((f"{week}:desks", f"{week} is live without {', '.join(missing)}",
                          "\n".join(f"{d}: {why(f'desk:{d}:review')}" for d in missing) + f"\n{fix}"))
        final = all(f"video:{d}:upload" in out.done or f"video:{d}:upload" in out.gone for d in desks)
        lost = [d for d in desks if f"video:{d}:upload" in out.gone and d not in missing]
        if videos and final and lost:
            found.append((f"{week}:videos", f"{week}: no video for {', '.join(lost)}",
                          "\n".join(f"{d}: {why(f'video:{d}:upload')}" for d in lost) + f"\n{fix}"))
        for step_id, label in (("email", "weekly email"), ("playlist", "YouTube playlist"), ("republish", "video redeploy")):
            if step_id in out.gone:
                found.append((f"{week}:{step_id}", f"{week}: {label} failed",
                              f"Reason: {why(step_id)}\n{fix}"))
    return found


def root_cause(out: Outcome, sid: str) -> str:
    """Follow 'needs x' back to the stage that really failed."""
    seen = set()
    while sid not in seen and (reason := out.gone.get(sid, "")).startswith("needs "):
        seen.add(sid)
        sid = reason.removeprefix("needs ")
    return f"{sid}: {out.gone.get(sid, 'unknown')}"
