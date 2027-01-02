"""Autopilot runner: connects `stages.py` and `autopilot.py` to the existing repo functions."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tomllib
from collections.abc import Iterable
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pandas as pd

from . import autopilot as ap
from . import check as check_mod
from . import desks as desks_mod
from . import doctor, jobs, metrics, notify, publish, render
from .agent_io import AgentResult
from .stages import Outcome, Runner, StageError, Waiting, atomic_json
from .video import context_pack, storyboard_check

ROOT = jobs.ROOT
REPORTS = jobs.REPORTS
CONFIG_PATH = ROOT / "config" / "autopilot.toml"
PROMPTS = ROOT / "prompts"


def load_config(path: Path | None = None) -> dict[str, Any]:
    p = CONFIG_PATH if path is None else path
    raw = tomllib.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    auto = {"mode": "shadow", "min_desks": 4, "min_quota_pct": 15} | raw.get("autopilot", {})
    models = {"writer": "", "reviewer": "gemini-helium-medium", "fast": ""} | raw.get("models", {})
    video = {
        "enabled": False,
        "alert_at_sgd": [8.00, 12.50],
        "max_takes": 3,
        "default_plate": "atrium_dawn",
        "plates": {},
    } | raw.get("video", {})
    return {"autopilot": auto, "models": models, "video": video}


HEADLESS_RULES = (
    "HEADLESS EXECUTION & QUOTA RULES:\n"
    "- Never run ls, cat, sed, grep, wc, python, mr --help, pipes (|), redirects (>), or chained commands (&&, ;). "
    "Any unapproved shell command immediately aborts your turn.\n"
    "- Use read_file/list_dir/find_by_name/grep_search for files. Do NOT page through snapshot.json (27k lines) — "
    "read {FACTS_PATH} and the desk's context_pack.json instead, and use bare `uv run mr lookup <ref1> <ref2> ... --asof <ASOF>` "
    "for any specific snapshot.json path or array index.\n"
    "- Do NOT read files under src/ — rely on `mr check` / `mr desk-check` error messages.\n"
    "- Only bare commands like `uv run mr lookup ...`, `uv run mr check ...`, `uv run mr desk-check ...`, "
    "`uv run mr video-check ...`, `uv run mr resolve ...`, and `uv run mr facts ...` are allowed.\n"
    "- Quota discipline: keep web searches focused. During evidence reviews, do NOT search the web for `figure` claims "
    "(already recomputed by Python in the prompt) or for `news`/`news_figure` claims already marked `link=verified` "
    "unless checking a date or causal claim."
)


class AgentContext:
    """Context object expected by `autopilot.agent_stage`."""

    def __init__(self, job_id: str, account: str, *, accounts: Iterable[str] | None = None,
                 min_quota_pct: int = 15, default_model: str | None = None, facts_path: str = ""):
        self.job_id = job_id
        acct_list = [a for a in (accounts or [account]) if a]
        self.accounts: tuple[str, ...] = tuple(dict.fromkeys(acct_list or [account]))
        self.account = self.accounts[0]
        self.min_quota_pct = min_quota_pct
        self.default_model = default_model
        self.facts_path = facts_path
        self.notes: list[dict[str, Any]] = []

    def quota(self) -> tuple[float | None, datetime | None]:
        best_wait: tuple[float, datetime | None] | None = None
        for acct in (self.account, *(a for a in self.accounts if a != self.account)):
            pct, reset = doctor.query_agy_quota(acct)
            if pct is None or pct >= self.min_quota_pct:
                self.account = acct
                return pct, reset
            if best_wait is None or (reset is not None and (best_wait[1] is None or reset < best_wait[1])):
                best_wait = (pct, reset)
        return best_wait if best_wait is not None else (None, None)

    def now(self) -> datetime:
        return datetime.now(timezone.utc)

    def guard(self, outputs: set[Path]) -> jobs.Guard:
        return jobs.Guard(self.job_id, set(outputs))

    def _with_headless_rules(self, prompt: str, conversation: str | None) -> str:
        if conversation:
            return prompt
        hint = self.facts_path or "reports/<WEEK>/facts.txt"
        return f"{prompt}\n\n{HEADLESS_RULES.format(FACTS_PATH=hint)}"

    def agent(self, prompt: str, *, label: str, writable: list[Path], model: str | None = None,
              timeout_s: int = 3600, schema: dict | None = None, conversation: str | None = None) -> AgentResult:
        settings = jobs.agy_settings(writable)
        tried: set[str] = set()
        eff_prompt = self._with_headless_rules(prompt, conversation)
        res = AgentResult()
        while True:
            acct = self.account
            tried.add(acct)
            res = jobs.run_agent_full(
                self.job_id, "agy", eff_prompt, acct, label, model or self.default_model,
                timeout_s=timeout_s, settings=settings, conversation=conversation if acct == self.account and len(tried) == 1 else None,
                json_schema=schema,
            )
            if not res.quota:
                return res
            nxt = next((a for a in self.accounts if a not in tried), None)
            if nxt is None:
                return res
            pct, _ = doctor.query_agy_quota(nxt)
            if pct is not None and pct < self.min_quota_pct:
                return res
            self.account = nxt
            conversation = None
            eff_prompt = self._with_headless_rules(prompt, None)
            jobs._log(self.job_id, f"{label}: quota hit on {acct}; failing over to {nxt}")

    def note(self, label: str, res: AgentResult) -> None:
        self.notes.append({"label": label, "ok": res.ok, "tools": res.tools, "usage": res.usage, "refused": res.refused})


def _check_verdicts(structured: Any, expected_ids: set[str]) -> list[dict[str, Any]]:
    if not isinstance(structured, dict) or not isinstance(structured.get("verdicts"), list):
        raise StageError("evidence reviewer returned invalid JSON shape")
    verdicts: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for item in structured["verdicts"]:
        if not isinstance(item, dict):
            raise StageError("evidence reviewer verdict entry must be an object")
        cid = str(item.get("claim_id") or "")
        verdict = str(item.get("verdict") or "")
        if verdict not in ("supported", "overstated", "contradicted", "not_found"):
            raise StageError(f"evidence reviewer invalid verdict {verdict!r} for {cid!r}")
        verdicts.append(item)
        if cid:
            seen_ids.add(cid)
    missing = sorted(expected_ids - seen_ids)
    if missing:
        raise StageError("evidence reviewer skipped claim id(s): " + ", ".join(missing))
    return verdicts


def _guarded_agent(
    ctx: AgentContext,
    prompt: str,
    *,
    label: str,
    writable: list[Path],
    model: str | None = None,
    schema: dict | None = None,
    conversation: str | None = None,
) -> AgentResult:
    """Call `ctx.agent` with quota pre-check, `Waiting` on quota errors, and `Guard.enforce()` in `finally`."""
    if hasattr(ctx, "quota"):
        left, reset = ctx.quota()
        min_q = getattr(ctx, "min_quota_pct", 15)
        if left is not None and left < min_q:
            wait_until = reset or (ctx.now() + timedelta(minutes=30))
            raise Waiting(f"agent quota {left:.1f}% < {min_q}%", wait_until, all_agents=True)
    guard = ctx.guard(set(writable)) if hasattr(ctx, "guard") else None
    try:
        res = ctx.agent(prompt, label=label, writable=writable, model=model, schema=schema, conversation=conversation)
    finally:
        if guard is not None:
            guard.enforce()
    ctx.note(label, res)
    if getattr(res, "quota", False):
        reset = ctx.quota()[1] if hasattr(ctx, "quota") else None
        wait_until = reset or (ctx.now() + timedelta(minutes=30))
        raise Waiting(f"{label}: agent quota reached", wait_until, all_agents=True)
    return res


def _build_precheck_summary(
    claims: list[dict[str, Any]],
    snapshot: dict[str, Any],
    links_cache: dict[str, Any],
    target_ids: set[str] | None = None,
) -> str:
    """Compact deterministic verification table injected into reviewer prompts to avoid paging snapshot.json / re-searching verified links."""
    import functools
    from . import evidence
    from .video.script_check import _lookup_ref

    lookup = functools.partial(_lookup_ref, snapshot)
    lines: list[str] = []
    for c in claims:
        cid = str(c.get("id") or "")
        if target_ids is not None and cid not in target_ids:
            continue
        kind = str(c.get("kind") or "")
        span = str(c.get("span") or "")[:90]
        if kind == "figure":
            calc = c.get("calc") if isinstance(c.get("calc"), dict) else {}
            try:
                val = evidence.compute(calc, lookup)
                lines.append(f"- [{cid} fig OK] {c.get('where')}: {span!r} -> {val:.4g} ({calc.get('op')} {calc.get('args')})")
            except ValueError as exc:
                lines.append(f"- [{cid} fig ERR] {c.get('where')}: {span!r} -> {exc}")
        elif kind in ("news", "news_figure"):
            url = str(c.get("url") or "")
            quote = str(c.get("quote") or "")
            hit = links_cache.get(f"{url}|{quote}")
            st = str(hit.get("status")) if isinstance(hit, dict) else "unchecked"
            lines.append(f"- [{cid} {kind} link={st}] {c.get('where')}: {span!r} | {c.get('source_name')} {c.get('published')} | quote={quote!r}")
        elif kind == "cause":
            lines.append(f"- [{cid} cause {c.get('strength')}] {c.get('where')}: {span!r} | support={c.get('support')}")
    return "\n".join(lines) if lines else "(none)"


def _review_desk_evidence(
    ctx: AgentContext,
    w: Path,
    desk: str,
    *,
    writer_model: str | None = None,
    reviewer_model: str | None = None,
    fast_model: str | None = None,
    link_checker: Any = None,
) -> dict[str, Any]:
    """Run deterministic audit, safe link checks, independent review, one repair round, and deletion fallback."""
    from . import evidence

    desk_path = w / "desks" / f"{desk}.json"
    ev_path = w / "evidence" / f"{desk}.json"
    links_path = w / "evidence" / f"{desk}.links.json"
    review_path = w / "evidence" / f"{desk}.review.json"
    scoped_model = fast_model or reviewer_model
    errs = desks_mod.check_desk(w, desk)[0]
    if errs:
        raise StageError("; ".join(errs[:5]))
    if not ev_path.is_file() or not (PROMPTS / "evidence_review.md").is_file():
        if not links_path.is_file():
            atomic_json(links_path, {})
        atomic_json(review_path, {"desk_id": desk, "verdicts": [], "link_errors": []})
        return {"reviewed": "desk-check", "reviewer_model": reviewer_model}

    schema_path = PROMPTS / "evidence_review.schema.json"
    schema = json.loads(schema_path.read_text(encoding="utf-8")) if schema_path.is_file() else None
    _, doubts = desks_mod.audit_desk_file(w, desk)
    link_fn = link_checker or desks_mod.check_desk_links
    link_errs, link_warns = link_fn(w, desk)
    if not links_path.is_file():
        atomic_json(links_path, {})

    def _load_claims() -> list[dict[str, Any]]:
        raw = json.loads(ev_path.read_text(encoding="utf-8"))
        return [c for c in (raw.get("claims") or []) if isinstance(c, dict)] if isinstance(raw, dict) else []

    def _load_snap() -> dict[str, Any]:
        sp = w / "snapshot.json"
        try:
            data = json.loads(sp.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, json.JSONDecodeError):
            return {}

    def _load_links() -> dict[str, Any]:
        try:
            data = json.loads(links_path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, json.JSONDecodeError):
            return {}

    def _reports_rel(reports_dir: Path) -> str:
        try:
            return reports_dir.resolve().relative_to(ROOT.resolve()).as_posix()
        except ValueError:
            return str(reports_dir)

    rel_rep = _reports_rel(w.parent)

    def _build_prompt(
        target_ids: list[str] | None,
        extra_doubts: list[str],
        *,
        claims_now: list[dict[str, Any]],
        missing_to_check: list[dict[str, Any]] | None = None,
    ) -> str:
        tmpl = (PROMPTS / "evidence_review.md").read_text(encoding="utf-8")
        snap_now = _load_snap()
        asof_str = str(snap_now.get("asof") or "")
        doubt_txt = "\n".join(f"- {d}" for d in extra_doubts) if extra_doubts else "none"
        prompt = (
            tmpl.replace("{DESK}", desk)
            .replace("{WEEK}", w.name)
            .replace("{ASOF}", asof_str)
            .replace("{DOUBTS}", doubt_txt)
        )
        if rel_rep != "reports":
            prompt = prompt.replace(f"reports/{w.name}", f"{rel_rep}/{w.name}")
        precheck = _build_precheck_summary(
            claims_now, snap_now, _load_links(), set(target_ids) if target_ids is not None else None
        )
        prompt += (
            "\n\n## Pre-verified claim summary (do NOT page snapshot.json or search_web for fig OK / link=verified unless checking date or causal strength)\n"
            + precheck
        )
        if target_ids is not None:
            prompt += "\n\nReview ONLY these changed claim ids: " + (", ".join(target_ids) if target_ids else "(none — check only the missing items listed below)")
        if missing_to_check:
            mlines = [f"- {m.get('reason', '')}" for m in missing_to_check]
            prompt += (
                "\n\nCheck ONLY whether each previously flagged `missing` item below is now removed or backed by a claim "
                "(return `claim_id: \"missing\"` with `verdict: \"supported\"` if resolved, or `\"not_found\"` if still present & unsourced):\n"
                + "\n".join(mlines)
            )
        return prompt

    claims = _load_claims()
    expected_ids = {str(c.get("id")) for c in claims if c.get("id")}
    res = _guarded_agent(
        ctx,
        _build_prompt(None, [*doubts, *link_warns], claims_now=claims),
        label=f"{desk}:review",
        writable=[],
        model=reviewer_model,
        schema=schema,
        conversation=None,
    )
    if not res.ok:
        raise StageError(f"evidence reviewer failed: {res.reason}")
    verdicts = _check_verdicts(res.structured, expected_ids)
    verdict_map: dict[str, dict[str, Any]] = {}
    missing_items: list[dict[str, Any]] = []
    for v in verdicts:
        cid = str(v.get("claim_id") or "")
        if cid == "missing" and v["verdict"] != "supported":
            missing_items.append(v)
        elif cid:
            verdict_map[cid] = v
    atomic_json(review_path, {"desk_id": desk, "verdicts": verdicts, "link_errors": link_errs})

    def _bad_list(v_list: list[dict[str, Any]], l_errs: list[str]) -> list[dict[str, Any]]:
        out = [v for v in v_list if v["verdict"] != "supported"]
        for err in l_errs:
            cid = err.split(":", 1)[0].strip()
            out.append({"claim_id": cid, "verdict": "not_found", "reason": err, "evidence_url": "", "suggested_text": ""})
        return out

    failing = _bad_list(verdicts, link_errs)
    repaired = False
    deleted = False
    if failing:
        repaired = True
        before_desk = json.loads(desk_path.read_text(encoding="utf-8"))
        before_blocks = evidence.blocks(before_desk)
        before_claims = {str(c.get("id")): c for c in claims if c.get("id")}
        repair_lines = [
            f"- {f['claim_id']} ({f['verdict']}): {f.get('reason', '')} | suggested: {f.get('suggested_text', '')!r}"
            for f in failing
        ]
        repair_prompt = (
            f"Repair the failing claims in `{rel_rep}/{w.name}/desks/{desk}.json` and "
            f"`{rel_rep}/{w.name}/evidence/{desk}.json`.\n\nFailing items:\n"
            + "\n".join(repair_lines)
        )
        rep_res = _guarded_agent(
            ctx, repair_prompt, label=f"{desk}:repair", writable=[desk_path, ev_path], model=writer_model
        )
        if not rep_res.ok:
            raise StageError(f"evidence repair failed: {rep_res.reason}")
        errs = desks_mod.check_desk(w, desk)[0]
        if errs:
            raise StageError("after repair: " + "; ".join(errs[:5]))
        _, doubts_after = desks_mod.audit_desk_file(w, desk)
        link_errs, link_warns = link_fn(w, desk)

        after_desk = json.loads(desk_path.read_text(encoding="utf-8"))
        after_blocks = evidence.blocks(after_desk)
        after_claims = _load_claims()
        after_by_id = {str(c.get("id")): c for c in after_claims if c.get("id")}
        failing_ids = {str(f.get("claim_id")) for f in failing if f.get("claim_id") and f.get("claim_id") != "missing"}
        changed_ids = sorted(
            cid for cid, c in after_by_id.items()
            if cid not in before_claims
            or before_claims[cid] != c
            or before_blocks.get(str(c.get("where") or "")) != after_blocks.get(str(c.get("where") or ""))
        )
        recheck_ids = sorted(set(changed_ids) | (failing_ids & set(after_by_id)))
        # Keep round-1 supported verdicts; re-review only changed claims and any prior missing items.
        if changed_ids or missing_items:
            rr_res = _guarded_agent(
                ctx,
                _build_prompt(changed_ids, [*doubts_after, *link_warns], claims_now=after_claims, missing_to_check=missing_items or None),
                label=f"{desk}:review2",
                writable=[],
                model=scoped_model,
                schema=schema,
                conversation=None,
            )
            if not rr_res.ok:
                raise StageError(f"evidence re-review failed: {rr_res.reason}")
            rr_verdicts = _check_verdicts(rr_res.structured, set(changed_ids))
            missing_items = [
                v for v in rr_verdicts if str(v.get("claim_id")) == "missing" and v["verdict"] != "supported"
            ]
            for v in rr_verdicts:
                cid = str(v.get("claim_id") or "")
                if cid and cid != "missing":
                    verdict_map[cid] = v
        verdict_map = {cid: v for cid, v in verdict_map.items() if cid in after_by_id}
        merged_verdicts = list(verdict_map.values()) + missing_items
        atomic_json(review_path, {"desk_id": desk, "verdicts": merged_verdicts, "link_errors": link_errs})

        still_bad = _bad_list(merged_verdicts, link_errs)
        seen_bad = {str(x.get("claim_id")) for x in still_bad}
        for cid in sorted(recheck_ids):
            v = verdict_map.get(cid)
            if v and v["verdict"] != "supported" and cid not in seen_bad:
                still_bad.append(v)
        if still_bad:
            deleted = True
            del_ids = {str(x.get("claim_id")) for x in still_bad if x.get("claim_id") and x.get("claim_id") != "missing"}
            del_spans = []
            for cid in del_ids:
                src = after_by_id.get(cid) or before_claims.get(cid) or {}
                del_spans.append((str(src.get("where") or ""), str(src.get("span") or "")))
            del_lines = [f"- {x['claim_id']}: {x.get('reason', '')}" for x in still_bad]
            del_prompt = (
                f"These claims still failed review after one repair. Delete the offending sentences from "
                f"`{rel_rep}/{w.name}/desks/{desk}.json` and remove their entries from "
                f"`{rel_rep}/{w.name}/evidence/{desk}.json`:\n" + "\n".join(del_lines)
            )
            del_res = _guarded_agent(
                ctx, del_prompt, label=f"{desk}:delete", writable=[desk_path, ev_path], model=scoped_model
            )
            if not del_res.ok:
                raise StageError(f"evidence deletion step failed: {del_res.reason}")
            errs = desks_mod.check_desk(w, desk)[0]
            if errs:
                raise StageError("after deletion: " + "; ".join(errs[:5]))
            link_errs_final, _link_warns_final = link_fn(w, desk)
            if link_errs_final:
                raise StageError("after deletion link errors: " + "; ".join(link_errs_final[:5]))
            final_desk = json.loads(desk_path.read_text(encoding="utf-8"))
            final_blocks = evidence.blocks(final_desk)
            final_claims = _load_claims()
            final_ids = {str(c.get("id")) for c in final_claims if c.get("id")}
            leftover = sorted(del_ids & final_ids)
            if leftover:
                raise StageError("failing claim(s) still present after deletion: " + ", ".join(leftover))
            leftover_spans = [sp for wh, sp in del_spans if len(sp) >= 12 and sp in final_blocks.get(wh, "")]
            if leftover_spans:
                raise StageError("failing claim text still present after deletion: " + ", ".join(repr(s) for s in leftover_spans))
            remaining_missing = [x for x in still_bad if x.get("claim_id") == "missing"]
            if remaining_missing:
                mlines = [f"- {m.get('reason', '')}" for m in remaining_missing]
                chk_prompt = (
                    f"Read `{rel_rep}/{w.name}/desks/{desk}.json` and `{rel_rep}/{w.name}/evidence/{desk}.json`. "
                    "Do NOT call search_web and do NOT re-audit unrelated claims. "
                    "For each previously flagged `missing` item below, return `claim_id: \"missing\"` with "
                    "`verdict: \"supported\"` if the offending sentence was removed or is now backed by a claim, "
                    "or `verdict: \"not_found\"` if the exact unsourced sentence is still present:\n"
                    + "\n".join(mlines)
                )
                chk = _guarded_agent(
                    ctx,
                    chk_prompt,
                    label=f"{desk}:review3",
                    writable=[],
                    model=scoped_model,
                    schema=schema,
                    conversation=None,
                )
                if not chk.ok:
                    raise StageError(f"post-deletion review failed: {chk.reason}")
                final_v = _check_verdicts(chk.structured, set())
                unresolved = [v for v in final_v if v["verdict"] != "supported"]
                kept_verdicts = [v for v in verdict_map.values() if v.get("claim_id") in final_ids] + unresolved
                atomic_json(review_path, {"desk_id": desk, "verdicts": kept_verdicts, "link_errors": link_errs_final})
                if unresolved:
                    raise StageError("unsourced claim still present after deletion: " + "; ".join(str(u.get("reason", ""))[:120] for u in unresolved[:3]))
            else:
                kept_verdicts = [v for v in verdict_map.values() if v.get("claim_id") in final_ids]
                atomic_json(review_path, {"desk_id": desk, "verdicts": kept_verdicts, "link_errors": link_errs_final})
    return {
        "reviewed": "evidence",
        "reviewer_model": reviewer_model,
        "claims": len(_load_claims()),
        "repaired": repaired,
        "deleted": deleted,
    }


def _validate_overview(path: Path, week: str, asof: str, snapshot: dict | None = None,
                       watch_path: Path | None = None) -> list[str]:
    try:
        ov = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return [f"overview.json invalid JSON: {exc}"]
    if not isinstance(ov, dict):
        return ["overview.json must be an object"]
    errs: list[str] = []
    for key in ("week", "asof", "headline", "lede", "bullets", "why_it_matters", "event_owners", "desk_angles"):
        if key not in ov or ov[key] in (None, ""):
            errs.append(f"overview.json missing {key!r}")
    if ov.get("week") and ov["week"] != week:
        errs.append(f"overview.json week {ov['week']!r} != {week!r}")
    if ov.get("asof") and ov["asof"] != asof:
        errs.append(f"overview.json asof {ov['asof']!r} != {asof!r}")
    bullets = ov.get("bullets")
    if not isinstance(bullets, list) or len(bullets) != 3:
        errs.append("overview.json bullets must contain exactly 3 items")
    owners = ov.get("event_owners")
    if isinstance(owners, dict):
        bad_owners = [f"{k}:{v}" for k, v in owners.items() if v not in ap.DESKS]
        if bad_owners:
            errs.append("overview.json unknown event_owners desk: " + ", ".join(bad_owners))
    wa = ov.get("week_ahead")
    if wa is not None:
        if not isinstance(wa, list):
            errs.append("overview.json week_ahead must be a list")
        elif snapshot is not None:
            raw_wa = snapshot.get("week_ahead")
            events = raw_wa.get("events", []) if isinstance(raw_wa, dict) else (raw_wa or [])
            known_ids = {
                str(ev.get("id")) for ev in events
                if isinstance(ev, dict) and ev.get("id")
            }
            watch_levels: dict[str, list[float]] = {}
            if watch_path is not None and watch_path.is_file():
                try:
                    wdata = json.loads(watch_path.read_text(encoding="utf-8"))
                    for it in (wdata.get("items") or []) if isinstance(wdata, dict) else []:
                        if isinstance(it, dict) and it.get("key") and isinstance(it.get("level"), (int, float)):
                            watch_levels.setdefault(str(it["key"]), []).append(float(it["level"]))
                except (OSError, json.JSONDecodeError):
                    pass
            inst_by_key = {
                str(r.get("key")): r for r in (snapshot.get("instruments") or [])
                if isinstance(r, dict) and r.get("key")
            }
            for idx, item in enumerate(wa):
                if not isinstance(item, dict):
                    errs.append(f"overview.json week_ahead[{idx}] must be an object")
                    continue
                eid = str(item.get("event_id") or "")
                if eid and eid not in known_ids:
                    errs.append(f"overview.json week_ahead[{idx}] unknown event_id {eid!r}")
                lvl = item.get("level")
                wkey = str(item.get("level_key") or item.get("key") or item.get("watch_key") or "")
                if wkey and isinstance(lvl, (int, float)):
                    allowed = list(watch_levels.get(wkey, []))
                    row = inst_by_key.get(wkey)
                    if row:
                        for f in ("last", "sma50", "sma200", "range_lo", "range_hi"):
                            if isinstance(row.get(f), (int, float)):
                                allowed.append(float(row[f]))
                    if not allowed or not any(abs(float(lvl) - a) <= max(0.01, abs(a) * 0.005) for a in allowed):
                        errs.append(f"overview.json week_ahead[{idx}] level {lvl!r} for {wkey!r} does not match watch.json or snapshot")
    return errs


def _run_mr(args: list[str], *, timeout_s: int = 1800, reports_dir: Path | None = None) -> subprocess.CompletedProcess:
    env = None
    if reports_dir is not None and reports_dir.resolve() != REPORTS.resolve():
        env = os.environ | {"MR_REPORTS_DIR": str(reports_dir.resolve())}
    return subprocess.run(
        ["uv", "run", "mr", *args], cwd=ROOT, env=env, capture_output=True, text=True, timeout=timeout_s
    )


def _validate_storyboard_zod(sb_path: Path) -> list[str]:
    """Validate `storyboard.json` against the real TypeScript Zod schema when `video/` tooling is installed."""
    import tempfile

    vroot = ROOT / "video"
    esbuild = vroot / "node_modules" / ".bin" / "esbuild"
    script = vroot / "scripts" / "export_blog_svgs.tsx"
    if not (esbuild.is_file() and script.is_file() and sb_path.is_file()):
        return []
    out_dir = vroot / "out"
    out_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(suffix=".cjs", dir=out_dir, delete=False) as tmp:
        bundle_js = Path(tmp.name)
    try:
        r1 = subprocess.run(
            [str(esbuild), "scripts/export_blog_svgs.tsx", "--bundle", "--platform=node",
             "--format=cjs", f"--outfile={bundle_js}"],
            cwd=vroot, capture_output=True, text=True, timeout=180,
        )
        if r1.returncode != 0:
            return [f"storyboard Zod check build failed: {(r1.stderr or r1.stdout)[-400:]}"]
        r2 = subprocess.run(["node", str(bundle_js), "--check-only", str(sb_path.resolve())],
                            cwd=vroot, capture_output=True, text=True, timeout=60)
        if r2.returncode == 0:
            return []
        raw = (r2.stderr or r2.stdout).strip()
        start, end = raw.find("["), raw.rfind("]")
        if start >= 0 and end > start:
            try:
                issues = json.loads(raw[start:end + 1])
                if isinstance(issues, list) and issues:
                    return [
                        f"storyboard Zod {'.'.join(str(x) for x in it.get('path') or [])}: {it.get('message')}"
                        for it in issues[:25] if isinstance(it, dict)
                    ]
            except json.JSONDecodeError:
                pass
        return [f"storyboard Zod validation failed: {raw[-600:]}"]
    finally:
        bundle_js.unlink(missing_ok=True)


def _restore_non_video_keys(path: Path, before: dict[str, Any]) -> list[str]:
    after = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(after, dict):
        path.write_text(json.dumps(before, indent=2) + "\n", encoding="utf-8")
        return ["<entire file>"]
    restored: list[str] = []
    merged = dict(before)
    if "video" in after:
        merged["video"] = after["video"]
    for k in set(before) | set(after):
        if k == "video":
            continue
        if before.get(k) != after.get(k):
            restored.append(k)
    if restored:
        atomic_json(path, merged)
    return restored


def _backup_if_public(job_dir: Path, wdir: Path) -> None:
    """Record a backup of a week before rebuilding so a fatal failure can restore it."""
    bak = job_dir / "public_backup" / wdir.name
    if bak.exists() or not wdir.is_dir():
        return
    bak.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(wdir, bak, ignore=shutil.ignore_patterns("*.mp4", "*.wav"))


def _restore_public_backup(job_dir: Path, wdir: Path) -> bool:
    bak = job_dir / "public_backup" / wdir.name
    if not bak.is_dir():
        return False
    backed_rels = {src.relative_to(bak) for src in bak.rglob("*") if src.is_file()}
    for cur in list(wdir.rglob("*")):
        if cur.is_file() and cur.suffix not in (".mp4", ".wav") and cur.relative_to(wdir) not in backed_rels:
            cur.unlink(missing_ok=True)
    for src in bak.rglob("*"):
        if src.is_file():
            dst = wdir / src.relative_to(bak)
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
    return True


class Work:
    """Concrete implementation of `autopilot.Work` over the repository functions."""

    def __init__(self, asof: date, job_dir: Path, ctx: AgentContext, *,
                 reports_dir: Path = REPORTS, cfg: dict[str, Any] | None = None,
                 shadow: bool = True, desks: tuple[str, ...] = ap.DESKS):
        self.asof = pd.Timestamp(asof).normalize()
        self.asof_str = self.asof.strftime("%Y-%m-%d")
        self.week = metrics.iso_week_label(self.asof)
        self.prev_week = metrics.iso_week_label(self.asof - pd.Timedelta(days=7))
        self.reports_dir = reports_dir
        self.wdir = reports_dir / self.week
        self.job_dir = job_dir
        self.site_dir = job_dir / "site"
        self.ctx = ctx
        self.cfg = cfg or load_config()
        self.shadow = shadow
        self.desks = desks

    def _reports_rel(self) -> str:
        try:
            return self.reports_dir.resolve().relative_to(ROOT.resolve()).as_posix()
        except ValueError:
            return str(self.reports_dir)

    def _fill(self, name: str, **extra: str) -> str:
        text = (PROMPTS / name).read_text(encoding="utf-8")
        rel_rep = self._reports_rel()
        vals = {"WEEK": self.week, "ASOF": self.asof_str, "PREV_WEEK": self.prev_week,
                "PREV_NOTE": (f" Last week's report is in `{rel_rep}/{self.prev_week}/`; continue its threads."
                              if (self.reports_dir / self.prev_week / "narrative.md").exists()
                              else " There is no previous week's report, so start the threads fresh.")}
        vals.update(extra)
        for k, v in vals.items():
            text = text.replace("{" + k + "}", v)
        if rel_rep != "reports":
            text = text.replace(f"reports/{self.week}", f"{rel_rep}/{self.week}")
        return text

    def _snap(self) -> dict | None:
        p = self.wdir / "snapshot.json"
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else None
        except (OSError, json.JSONDecodeError):
            return None

    def reads(self, step: str, desk: str | None) -> Iterable[Path]:
        if step == "story":
            return [PROMPTS / "weekly_refresh.md"]
        if step == "editor":
            return [PROMPTS / "editor_review.md"]
        if step == "plan":
            return [PROMPTS / "edition_plan.md"]
        if step == "write":
            return [PROMPTS / "desk_essay.md", PROMPTS / "style_guide.md"]
        if step == "review":
            p = PROMPTS / "evidence_review.md"
            return [p] if p.exists() else []
        if step == "edition":
            return [PROMPTS / "edition_editor.md"]
        if step == "board":
            return [PROMPTS / "storyboard_architect.md"]
        if step == "frames":
            p = PROMPTS / "frame_review.md"
            return [p] if p.exists() else []
        if step == "render":
            return [ROOT / "src" / "market_research" / "render.py"]
        return ()

    def writes(self, step: str, desk: str | None) -> Iterable[Path]:
        w = self.wdir
        if step == "fetch":
            return [w / "snapshot.json", w / "weekly_closes.csv", w / "facts.txt"]
        if step in ("story", "editor"):
            return [w / "narrative.md", w / "watch.json", w / "threads.json", w / "map.json"]
        if step == "plan":
            return [w / "overview.json"]
        if step == "pack" and desk:
            return [w / "video" / "desks" / desk / "context_pack.json"]
        if step == "write" and desk:
            return [w / "desks" / f"{desk}.json", w / "evidence" / f"{desk}.json"]
        if step == "review" and desk:
            out = [w / "desks" / f"{desk}.json", w / "evidence" / f"{desk}.json"]
            if (PROMPTS / "evidence_review.md").exists():
                out += [w / "evidence" / f"{desk}.links.json", w / "evidence" / f"{desk}.review.json"]
            return out
        if step == "edition":
            passed = [d for d in self.desks if (w / "desks" / f"{d}.json").is_file()]
            out = [w / "overview.json", w / "edition_notes.json"]
            for d in passed:
                out.append(w / "desks" / f"{d}.json")
                if (w / "evidence" / f"{d}.json").is_file():
                    out.append(w / "evidence" / f"{d}.json")
            return out
        if step == "board" and desk:
            return [w / "desks" / f"{desk}.json", w / "video" / "desks" / desk / "storyboard.json"]
        if step == "diagrams" and desk:
            d = w / "video" / "desks" / desk / "svgs"
            svgs = sorted(d.glob("*.svg")) if d.is_dir() else []
            return svgs or [d / "_missing.svg"]
        if step == "render":
            return [self.site_dir / self.week / "dashboard.html"]
        if step == "browser":
            return [self.job_dir / "preflight" / "result.json"]
        if step == "voice" and desk:
            dv = w / "video" / "desks" / desk
            # Leave takes.json out of writes so Runner retries can seed from prior take selections.
            return [dv / "tts_manifest.json", dv / "timeline.json"]
        if step == "frames" and desk:
            return [w / "video" / "desks" / desk / "frames.json"]
        if step == "film" and desk:
            dv = w / "video" / "desks" / desk
            return [dv / "final.mp4", dv / "video_thumb.jpg"]
        # Receipt-only stages must NEVER list receipts here (see stages.py).
        return ()

    def do(self, step: str, desk: str | None) -> dict | None:
        w = self.wdir
        writer_model = self.cfg["models"].get("writer") or None
        reviewer_model = self.cfg["models"].get("reviewer") or None
        fast_model = self.cfg["models"].get("fast") or reviewer_model

        if step == "fetch":
            try:
                lagged = publish.lagged_us_closes(self.asof)
            except Exception:  # noqa: BLE001 — let fetch report real outages
                lagged = []
            if lagged:
                raise Waiting(f"late closes: {', '.join(lagged[:6])}", self.ctx.now() + timedelta(minutes=30))
            res = _run_mr(["fetch", "--asof", self.asof_str], reports_dir=self.reports_dir)
            if res.returncode != 0:
                raise StageError((res.stdout + res.stderr)[-1200:])
            snap = self._snap() or {}
            blockers = check_mod.data_blockers(snap)
            if blockers:
                raise StageError("data_blockers: " + "; ".join(blockers))
            from .facts import facts_text
            facts_path = w / "facts.txt"
            tmp_facts = facts_path.with_name(f".facts.{os.getpid()}.tmp")
            tmp_facts.write_text(facts_text(snap), encoding="utf-8")
            os.replace(tmp_facts, facts_path)
            return {"instruments": len(snap.get("instruments", []))}

        if step == "story":
            prompt = self._fill("weekly_refresh.md")
            outputs = [w / "narrative.md", w / "watch.json", w / "threads.json", w / "map.json"]
            ap.agent_stage(self.ctx, "story", prompt, outputs, lambda _r: check_mod.check_week(w)[0], model=writer_model)
            return None

        if step == "editor":
            prompt = self._fill("editor_review.md")
            outputs = [w / "narrative.md", w / "watch.json", w / "threads.json", w / "map.json"]
            ap.agent_stage(self.ctx, "editor", prompt, outputs, lambda _r: check_mod.check_week(w)[0], model=writer_model)
            return None

        if step == "plan":
            prompt = self._fill("edition_plan.md")
            outputs = [w / "overview.json"]
            snap = self._snap()
            ap.agent_stage(self.ctx, "plan", prompt, outputs,
                           lambda _r: _validate_overview(w / "overview.json", self.week, self.asof_str, snap, w / "watch.json"),
                           model=fast_model)
            return None

        if step == "pack" and desk:
            out_path = w / "video" / "desks" / desk / "context_pack.json"
            context_pack.write_context_pack(w, desk, out_path)
            return {"bytes": out_path.stat().st_size}

        if step == "write" and desk:
            prompt = self._fill("desk_essay.md", DESK=desk)
            outputs = [w / "desks" / f"{desk}.json", w / "evidence" / f"{desk}.json"]
            ap.agent_stage(self.ctx, f"{desk}:write", prompt, outputs,
                           lambda _r: desks_mod.check_desk(w, desk)[0], model=writer_model)
            return None

        if step == "review" and desk:
            return _review_desk_evidence(
                self.ctx, w, desk,
                writer_model=writer_model,
                reviewer_model=reviewer_model,
                fast_model=fast_model,
            )

        if step == "edition":
            passed = [d for d in self.desks if (w / "desks" / f"{d}.json").is_file()]
            missing = [d for d in self.desks if d not in passed]
            prompt = self._fill("edition_editor.md", PASSED=", ".join(passed), MISSING=", ".join(missing) or "none")
            outputs = list(self.writes("edition", None))
            def _val_ed(_r: AgentResult) -> list[str]:
                errs = _validate_overview(w / "overview.json", self.week, self.asof_str, self._snap(), w / "watch.json")
                for d in passed:
                    errs.extend(desks_mod.check_desk(w, d)[0])
                return errs
            ap.agent_stage(self.ctx, "edition", prompt, outputs, _val_ed, model=writer_model)
            return {"passed": passed, "missing": missing}

        if step == "board" and desk:
            dpath = w / "desks" / f"{desk}.json"
            sb_path = w / "video" / "desks" / desk / "storyboard.json"
            before = json.loads(dpath.read_text(encoding="utf-8"))
            rel_rep = self._reports_rel()
            prompt = self._fill("storyboard_architect.md", DESK=desk) + (
                f"\n\nWrite `{rel_rep}/{self.week}/video/desks/{desk}/storyboard.json` and update only the `video` key "
                f"in `{rel_rep}/{self.week}/desks/{desk}.json`."
            )
            def _val_board(_r: AgentResult) -> list[str]:
                try:
                    restored = _restore_non_video_keys(dpath, before)
                    desk_data = json.loads(dpath.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError) as exc:
                    return [f"{dpath.name} invalid JSON: {exc}"]
                try:
                    sb = json.loads(sb_path.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError) as exc:
                    return [f"storyboard.json invalid JSON: {exc}"]
                errs, _ = storyboard_check.validate_storyboard(sb, desk_json=desk_data, snapshot=self._snap())
                errs.extend(_validate_storyboard_zod(sb_path))
                from .video import config as vcfg, script_check
                v_cfg = vcfg.load_video_config()
                sc_errs, _ = script_check.check_script_file(
                    dpath, w / "snapshot.json", v_cfg.episode, mode="desk", desk_cfg=v_cfg.desk_episode
                )
                errs.extend(sc_errs)
                if restored:
                    self.ctx.notes.append({"label": f"{desk}:board", "restored_keys": restored})
                return errs
            ap.agent_stage(self.ctx, f"{desk}:board", prompt, [dpath, sb_path], _val_board, model=writer_model)
            return None

        if step == "diagrams" and desk:
            res = _run_mr(["video-diagrams", "--asof", self.asof_str, "--desk", desk], timeout_s=600, reports_dir=self.reports_dir)
            if res.returncode != 0:
                raise StageError((res.stdout + res.stderr)[-1200:])
            svg_dir = w / "video" / "desks" / desk / "svgs"
            svgs = sorted(svg_dir.glob("*.svg")) if svg_dir.is_dir() else []
            if not svgs:
                raise StageError(f"{desk}: no SVGs exported")
            return {"svgs": [p.name for p in svgs]}

        if step == "render":
            render.render_public_site(self.reports_dir, render.TEMPLATES if hasattr(render, "TEMPLATES") else ROOT / "src" / "market_research" / "templates",
                                      self.site_dir, ROOT / "content" / "playbook.md")
            return {"site_dir": str(self.site_dir)}

        if step == "browser":
            if self.shadow:
                try:
                    import playwright  # noqa: F401
                except ImportError:
                    out = self.job_dir / "preflight" / "result.json"
                    atomic_json(out, {"ok": True, "faults": {}, "mode": "shadow-no-playwright",
                                      "site_hash": site_hash(self.site_dir)})
                    return {"ok": True, "skipped": "playwright not installed"}
            return _check_browser(self.job_dir, self.reports_dir, self.site_dir, self.week,
                                  min_desks=int(self.cfg["autopilot"]["min_desks"]))

        if step == "publish":
            if self.shadow:
                return {"shadow": True, "step": step}
            pf_path = self.job_dir / "preflight" / "result.json"
            pf = json.loads(pf_path.read_text(encoding="utf-8")) if pf_path.is_file() else {}
            dropped = list(pf.get("dropped") or [])
            blockers = check_mod.publish_blockers(
                w, strict=True, min_desks=int(self.cfg["autopilot"]["min_desks"]), excluded_desks=dropped
            )
            if blockers:
                raise StageError("publish_blockers: " + "; ".join(blockers[:5]))
            if not pf.get("ok") or pf.get("site_hash") != site_hash(self.site_dir):
                raise StageError("site files changed after browser preflight")
            pub = publish.deploy_vercel(site_dir=self.site_dir, latest_week=self.week)
            import requests
            r = requests.get(pub["url"], timeout=30)
            if not r.ok or self.week not in r.text:
                raise StageError(f"live homepage check failed for {self.week} ({r.status_code})")
            return {"url": pub["url"]}

        if step == "email":
            if self.shadow:
                return {"shadow": True, "step": step}
            state = publish.load_publish_state()
            if state.get("emailed_week") == self.week:
                return {"skipped": "already emailed"}
            info = publish.send_email(self.asof, live_url=state.get("url"), reports_dir=self.reports_dir)
            publish._update_state(publish.STATE_FILE, emailed_week=self.week)
            return {"recipients": info["recipients"]}

        if step in ("upload", "playlist", "republish"):
            if self.shadow:
                return {"shadow": True, "step": step}
            return _run_publish_step(self, step, desk)

        if step in ("voice", "frames", "film"):
            if self.shadow:
                for p in self.writes(step, desk):
                    p.parent.mkdir(parents=True, exist_ok=True)
                    if p.suffix == ".json":
                        atomic_json(p, {"shadow": True, "step": step, "desk": desk})
                    elif not p.exists():
                        p.write_bytes(b"shadow")
                return {"shadow": True, "step": step, "desk": desk}
            return _run_media_step(self, step, desk)

        raise StageError(f"unknown stage step: {step!r}")


def _plate_for_desk(cfg: dict[str, Any], desk: str) -> str:
    plates = (cfg.get("video") or {}).get("plates") or {}
    default_plate = str((cfg.get("video") or {}).get("default_plate") or "atrium_dawn")
    want = str(plates.get(desk) or default_plate)
    veo_dir = ROOT / "video" / "public" / "veo"
    if (veo_dir / f"{want}.mp4").is_file():
        return want
    return default_plate


def _midnight_pt_plus_15(now_dt: datetime) -> datetime:
    from zoneinfo import ZoneInfo
    pt = ZoneInfo("America/Los_Angeles")
    local = now_dt.astimezone(pt)
    nxt = (local + timedelta(days=1)).replace(hour=0, minute=15, second=0, microsecond=0)
    return nxt.astimezone(timezone.utc)


def _check_blank_frame(png_path: Path) -> bool:
    """Return True if frame looks solid/blank (low luminance variance)."""
    from PIL import Image, ImageStat
    with Image.open(png_path) as img:
        stat = ImageStat.Stat(img.convert("L"))
        return float(stat.stddev[0]) < 2.0


def _check_film(mp4_path: Path, expected_dur_s: float | None = None, *, runner: Any = None) -> list[str]:
    """Validate final MP4 length, 1920x1080, loudness within ±1 LU of -14, and no long black/freeze stretch."""
    import re
    run = runner or subprocess.run
    errs: list[str] = []
    probe = run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0",
         "-show_entries", "stream=width,height,duration", "-of", "json", str(mp4_path)],
        capture_output=True, text=True, check=False,
    )
    if probe.returncode != 0:
        return [f"ffprobe failed: {(probe.stderr or probe.stdout)[-300:]}"]
    try:
        stream = (json.loads(probe.stdout).get("streams") or [{}])[0]
    except json.JSONDecodeError:
        return ["ffprobe returned invalid JSON"]
    w, h = int(stream.get("width") or 0), int(stream.get("height") or 0)
    if (w, h) != (1920, 1080):
        errs.append(f"resolution {w}x{h} != 1920x1080")
    dur_raw = stream.get("duration")
    try:
        dur = float(dur_raw) if dur_raw not in (None, "", "N/A") else 0.0
    except (TypeError, ValueError):
        dur = 0.0
    if dur <= 0:
        fmt_probe = run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json", str(mp4_path)],
            capture_output=True, text=True, check=False,
        )
        try:
            fval = (json.loads(fmt_probe.stdout).get("format") or {}).get("duration")
            dur = float(fval) if fval not in (None, "", "N/A") else 0.0
        except (ValueError, TypeError, json.JSONDecodeError):
            dur = 0.0
    if dur <= 0:
        errs.append("duration <= 0")
    elif expected_dur_s is not None and abs(dur - expected_dur_s) > 0.5:
        errs.append(f"duration {dur:.2f}s differs from expected {expected_dur_s:.2f}s")
    qa = run(
        # DeskStoryboard charts intentionally hold steady for 15–45s during narration; flag only >90s stuck frames.
        ["ffmpeg", "-hide_banner", "-nostats", "-i", str(mp4_path),
         "-vf", "blackdetect=d=3:pix_th=0.10,freezedetect=n=-60dB:d=90",
         "-af", "ebur128=peak=true", "-f", "null", "-"],
        capture_output=True, text=True, check=False,
    )
    if qa.returncode != 0:
        errs.append(f"ffmpeg QA failed: {(qa.stderr or qa.stdout)[-300:]}")
        return errs
    log = (qa.stderr or "") + "\n" + (qa.stdout or "")
    if "black_duration:" in log:
        errs.append("long black stretch detected")
    if "freeze_duration:" in log:
        errs.append("long frozen stretch detected")
    m = re.findall(r"\bI:\s*(-?\d+(?:\.\d+)?)\s*LUFS", log)
    if not m:
        errs.append("could not measure integrated loudness (LUFS)")
    else:
        lufs = float(m[-1])
        if abs(lufs - (-14.0)) > 1.0:
            errs.append(f"loudness {lufs:.1f} LUFS outside -14±1 LU")
    return errs


def _run_retakes(work: Work, desk: str, max_takes: int) -> dict[str, Any]:
    """Check `asr_qa.json` lines; buy retakes up to `max_takes`, keeping the best take per line in `takes.json`."""
    from . import voice_check

    dv = work.wdir / "video" / "desks" / desk
    qa_path = dv / "asr_qa.json"
    takes_path = dv / "takes.json"
    best: dict[str, tuple[tuple[int, float], int]] = {}
    cur_takes: dict[str, int] = {}
    if takes_path.is_file():
        try:
            raw_t = json.loads(takes_path.read_text(encoding="utf-8"))
            if isinstance(raw_t, dict):
                cur_takes = {str(k): max(1, min(int(v), max_takes)) for k, v in raw_t.items() if isinstance(v, int)}
        except (OSError, json.JSONDecodeError):
            cur_takes = {}

    def _score_key(line: dict[str, Any]) -> tuple[int, float]:
        return (0 if voice_check.needs_retake(line) else 1, float(line.get("match") or 0.0))

    last_used: dict[str, int] = {}
    retake_count = 0
    for _attempt in range(1, max_takes + 1):
        res = _run_mr(["video-build", "--asof", work.asof_str, "--desk", desk, "--audio-only"], timeout_s=1800, reports_dir=work.reports_dir)
        if res.returncode != 0:
            raise StageError((res.stdout + res.stderr)[-1200:])
        last_used = dict(cur_takes)
        if not qa_path.is_file():
            break
        qa = json.loads(qa_path.read_text(encoding="utf-8"))
        if qa.get("whisper_enabled") is False:
            break
        lines = [ln for ln in (qa.get("lines") or []) if isinstance(ln, dict)]
        need_more: list[str] = []
        for ln in lines:
            lk = f"{ln.get('beat_id')}:t{ln.get('turn_index')}"
            sk = _score_key(ln)
            used_take = cur_takes.get(lk, 1)
            if lk not in best or sk > best[lk][0]:
                best[lk] = (sk, used_take)
            if voice_check.needs_retake(ln) and used_take < max_takes:
                cur_takes[lk] = used_take + 1
                need_more.append(lk)
        if not need_more:
            break
        retake_count += 1
        atomic_json(takes_path, cur_takes)

    winning = {k: v[1] for k, v in sorted(best.items())}
    if winning:
        atomic_json(takes_path, winning)
        # Re-materialize cached winning audio if the final attempt did not already use the best take per line.
        if any(winning.get(k, 1) != last_used.get(k, 1) for k in set(winning) | set(last_used)):
            rebuild = _run_mr(["video-build", "--asof", work.asof_str, "--desk", desk, "--audio-only"], timeout_s=1800, reports_dir=work.reports_dir)
            if rebuild.returncode != 0:
                raise StageError("rebuilding winning takes failed: " + (rebuild.stdout + rebuild.stderr)[-800:])
    elif not takes_path.is_file():
        atomic_json(takes_path, {})
    return {"checked": len(best), "retakes": retake_count}


def _run_media_step(work: Work, step: str, desk: str | None) -> dict[str, Any]:
    if not desk:
        raise StageError(f"{step} requires a desk")
    dv = work.wdir / "video" / "desks" / desk
    if step == "voice":
        from .video import config as vcfg, gcp
        v_cfg = vcfg.load_video_config()
        ledger = gcp.resolve_ledger_path(v_cfg.cache.ledger_path)
        for issue in gcp.check_ledger_health(ledger):
            _send_alert(f"ledger:{work.week}:{issue.split(':', 1)[0]}", "Usage ledger warning", issue,
                        job_dir=work.job_dir, shadow=work.shadow)
        max_takes = int(work.cfg["video"].get("max_takes") or 3)
        info = _run_retakes(work, desk, max_takes)
        return info
    if step == "frames":
        sb_path = dv / "storyboard.json"
        tl_path = dv / "timeline.json"
        if not (sb_path.is_file() and tl_path.is_file()):
            raise StageError(f"{desk}: missing storyboard.json or timeline.json for frames")
        from PIL import Image
        sb = json.loads(sb_path.read_text(encoding="utf-8"))
        tl = json.loads(tl_path.read_text(encoding="utf-8"))
        scenes = [sc for sc in (sb.get("scenes") or []) if isinstance(sc, dict)]
        total_frames = max(1, int(tl.get("duration_in_frames") or 1))
        stills_dir = dv / "stills"
        stills_dir.mkdir(parents=True, exist_ok=True)
        def _render_sheet() -> tuple[Path, list[str]]:
            imgs: list[Path] = []
            blanks: list[str] = []
            n = max(1, len(scenes))
            for idx, sc in enumerate(scenes):
                mid_f = min(total_frames - 1, int((idx + 0.5) / n * total_frames))
                end_f = min(total_frames - 1, max(mid_f, int((idx + 0.95) / n * total_frames)))
                for tag, frame in (("mid", mid_f), ("end", end_f)):
                    out_png = stills_dir / f"{sc.get('id', idx)}_{tag}.png"
                    cmd = ["npx", "remotion", "still", "src/index.ts", "DeskStoryboard", str(out_png),
                           f"--props=out/desks/{desk}/props.json", f"--frame={frame}"]
                    cp = subprocess.run(cmd, cwd=ROOT / "video", capture_output=True, text=True, timeout=180)
                    if cp.returncode != 0 or not out_png.is_file():
                        raise StageError(f"remotion still failed for {sc.get('id')}_{tag}: {cp.stderr[-400:]}")
                    if _check_blank_frame(out_png):
                        blanks.append(out_png.name)
                    imgs.append(out_png)
            thumbs = [Image.open(p).resize((320, 180)) for p in imgs]
            cols = 4
            rows = (len(thumbs) + cols - 1) // cols
            sheet = Image.new("RGB", (cols * 320, max(1, rows) * 180), (248, 249, 250))
            for i, im in enumerate(thumbs):
                sheet.paste(im, ((i % cols) * 320, (i // cols) * 180))
            sheet_path = stills_dir / "contact_sheet.png"
            sheet.save(sheet_path)
            return sheet_path, blanks
        sheet_path, blanks = _render_sheet()
        if blanks:
            raise StageError(f"{desk}: blank frames detected: {', '.join(blanks)}")
        f_prompt_path = PROMPTS / "frame_review.md"
        if f_prompt_path.is_file():
            tmpl = f_prompt_path.read_text(encoding="utf-8")
            prompt = tmpl.replace("{DESK}", desk).replace("{WEEK}", work.week).replace("{CONTACT_SHEET}", str(sheet_path))
            frame_schema = {
                "type": "object",
                "additionalProperties": False,
                "required": ["pass", "faults"],
                "properties": {
                    "pass": {"type": "boolean"},
                    "faults": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "additionalProperties": False,
                            "required": ["scene_id", "problem", "fix"],
                            "properties": {
                                "scene_id": {"type": "string"},
                                "problem": {"type": "string"},
                                "fix": {"type": "string"},
                            },
                        },
                    },
                },
            }
            res = _guarded_agent(
                work.ctx, prompt, label=f"{desk}:frames", writable=[],
                model=work.cfg["models"].get("reviewer") or None, schema=frame_schema,
            )
            if not res.ok:
                raise StageError(f"{desk}: frame reviewer failed: {res.reason}")
            passed = isinstance(res.structured, dict) and bool(res.structured.get("pass"))
            if not passed:
                faults = (res.structured.get("faults") or []) if isinstance(res.structured, dict) else []
                fault_lines = "\n".join(
                    f"- [{f.get('scene_id', '?')}] {f.get('problem', '')} -> {f.get('fix', '')}"
                    for f in faults if isinstance(f, dict)
                ) or "Reviewer did not return pass=true"
                rel_rep = work._reports_rel()
                # At most one storyboard-only fix; narration is already paid for and untouched.
                fix_res = _guarded_agent(
                    work.ctx,
                    f"Fix these layout issues only in `{rel_rep}/{work.week}/video/desks/{desk}/storyboard.json`. "
                    f"Do not change narration or desk text.\n\nFaults:\n{fault_lines}",
                    label=f"{desk}:frames_fix", writable=[sb_path], model=work.cfg["models"].get("writer") or None,
                )
                if not fix_res.ok:
                    raise StageError(f"{desk}: frame fix failed: {fix_res.reason}")
                from .video import storyboard_check as sb_chk
                sb_errs, _ = sb_chk.check_storyboard_file(
                    sb_path, desk_json_path=work.wdir / "desks" / f"{desk}.json", snapshot_path=work.wdir / "snapshot.json"
                )
                if sb_errs:
                    raise StageError(f"{desk}: storyboard invalid after frame fix: " + "; ".join(sb_errs[:5]))
                rebuild = _run_mr(
                    ["video-build", "--asof", work.asof_str, "--desk", desk, "--skip-tts", "--reuse-audio", "--audio-only"],
                    timeout_s=1800, reports_dir=work.reports_dir,
                )
                if rebuild.returncode != 0:
                    raise StageError(f"{desk}: props rebuild after frame fix failed: " + (rebuild.stdout + rebuild.stderr)[-600:])
                sb = json.loads(sb_path.read_text(encoding="utf-8"))
                tl = json.loads(tl_path.read_text(encoding="utf-8"))
                scenes = [sc for sc in (sb.get("scenes") or []) if isinstance(sc, dict)]
                total_frames = max(1, int(tl.get("duration_in_frames") or 1))
                sheet_path, blanks = _render_sheet()
                if blanks:
                    raise StageError(f"{desk}: blank frames after fix: {', '.join(blanks)}")
        atomic_json(dv / "frames.json", {"ok": True, "sheet": str(sheet_path), "scenes": len(scenes)})
        return {"scenes": len(scenes)}
    if step == "film":
        res = _run_mr(["video-build", "--asof", work.asof_str, "--desk", desk, "--skip-tts", "--reuse-audio"], timeout_s=3600, reports_dir=work.reports_dir)
        if res.returncode != 0:
            raise StageError((res.stdout + res.stderr)[-1200:])
        tl = json.loads((dv / "timeline.json").read_text(encoding="utf-8")) if (dv / "timeline.json").is_file() else {}
        exp_dur = float(tl["duration_in_frames"]) / float(tl.get("fps") or 24) if tl.get("duration_in_frames") else None
        errs = _check_film(dv / "final.mp4", exp_dur)
        if errs:
            raise StageError(f"{desk}: film check failed: " + "; ".join(errs))
        th = _run_mr(["video-thumbnail", "--asof", work.asof_str, "--desk", desk], timeout_s=180, reports_dir=work.reports_dir)
        if th.returncode != 0:
            raise StageError((th.stdout + th.stderr)[-600:])
        return {"final": str(dv / "final.mp4")}
    raise StageError(f"unknown media step {step!r}")


def _run_publish_step(work: Work, step: str, desk: str | None) -> dict[str, Any]:
    from .video import config as vcfg, youtube
    v_cfg = vcfg.load_video_config()
    if step == "upload" and desk:
        dv = work.wdir / "video" / "desks" / desk
        desk_json = json.loads((work.wdir / "desks" / f"{desk}.json").read_text(encoding="utf-8"))
        title = str(((desk_json.get("video") or {}).get("selected_title")) or f"{vcfg.DESK_LABELS[desk]} · {work.week}")
        chapters = (dv / "chapters.txt").read_text(encoding="utf-8") if (dv / "chapters.txt").is_file() else ""
        desc = youtube.build_description(
            summary=str(desk_json.get("deck") or title),
            chapters_text=chapters,
            dashboard_url=v_cfg.youtube.dashboard_url,
            week=work.week,
            page_url=f"{v_cfg.youtube.dashboard_url.rstrip('/')}/{work.week}/{desk}.html",
        )
        try:
            pub = youtube.upload_episode(
                video_path=dv / "final.mp4",
                thumbnail_path=dv / "video_thumb.jpg",
                captions_path=dv / "captions.srt",
                title=title,
                description=desc,
                tags=[desk, vcfg.DESK_LABELS[desk].lower(), "macroeconomics", "markets", work.week],
                privacy=v_cfg.youtube.default_privacy,
                cfg=v_cfg.youtube,
                out_manifest=dv / "published.json",
                week=work.week,
                desk_id=desk,
                playlist_title=f"{vcfg.DESK_LABELS[desk]} This Week",
                playlist_registry_path=ROOT / v_cfg.cache.playlist_registry_path,
            )
            return {"video_id": pub["video_id"], "url": pub["url"]}
        except youtube.LoginExpired as exc:
            _send_alert(f"yt-login:{work.week}", "YouTube login expired", str(exc),
                        job_dir=work.job_dir, shadow=work.shadow)
            raise StageError(str(exc)) from exc
        except youtube.QuotaExceeded as exc:
            raise Waiting("YouTube daily quota reached", _midnight_pt_plus_15(work.ctx.now())) from exc
    if step == "playlist":
        try:
            res = youtube.sync_weekly_playlist(
                week_dir=work.wdir, week=work.week, cfg=v_cfg.youtube,
                registry_path=ROOT / v_cfg.cache.playlist_registry_path,
            )
            return res
        except youtube.LoginExpired as exc:
            _send_alert(f"yt-login:{work.week}", "YouTube login expired", str(exc),
                        job_dir=work.job_dir, shadow=work.shadow)
            raise StageError(str(exc)) from exc
        except youtube.QuotaExceeded as exc:
            raise Waiting("YouTube daily quota reached", _midnight_pt_plus_15(work.ctx.now())) from exc
    if step == "republish":
        pf_path = work.job_dir / "preflight" / "result.json"
        pf = json.loads(pf_path.read_text(encoding="utf-8")) if pf_path.is_file() else {}
        dropped = set(pf.get("dropped") or [])
        if dropped:
            files, latest = render.render_public_site(
                work.reports_dir, ROOT / "src" / "market_research" / "templates",
                publish.SITE_DIR, ROOT / "content" / "playbook.md", excluded_desks=dropped,
            )
        else:
            files, latest = publish.build_site(reports=work.reports_dir, out_dir=publish.SITE_DIR)
        pub = publish.deploy_vercel(publish.SITE_DIR, latest_week=latest)
        import requests
        uploaded_desks = [
            d for d in work.desks
            if d not in dropped and (work.wdir / "video" / "desks" / d / "published.json").is_file()
        ]
        for d in uploaded_desks:
            pj = json.loads((work.wdir / "video" / "desks" / d / "published.json").read_text(encoding="utf-8"))
            vid = pj.get("video_id")
            if vid and pj.get("privacy_actual") == "public":
                r = requests.get(f"{pub['url'].rstrip('/')}/{work.week}/{d}.html", timeout=30)
                if not r.ok or vid not in r.text:
                    raise StageError(f"live embed check failed for {work.week}/{d}.html ({vid})")
        for d in uploaded_desks:
            youtube.prune_desk_intermediates(
                work.wdir / "video" / "desks" / d,
                out_dir=ROOT / "video" / "out" / "desks" / d,
            )
        from .video import tts as vtts
        vtts.prune_tts_cache(ROOT / v_cfg.cache.tts_cache_dir)
        return {"url": pub["url"], "files": len(files), "desks": uploaded_desks}
    raise StageError(f"unknown publish step {step!r}")


def _write_report(job_dir: Path, week: str, out: Outcome, shadow: bool) -> None:
    lines = [
        f"# Autopilot report — {week} ({'shadow' if shadow else 'live'})",
        "",
        f"- Done: {len(out.done)}",
        f"- Waiting: {len(out.waiting)}",
        f"- Failed: {len(out.failed)}",
        f"- Gone: {len(out.gone)}",
        "",
    ]
    if out.failed:
        lines += ["## Failed", *(f"- `{k}`: {v}" for k, v in out.failed.items()), ""]
    if out.waiting:
        lines += ["## Waiting", *(f"- `{k}`: {v}" for k, v in out.waiting.items()), ""]
    if out.gone:
        lines += ["## Gone", *(f"- `{k}`: {v}" for k, v in out.gone.items()), ""]
    (job_dir / "report.md").write_text("\n".join(lines), encoding="utf-8")


def site_hash(site_dir: Path) -> str:
    """Hash every file in `site_dir` so publish confirms it deploys the exact browser-checked build."""
    import hashlib
    h = hashlib.sha256()
    for p in sorted(site_dir.rglob("*")):
        if p.is_file():
            h.update(p.relative_to(site_dir).as_posix().encode("utf-8"))
            h.update(b"\0")
            h.update(p.read_bytes())
            h.update(b"\0")
    return h.hexdigest()


def _preflight_pages(site_dir: Path, week: str) -> list[str]:
    pages = ["index.html", f"{week}/dashboard.html", f"{week}/history.html", f"{week}/regime.html"]
    wdir = site_dir / week
    if wdir.is_dir():
        for did in ap.DESKS:
            if (wdir / f"{did}.html").is_file():
                pages.append(f"{week}/{did}.html")
    return pages


def _check_browser(job_dir: Path, reports_dir: Path, site_dir: Path, week: str, min_desks: int = 4,
                   *, checker: Any = None, re_render: Any = None) -> dict[str, Any]:
    """Run browser preflight with desk-isolation rules from Phase 3.1."""
    from . import preflight

    check_fn = checker or preflight.check_site
    shots = job_dir / "preflight"
    pages = _preflight_pages(site_dir, week)
    found = check_fn(site_dir, pages, shots)

    def _split_faults(fault_map: dict[str, list[str]]) -> tuple[dict[str, list[str]], dict[str, list[str]], list[str]]:
        core_bad: dict[str, list[str]] = {}
        desk_bad: dict[str, list[str]] = {}
        outside_warns: list[str] = []
        for page, flist in fault_map.items():
            real = []
            for f in flist:
                if "outside file failed" in f:
                    outside_warns.append(f"{page}: {f}")
                else:
                    real.append(f)
            if real:
                if page in ("index.html", f"{week}/dashboard.html", f"{week}/history.html", f"{week}/regime.html"):
                    core_bad[page] = real
                else:
                    desk_bad[page] = real
        return core_bad, desk_bad, outside_warns

    core_bad, desk_bad, outside_warns = _split_faults(found)
    dropped: list[str] = []
    if not core_bad and desk_bad:
        bad_desks = [Path(p).stem for p in desk_bad]
        kept = [d for d in ap.DESKS if (site_dir / week / f"{d}.html").is_file() and d not in bad_desks]
        if len(kept) < min_desks:
            preview = "; ".join(f"{p}: {fl[0]}" for p, fl in list(desk_bad.items())[:3])
            raise StageError(f"browser check failed on desks {bad_desks}; only {len(kept)} clean desks remain ({preview})")
        dropped = list(bad_desks)
        # Never move/delete upstream desk JSON files owned by Runner; exclude them during render instead.
        if re_render is not None:
            re_render()
        else:
            render.render_public_site(
                reports_dir, ROOT / "src" / "market_research" / "templates",
                site_dir, ROOT / "content" / "playbook.md", excluded_desks=set(dropped),
            )
        found = check_fn(site_dir, _preflight_pages(site_dir, week), shots)
        core_bad, desk_bad, more_outside = _split_faults(found)
        outside_warns += more_outside
    if core_bad or desk_bad:
        atomic_json(shots / "result.json", {"ok": False, "core_faults": core_bad, "desk_faults": desk_bad,
                                            "dropped": dropped, "warnings": outside_warns})
        raise StageError(f"browser faults: {core_bad | desk_bad}")
    result = {"ok": True, "faults": {}, "dropped": dropped, "warnings": outside_warns,
              "site_hash": site_hash(site_dir)}
    atomic_json(shots / "result.json", result)
    return result


def _send_alert(key: str, subject: str, body: str, *, job_dir: Path, shadow: bool) -> None:
    state = jobs.JOBS / "alerts_sent.json"
    def _deliver(subj: str, txt: str) -> None:
        if shadow:
            job_dir.mkdir(parents=True, exist_ok=True)
            with open(job_dir / "alerts.log", "a", encoding="utf-8") as fh:
                fh.write(f"[{jobs.now()}] {subj}\n{txt}\n---\n")
            return
        publish.send_message(subj, txt, redact=True)
    notify.send_once(key, subject, body, state=state, send=_deliver)


def tick(*, asof: date | None = None, shadow: bool | None = None,
         from_stage: str | None = None, adopt_stage: str | None = None,
         reports_dir: Path = REPORTS, work_override: Any = None,
         now_fn: Any = None) -> dict[str, Any]:
    """Run one autopilot tick under an exclusive lock."""
    cfg = load_config()
    use_shadow = (cfg["autopilot"]["mode"] != "live") if shadow is None else shadow
    now_dt = (now_fn() if now_fn else datetime.now(ap.SGT))
    friday = asof or ap.edition_date(now_dt)
    if friday is None:
        return {"status": "outside_window", "at": now_dt.isoformat()}
    week = metrics.iso_week_label(pd.Timestamp(friday))
    lock_file = jobs.JOBS / "autopilot.lock"
    with publish._exclusive_lock(lock_file) as acquired:
        if not acquired:
            return {"status": "locked", "week": week}
        job_id = f"autopilot-{week}" + ("-shadow" if use_shadow else "")
        jdir = jobs.job_dir(job_id)
        jdir.mkdir(parents=True, exist_ok=True)
        effective_reports = (jdir / "reports") if (use_shadow and reports_dir == REPORTS and work_override is None) else reports_dir
        wdir = effective_reports / week
        if (wdir / "narrative.md").exists() and not use_shadow:
            _backup_if_public(jdir, wdir)
        accts = list(jobs.load_settings()["agy"]["accounts"])
        rel_rep = effective_reports.resolve().relative_to(ROOT.resolve()).as_posix() if ROOT.resolve() in effective_reports.resolve().parents else str(effective_reports)
        ctx = AgentContext(job_id, accts[0], accounts=accts, min_quota_pct=int(cfg["autopilot"]["min_quota_pct"]),
                           default_model=cfg["models"].get("writer") or None,
                           facts_path=f"{rel_rep}/{week}/facts.txt")
        work = work_override or Work(friday, jdir, ctx, reports_dir=effective_reports, cfg=cfg, shadow=use_shadow)
        stages = ap.build_stages(
            work, desks=ap.DESKS, min_desks=int(cfg["autopilot"]["min_desks"]),
            videos=bool(cfg["video"]["enabled"]) or use_shadow,
        )
        cutoffs = None if asof is not None else ap.cutoffs(friday)
        runner = Runner(ctx, stages, jdir, ROOT, now=(now_fn or (lambda: datetime.now(timezone.utc))),
                        log=lambda msg: jobs._log(job_id, msg), cutoffs=cutoffs)
        if from_stage:
            runner.reset(from_stage)
        if adopt_stage:
            runner.adopt(adopt_stage)
            return {"status": "adopted", "week": week, "stage": adopt_stage}
        jobs.write_status(job_id, id=job_id, agent="agy", kind="autopilot", shadow=use_shadow, week=week,
                          asof=friday.isoformat(), state="running", phase="ticking", pid=os.getpid(),
                          created_ts=jdir.stat().st_ctime)
        out = runner.run()
        _write_report(jdir, week, out, use_shadow)
        if "publish" in out.gone and not use_shadow:
            _restore_public_backup(jdir, wdir)
        for key, subj, body in ap.alerts(week, out, videos=bool(cfg["video"]["enabled"]) and not use_shadow):
            _send_alert(key, subj, body, job_dir=jdir, shadow=use_shadow)
        if "publish" in out.gone:
            state = "failed"
        elif out.waiting:
            state = "waiting"
        elif "publish" in out.done:
            state = "done"
        else:
            state = "waiting" if any(s.id not in out.done and s.id not in out.gone for s in stages) else "failed"
        jobs.write_status(job_id, state=state, phase=state,
                          resume_after=out.resume_after.isoformat() if out.resume_after else None)
        return {"status": state, "week": week, "job_id": job_id, "done": len(out.done),
                "waiting": out.waiting, "failed": out.failed, "gone": out.gone}


def report_crash() -> int:
    """Alert hook for systemd `OnFailure=` (`mr autopilot --report-crash`)."""
    week = metrics.iso_week_label(metrics.default_asof())
    _send_alert(f"crash:{week}:{datetime.now(timezone.utc):%Y%m%d%H}",
                f"Autopilot crashed ({week})",
                "Check journalctl --user -u market-autopilot.service and uv run mr autopilot --status",
                job_dir=jobs.JOBS, shadow=(load_config()["autopilot"]["mode"] != "live"))
    return 0


def format_status(asof: date | None = None, *, shadow: bool | None = None) -> str:
    cfg = load_config()
    use_shadow = (cfg["autopilot"]["mode"] != "live") if shadow is None else shadow
    friday = asof or ap.edition_date(datetime.now(ap.SGT)) or metrics.default_asof().date()
    week = metrics.iso_week_label(pd.Timestamp(friday))
    job_id = f"autopilot-{week}" + ("-shadow" if use_shadow else "")
    rp = jobs.job_dir(job_id) / "report.md"
    if rp.is_file():
        return rp.read_text(encoding="utf-8")
    return f"No autopilot report yet for {job_id}."
