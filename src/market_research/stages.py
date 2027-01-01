"""Resumable stage engine for the weekly edition.

A stage is skipped when its *key* is unchanged. The key covers the stage's own version, the files no other stage
produces (prompts, config) and the recorded results of the stages it needs. It never covers live files that later
stages edit: the desk JSON is written by `write`, then edited by `edition` and `board`, so comparing live files
would make finished stages look stale.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

ENGINE_VERSION = 1
MAX_INTERRUPTS = 5  # power cuts and restarts do not use up attempts, but they are not free forever


class StageError(RuntimeError):
    """The stage failed. It is retried later until `max_attempts` is reached."""


class Waiting(Exception):
    """Nothing is wrong, but the stage cannot run yet. Does not count as an attempt."""

    def __init__(self, reason: str, resume_after: datetime, *, all_agents: bool = False):
        super().__init__(reason)
        self.reason, self.resume_after, self.all_agents = reason, resume_after, all_agents


def _nothing(_ctx: Any) -> Iterable[Path]:
    return ()


@dataclass(frozen=True)
class Stage:
    id: str                                                # "desk:rates:write"
    run: Callable[[Any], dict | None]
    needs: tuple[str, ...] = ()
    soft: tuple[str, ...] = ()                             # waited for, but allowed to fail
    min_soft: int = 0                                      # how many of `soft` must succeed
    cutoff: str = ""                                       # name of the time after which it is no longer started
    reads: Callable[[Any], Iterable[Path]] = _nothing      # files no stage produces: prompts, config, templates
    writes: Callable[[Any], Iterable[Path]] = _nothing     # never list a receipt (published.json) here: see _prepare
    keep: bool = True                                      # copy outputs so they can be restored; False for media
    blocks: str = "edition"                                # "edition" | "video" | "nothing"
    agent: bool = False                                    # waits when the agent quota is used up
    version: int = 1
    max_attempts: int = 3
    retry_s: int = 1800


@dataclass
class Outcome:
    done: list[str] = field(default_factory=list)
    waiting: dict[str, str] = field(default_factory=dict)
    failed: dict[str, str] = field(default_factory=dict)
    blocked: list[str] = field(default_factory=list)
    gone: dict[str, str] = field(default_factory=dict)     # will not finish in this job: failed, late, or needs one that is
    resume_after: datetime | None = None

    def finished(self, stages: list[Stage], blocks: str) -> bool:
        return all(s.id in self.done for s in stages if s.blocks == blocks)


def _sha(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _iso(ts: datetime) -> str:
    return ts.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse(ts: str) -> datetime:
    return datetime.strptime(ts, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def atomic_json(path: Path, obj: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, indent=1)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


class _Lost(Exception):
    """An output that a needed stage produced is gone and has no kept copy."""

    def __init__(self, stage_id: str):
        self.stage_id = stage_id


class Runner:
    def __init__(self, ctx: Any, stages: list[Stage], job_dir: Path, root: Path, *,
                 now: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
                 log: Callable[[str], None] = print, cutoffs: dict[str, datetime] | None = None):
        ids = [s.id for s in stages]
        if len(set(ids)) != len(ids):
            raise ValueError("duplicate stage id")
        for i, s in enumerate(stages):
            if missing := [n for n in (*s.needs, *s.soft) if n not in ids[:i]]:
                raise ValueError(f"{s.id} needs {missing}, which must come earlier in the list")
        self.ctx, self.stages, self.job_dir, self.root = ctx, stages, job_dir, root
        self.by_id = {s.id: s for s in stages}
        self.now, self.log = now, log
        self.cutoffs = cutoffs or {}
        self.path = job_dir / "stages.json"
        self.state: dict[str, Any] = {"engine": ENGINE_VERSION, "agents_until": None, "stages": {}}
        if self.path.exists():
            self.state = json.loads(self.path.read_text(encoding="utf-8"))
        for r in self.state["stages"].values():
            if r["state"] == "running":  # the process died during this stage
                r["interrupts"] = r.get("interrupts", 0) + 1
                r["attempts"] = max(0, r["attempts"] - 1)
                r["state"] = "failed" if r["interrupts"] > MAX_INTERRUPTS else "pending"
                r["reason"] = "interrupted"

    # ---- records and keys
    def rec(self, sid: str) -> dict:
        return self.state["stages"].setdefault(sid, {"state": "pending", "attempts": 0, "outputs": {}})

    def _save(self) -> None:
        atomic_json(self.path, self.state)

    def _rel(self, p: Path) -> str:
        return Path(os.path.abspath(p)).relative_to(os.path.abspath(self.root)).as_posix()

    def key(self, st: Stage) -> str:
        reads = [[self._rel(p), _sha(p) if p.is_file() else "missing"] for p in st.reads(self.ctx)]
        needs = [[n, self.rec(n).get("digest")] for n in st.needs]
        needs += [[n, self.rec(n).get("digest") if self.ok(n) else None] for n in st.soft]
        raw = json.dumps([ENGINE_VERSION, st.id, st.version, sorted(reads), needs])
        return hashlib.sha256(raw.encode()).hexdigest()

    def ok(self, sid: str) -> bool:
        """Done with the current inputs, and so is everything it needs."""
        st, r = self.by_id[sid], self.rec(sid)
        return r["state"] == "done" and all(self.ok(n) for n in st.needs) and r.get("key") == self.key(st)

    # ---- files
    def _artifact(self, sid: str, rel: str) -> Path:
        return self.job_dir / "artifacts" / re.sub(r"[^A-Za-z0-9_.-]", "_", sid) / rel

    def _put_away(self, sid: str, path: Path) -> None:
        """Move a file that must not be used. The version from before this job is kept in `backup`, once."""
        rel = self._rel(path)
        first = self.by_id[sid].keep and not self.rec(sid).get("started") and not (self.job_dir / "backup" / rel).exists()
        dest = self.job_dir / ("backup" if first else "left_out") / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        os.replace(path, dest)

    def _prepare(self, st: Stage, gone: Iterable[str] = ()) -> None:
        """Put shared files back to the last good version made before this stage, and clear leftovers.

        Leftovers are this stage's own earlier outputs, and anything from stages that will not finish: a desk that
        failed, or last week's copy of a desk that never started, must not end up on the page.
        """
        owner: dict[str, str] = {}
        for s in self.stages[: self.stages.index(st)]:
            if self.ok(s.id):
                owner.update(dict.fromkeys(self.rec(s.id)["outputs"], s.id))
        needed = {rel for n in (*st.needs, *st.soft) if self.ok(n) for rel in self.rec(n)["outputs"]}
        for rel, sid in owner.items():
            dest, want = self.root / rel, self.rec(sid)["outputs"][rel]
            keep = self.by_id[sid].keep
            if not keep and rel not in needed:
                continue  # media that nothing needs any more may have been pruned
            if dest.is_file() and _sha(dest) == want:
                continue
            src = self._artifact(sid, rel)
            if not keep or not src.is_file():
                raise _Lost(sid)
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dest)
        before = {s.id for s in self.stages[: self.stages.index(st)]}
        for sid in [st.id, *(g for g in gone if g in before)]:
            for p in list(self.by_id[sid].writes(self.ctx)):
                if self._rel(p) not in owner and p.is_file():
                    self._put_away(sid, p)

    def _record_outputs(self, st: Stage, r: dict) -> None:
        r["outputs"] = {}
        for p in st.writes(self.ctx):
            if not p.is_file():
                raise StageError(f"expected output missing: {self._rel(p)}")
            rel = self._rel(p)
            r["outputs"][rel] = _sha(p)
            if st.keep:
                dest = self._artifact(st.id, rel)
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(p, dest)
        raw = json.dumps(sorted(r["outputs"].items())) if r["outputs"] else r["key"]
        r["digest"] = hashlib.sha256(raw.encode()).hexdigest()

    # ---- owner controls
    def reset(self, sid: str) -> None:
        """Run this stage again (`mr autopilot --from STAGE`). Later stages rerun only if its result changes."""
        self.rec(sid).update(state="pending", attempts=0, interrupts=0, reason="reset by owner", resume_after=None)
        self._save()

    def adopt(self, sid: str) -> None:
        """Accept the files on disk as this stage's result, after a repair by hand."""
        st, r = self.by_id[sid], self.rec(sid)
        r["key"] = self.key(st)
        self._record_outputs(st, r)
        r.update(state="done", reason="adopted by owner", resume_after=None, finished=_iso(self.now()))
        self._save()

    # ---- main loop
    def run(self) -> Outcome:
        for _ in range(len(self.stages) + 1):  # each pass can repair at most one lost file owner
            try:
                return self._pass()
            except _Lost as exc:
                self.log(f"{exc.stage_id}: output is gone, running it again")
                self.rec(exc.stage_id).update(state="pending", attempts=0, reason="output missing")
                self._save()
        raise StageError("outputs keep disappearing; see stages.json")

    def _pass(self) -> Outcome:
        out = Outcome()
        for st in self.stages:
            r, now = self.rec(st.id), self.now()
            if self.ok(st.id):
                out.done.append(st.id)
                continue
            if lost := [n for n in st.needs if n in out.gone]:
                out.gone[st.id] = f"needs {lost[0]}"
                continue
            if not all(n in out.done for n in st.needs) or not all(n in out.done or n in out.gone for n in st.soft):
                out.blocked.append(st.id)
                continue
            if (have := sum(n in out.done for n in st.soft)) < st.min_soft:
                out.failed[st.id] = out.gone[st.id] = f"only {have} of {len(st.soft)} are ready, {st.min_soft} needed"
                continue
            key = self.key(st)
            if r.get("key") != key:  # new inputs deserve a clean slate
                r.update(key=key, attempts=0, interrupts=0, state="pending", resume_after=None)
            if r["state"] == "failed" or r["attempts"] >= st.max_attempts:
                r["state"] = "failed"
                out.failed[st.id] = out.gone[st.id] = r.get("reason", "")
                continue
            if st.cutoff in self.cutoffs and now >= self.cutoffs[st.cutoff]:
                out.gone[st.id] = f"not finished in time ({r.get('reason') or 'never started'})"
                continue
            until = [_parse(t) for t in (r.get("resume_after"), self.state["agents_until"] if st.agent else None) if t]
            if until and max(until) > now:
                self._wait(out, st, r.get("reason", "") if r.get("resume_after") else "agent quota", max(until))
                continue
            self._prepare(st, out.gone)
            r.update(state="running", attempts=r["attempts"] + 1, started=_iso(now), reason="", resume_after=None)
            self._save()
            self.log(f"{st.id}: start (attempt {r['attempts']})")
            try:
                info = st.run(self.ctx) or {}
                self._record_outputs(st, r)
            except Waiting as exc:
                r.update(state="waiting", attempts=r["attempts"] - 1, reason=exc.reason, resume_after=_iso(exc.resume_after))
                if exc.all_agents:
                    self.state["agents_until"] = _iso(exc.resume_after)
                self._wait(out, st, exc.reason, exc.resume_after)
            except Exception as exc:  # noqa: BLE001 — one stage must not take down the others
                reason = f"{type(exc).__name__}: {exc}"[:1500]
                if r["attempts"] >= st.max_attempts:
                    r.update(state="failed", reason=reason)
                    out.failed[st.id] = out.gone[st.id] = reason
                else:
                    due = self.now() + timedelta(seconds=st.retry_s)
                    r.update(state="waiting", reason=reason, resume_after=_iso(due))
                    self._wait(out, st, reason, due)
                self.log(f"{st.id}: {reason}")
            else:
                r.update(state="done", finished=_iso(self.now()), info=info)
                out.done.append(st.id)
                self.log(f"{st.id}: done")
            self._save()
        self._save()
        return out

    @staticmethod
    def _wait(out: Outcome, st: Stage, reason: str, until: datetime) -> None:
        out.waiting[st.id] = reason
        out.resume_after = min(filter(None, (out.resume_after, until)))
