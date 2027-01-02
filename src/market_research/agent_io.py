"""Read what a headless `agy` run reported. Exit code 0 proves nothing: a refused tool call also exits 0."""

from __future__ import annotations

import json
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

QUOTA_RE = re.compile(r"quota|resource[_ ]exhausted|usage limit|rate limit|limit (?:reached|exceeded)|\b429\b", re.I)
REFUSED_RE = re.compile(r"(?:permission|approval)[^\n]{0,80}(?:denied|required|refused)|auto-?denied|denied by", re.I)


@dataclass
class AgentResult:
    ok: bool = False
    reason: str = "no result event"
    conversation_id: str | None = None
    structured: Any = None
    usage: dict[str, int] = field(default_factory=dict)
    refused: list[str] = field(default_factory=list)
    quota: bool = False
    tools: int = 0


def parse_agy_stream(lines: Iterable[str], exit_code: int | None = 0) -> AgentResult:
    """`lines` is the merged stdout and stderr that `run_agent` already writes to agent.log."""
    res, plain = AgentResult(), []
    for line in lines:
        try:
            ev = json.loads(line)
        except ValueError:
            ev = None
        if not isinstance(ev, dict):  # stderr: permission notices and errors are plain text
            if text := line.strip():
                plain.append(text)
                if REFUSED_RE.search(text):
                    res.refused.append(text[:300])
            continue
        kind = ev.get("event")
        if kind == "init":
            res.conversation_id = ev.get("conversation_id") or res.conversation_id
        elif kind == "step_update":
            step = ev.get("step_update") or {}
            if step.get("step_type") == "tool" and step.get("state") in ("DONE", "ERROR"):
                if step.get("state") == "DONE":
                    res.tools += 1
                err = (step.get("tool_info") or {}).get("error")
                msg = f"{step.get('tool_name')}: {(err or {}).get('message', '')}" if isinstance(err, dict) else ""
                if msg and REFUSED_RE.search(msg):
                    res.refused.append(msg[:300])
        elif kind == "result":
            body = ev.get("result") if isinstance(ev.get("result"), dict) else {}
            res.conversation_id = body.get("conversation_id") or res.conversation_id
            res.structured, res.usage = body.get("structured_output"), body.get("usage") or {}
            for da in body.get("denied_actions") or []:
                if isinstance(da, dict):
                    res.refused.append(f"denied_action: {da.get('action') or da.get('display_name') or 'unknown'}")
            status, err = body.get("status"), str(body.get("error") or "")
            res.ok = status == "SUCCESS"
            res.reason = "ok" if res.ok else f"{status}: {err}"[:500]
    aborted_denied = any("no output produced" in ln.lower() and "auto-denied" in ln.lower() for ln in plain)
    if exit_code != 0:
        res.ok = False
        if res.reason in ("ok", "no result event"):
            res.reason = "timed out" if exit_code is None else f"exit code {exit_code}: {' | '.join(plain[-3:])}"[:500]
    elif aborted_denied and res.ok:
        res.ok = False
        detail = ", ".join(res.refused[:3]) or "permission denied"
        res.reason = f"aborted: auto-denied tool permission in headless mode ({detail})"[:500]
    res.quota = not res.ok and bool(QUOTA_RE.search(res.reason))
    return res
