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
    models = {"writer": "", "reviewer": "gemini-helium-xhigh"} | raw.get("models", {})
    video = {
        "enabled": False,
        "alert_at_sgd": [8.00, 12.50],
        "max_takes": 3,
        "default_plate": "atrium_dawn",
        "plates": {},
    } | raw.get("video", {})
    return {"autopilot": auto, "models": models, "video": video}


class AgentContext:
    """Context object expected by `autopilot.agent_stage`."""

    def __init__(self, job_id: str, account: str, *, min_quota_pct: int = 15,
                 default_model: str | None = None):
        self.job_id = job_id
        self.account = account
        self.min_quota_pct = min_quota_pct
        self.default_model = default_model
        self.notes: list[dict[str, Any]] = []

    def quota(self) -> tuple[float | None, datetime | None]:
        return doctor.query_agy_quota(self.account)

    def now(self) -> datetime:
        return datetime.now(timezone.utc)

    def guard(self, outputs: set[Path]) -> jobs.Guard:
        return jobs.Guard(self.job_id, set(outputs))

    def agent(self, prompt: str, *, label: str, writable: list[Path], model: str | None = None,
              timeout_s: int = 3600, schema: dict | None = None, conversation: str | None = None) -> AgentResult:
        settings = jobs.agy_settings(writable)
        return jobs.run_agent_full(
            self.job_id, "agy", prompt, self.account, label, model or self.default_model,
            timeout_s=timeout_s, settings=settings, conversation=conversation, json_schema=schema,
        )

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


def _review_desk_evidence(
    ctx: AgentContext,
    w: Path,
    desk: str,
    *,
    writer_model: str | None = None,
    reviewer_model: str | None = None,
    link_checker: Any = None,
) -> dict[str, Any]:
    """Run deterministic audit, safe link checks, independent review, one repair round, and deletion fallback."""
    from . import evidence

    desk_path = w / "desks" / f"{desk}.json"
    ev_path = w / "evidence" / f"{desk}.json"
    review_path = w / "evidence" / f"{desk}.review.json"
    errs = desks_mod.check_desk(w, desk)[0]
    if errs:
        raise StageError("; ".join(errs[:5]))
    if not ev_path.is_file() or not (PROMPTS / "evidence_review.md").is_file():
        return {"reviewed": "desk-check", "reviewer_model": reviewer_model}

    schema_path = PROMPTS / "evidence_review.schema.json"
    schema = json.loads(schema_path.read_text(encoding="utf-8")) if schema_path.is_file() else None
    _, doubts = desks_mod.audit_desk_file(w, desk)
    link_fn = link_checker or desks_mod.check_desk_links
    link_errs, link_warns = link_fn(w, desk)

    def _load_claims() -> list[dict[str, Any]]:
        raw = json.loads(ev_path.read_text(encoding="utf-8"))
        return [c for c in (raw.get("claims") or []) if isinstance(c, dict)] if isinstance(raw, dict) else []

    def _build_prompt(target_ids: list[str] | None, extra_doubts: list[str]) -> str:
        tmpl = (PROMPTS / "evidence_review.md").read_text(encoding="utf-8")
        asof_str = ""
        snap_path = w / "snapshot.json"
        if snap_path.is_file():
            try:
                asof_str = str(json.loads(snap_path.read_text(encoding="utf-8")).get("asof") or "")
            except (OSError, json.JSONDecodeError):
                asof_str = ""
        doubt_txt = "\n".join(f"- {d}" for d in extra_doubts) if extra_doubts else "none"
        prompt = (
            tmpl.replace("{DESK}", desk)
            .replace("{WEEK}", w.name)
            .replace("{ASOF}", asof_str)
            .replace("{DOUBTS}", doubt_txt)
        )
        if target_ids is not None:
            prompt += "\n\nReview ONLY these changed claim ids: " + ", ".join(target_ids)
        return prompt

    claims = _load_claims()
    expected_ids = {str(c.get("id")) for c in claims if c.get("id")}
    res = ctx.agent(
        _build_prompt(None, [*doubts, *link_warns]),
        label=f"{desk}:review",
        writable=[],
        model=reviewer_model,
        schema=schema,
        conversation=None,
    )
    ctx.note(f"{desk}:review", res)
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
            f"Repair the failing claims in `reports/{w.name}/desks/{desk}.json` and "
            f"`reports/{w.name}/evidence/{desk}.json`.\n\nFailing items:\n"
            + "\n".join(repair_lines)
        )
        rep_res = ctx.agent(repair_prompt, label=f"{desk}:repair", writable=[desk_path, ev_path], model=writer_model)
        ctx.note(f"{desk}:repair", rep_res)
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
        # Only review changed claims; unchanged failing claims remain failing below.
        if changed_ids:
            rr_res = ctx.agent(
                _build_prompt(changed_ids, [*doubts_after, *link_warns]),
                label=f"{desk}:review2",
                writable=[],
                model=reviewer_model,
                schema=schema,
                conversation=None,
            )
            ctx.note(f"{desk}:review2", rr_res)
            if not rr_res.ok:
                raise StageError(f"evidence re-review failed: {rr_res.reason}")
            rr_verdicts = _check_verdicts(rr_res.structured, set(changed_ids))
            missing_items = [v for v in rr_verdicts if str(v.get("claim_id")) == "missing" and v["verdict"] != "supported"]
            for v in rr_verdicts:
                cid = str(v.get("claim_id") or "")
                if cid and cid != "missing":
                    verdict_map[cid] = v
        verdict_map = {cid: v for cid, v in verdict_map.items() if cid in after_by_id}
        merged_verdicts = list(verdict_map.values()) + missing_items
        atomic_json(review_path, {"desk_id": desk, "verdicts": merged_verdicts, "link_errors": link_errs})

        still_bad = _bad_list(merged_verdicts, link_errs)
        # Ensure unchanged claims that failed round 1 are still caught if still present.
        seen_bad = {str(x.get("claim_id")) for x in still_bad}
        for cid in sorted(recheck_ids):
            v = verdict_map.get(cid)
            if v and v["verdict"] != "supported" and cid not in seen_bad:
                still_bad.append(v)
        if still_bad:
            deleted = True
            del_ids = {str(x.get("claim_id")) for x in still_bad if x.get("claim_id") and x.get("claim_id") != "missing"}
            del_spans = [
                (str(before_claims.get(cid, {}).get("where") or ""), str(before_claims.get(cid, {}).get("span") or ""))
                for cid in del_ids
            ]
            del_lines = [f"- {x['claim_id']}: {x.get('reason', '')}" for x in still_bad]
            del_prompt = (
                f"These claims still failed review after one repair. Delete the offending sentences from "
                f"`reports/{w.name}/desks/{desk}.json` and remove their entries from "
                f"`reports/{w.name}/evidence/{desk}.json`:\n" + "\n".join(del_lines)
            )
            del_res = ctx.agent(del_prompt, label=f"{desk}:delete", writable=[desk_path, ev_path], model=writer_model)
            ctx.note(f"{desk}:delete", del_res)
            if not del_res.ok:
                raise StageError(f"evidence deletion step failed: {del_res.reason}")
            errs = desks_mod.check_desk(w, desk)[0]
            if errs:
                raise StageError("after deletion: " + "; ".join(errs[:5]))
            link_errs_final, _ = link_fn(w, desk)
            if link_errs_final:
                raise StageError("after deletion link errors: " + "; ".join(link_errs_final[:5]))
            final_desk = json.loads(desk_path.read_text(encoding="utf-8"))
            final_blocks = evidence.blocks(final_desk)
            final_ids = {str(c.get("id")) for c in _load_claims() if c.get("id")}
            leftover = sorted(del_ids & final_ids)
            if leftover:
                raise StageError("failing claim(s) still present after deletion: " + ", ".join(leftover))
            leftover_spans = [sp for wh, sp in del_spans if len(sp) >= 12 and sp in final_blocks.get(wh, "")]
            if leftover_spans:
                raise StageError("failing claim text still present after deletion: " + ", ".join(repr(s) for s in leftover_spans))
            if any(x.get("claim_id") == "missing" for x in still_bad):
                # Re-confirm missing claim is no longer present.
                chk = ctx.agent(
                    _build_prompt([], []),
                    label=f"{desk}:review3",
                    writable=[],
                    model=reviewer_model,
                    schema=schema,
                    conversation=None,
                )
                ctx.note(f"{desk}:review3", chk)
                if not chk.ok:
                    raise StageError(f"post-deletion review failed: {chk.reason}")
                final_v = _check_verdicts(chk.structured, set())
                if any(v["verdict"] != "supported" for v in final_v):
                    raise StageError("unsourced claim still present after deletion")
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
                wkey = str(item.get("key") or item.get("watch_key") or "")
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


def _run_mr(args: list[str], *, timeout_s: int = 1800) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["uv", "run", "mr", *args], cwd=ROOT, capture_output=True, text=True, timeout=timeout_s
    )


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

    def _fill(self, name: str, **extra: str) -> str:
        text = (PROMPTS / name).read_text(encoding="utf-8")
        vals = {"WEEK": self.week, "ASOF": self.asof_str, "PREV_WEEK": self.prev_week,
                "PREV_NOTE": (f" Last week's report is in `reports/{self.prev_week}/`; continue its threads."
                              if (self.reports_dir / self.prev_week / "narrative.md").exists()
                              else " There is no previous week's report, so start the threads fresh.")}
        vals.update(extra)
        for k, v in vals.items():
            text = text.replace("{" + k + "}", v)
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
            return [w / "snapshot.json", w / "weekly_closes.csv"]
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

        if step == "fetch":
            try:
                lagged = publish.lagged_us_closes(self.asof)
            except Exception:  # noqa: BLE001 — let fetch report real outages
                lagged = []
            if lagged:
                raise Waiting(f"late closes: {', '.join(lagged[:6])}", self.ctx.now() + timedelta(minutes=30))
            res = _run_mr(["fetch", "--asof", self.asof_str])
            if res.returncode != 0:
                raise StageError((res.stdout + res.stderr)[-1200:])
            snap = self._snap() or {}
            blockers = check_mod.data_blockers(snap)
            if blockers:
                raise StageError("data_blockers: " + "; ".join(blockers))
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
                           model=writer_model)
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
            prompt = self._fill("storyboard_architect.md", DESK=desk) + (
                f"\n\nWrite `reports/{self.week}/video/desks/{desk}/storyboard.json` and update only the `video` key "
                f"in `reports/{self.week}/desks/{desk}.json`."
            )
            def _val_board(_r: AgentResult) -> list[str]:
                restored = _restore_non_video_keys(dpath, before)
                desk_data = json.loads(dpath.read_text(encoding="utf-8"))
                try:
                    sb = json.loads(sb_path.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError) as exc:
                    return [f"storyboard.json invalid JSON: {exc}"]
                errs, _ = storyboard_check.validate_storyboard(sb, desk_json=desk_data, snapshot=self._snap())
                if restored:
                    self.ctx.notes.append({"label": f"{desk}:board", "restored_keys": restored})
                return errs
            ap.agent_stage(self.ctx, f"{desk}:board", prompt, [dpath, sb_path], _val_board, model=writer_model)
            return None

        if step == "diagrams" and desk:
            res = _run_mr(["video-diagrams", "--asof", self.asof_str, "--desk", desk], timeout_s=600)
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
            blockers = check_mod.publish_blockers(w, strict=True)
            if blockers:
                raise StageError("publish_blockers: " + "; ".join(blockers[:5]))
            pf_path = self.job_dir / "preflight" / "result.json"
            pf = json.loads(pf_path.read_text(encoding="utf-8")) if pf_path.is_file() else {}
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
    dur = float(stream.get("duration") or 0.0)
    if dur <= 0:
        errs.append("duration <= 0")
    elif expected_dur_s is not None and abs(dur - expected_dur_s) > 0.5:
        errs.append(f"duration {dur:.2f}s differs from expected {expected_dur_s:.2f}s")
    qa = run(
        ["ffmpeg", "-hide_banner", "-nostats", "-i", str(mp4_path),
         "-vf", "blackdetect=d=3:pix_th=0.10,freezedetect=n=-60dB:d=8",
         "-af", "ebur128=peak=true", "-f", "null", "-"],
        capture_output=True, text=True, check=False,
    )
    log = (qa.stderr or "") + "\n" + (qa.stdout or "")
    if "black_duration:" in log:
        errs.append("long black stretch detected")
    if "freeze_duration:" in log:
        errs.append("long frozen stretch detected")
    m = re.findall(r"\bI:\s*(-?\d+(?:\.\d+)?)\s*LUFS", log)
    if m:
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

    def _score_key(line: dict[str, Any]) -> tuple[int, float]:
        return (0 if voice_check.needs_retake(line) else 1, float(line.get("match") or 0.0))

    for attempt in range(1, max_takes + 1):
        res = _run_mr(["video-build", "--asof", work.asof_str, "--desk", desk, "--audio-only"], timeout_s=1800)
        if res.returncode != 0:
            raise StageError((res.stdout + res.stderr)[-1200:])
        if not qa_path.is_file():
            break
        qa = json.loads(qa_path.read_text(encoding="utf-8"))
        lines = [ln for ln in (qa.get("lines") or []) if isinstance(ln, dict)]
        need_more: list[str] = []
        for ln in lines:
            lk = f"{ln.get('beat_id')}:t{ln.get('turn_index')}"
            sk = _score_key(ln)
            used_take = cur_takes.get(lk, 1)
            if lk not in best or sk > best[lk][0]:
                best[lk] = (sk, used_take)
            if voice_check.needs_retake(ln) and attempt < max_takes:
                cur_takes[lk] = attempt + 1
                need_more.append(lk)
        if not need_more:
            break
        atomic_json(takes_path, cur_takes)

    if best:
        atomic_json(takes_path, {k: v[1] for k, v in sorted(best.items())})
    return {"checked": len(best), "retakes": max(cur_takes.values(), default=1) - 1}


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
            prompt = tmpl.replace("{DESK}", desk).replace("{WEEK}", work.week).replace("{SHEET}", str(sheet_path))
            res = work.ctx.agent(prompt, label=f"{desk}:frames", writable=[], model=work.cfg["models"].get("reviewer") or None)
            work.ctx.note(f"{desk}:frames", res)
            if not res.ok:
                # At most one storyboard-only fix; narration is already paid for and untouched.
                fix_res = work.ctx.agent(
                    f"Fix layout issues only in `reports/{work.week}/video/desks/{desk}/storyboard.json`. Do not change narration or desk text.",
                    label=f"{desk}:frames_fix", writable=[sb_path], model=work.cfg["models"].get("writer") or None,
                )
                work.ctx.note(f"{desk}:frames_fix", fix_res)
                if not fix_res.ok:
                    raise StageError(f"{desk}: frame fix failed: {fix_res.reason}")
                sheet_path, blanks = _render_sheet()
                if blanks:
                    raise StageError(f"{desk}: blank frames after fix: {', '.join(blanks)}")
        atomic_json(dv / "frames.json", {"ok": True, "sheet": str(sheet_path), "scenes": len(scenes)})
        return {"scenes": len(scenes)}
    if step == "film":
        res = _run_mr(["video-build", "--asof", work.asof_str, "--desk", desk, "--skip-tts"], timeout_s=3600)
        if res.returncode != 0:
            raise StageError((res.stdout + res.stderr)[-1200:])
        tl = json.loads((dv / "timeline.json").read_text(encoding="utf-8")) if (dv / "timeline.json").is_file() else {}
        exp_dur = float(tl["duration_in_frames"]) / float(tl.get("fps") or 24) if tl.get("duration_in_frames") else None
        errs = _check_film(dv / "final.mp4", exp_dur)
        if errs:
            raise StageError(f"{desk}: film check failed: " + "; ".join(errs))
        th = _run_mr(["video-thumbnail", "--asof", work.asof_str, "--desk", desk], timeout_s=180)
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
                privacy="public",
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
        files, latest = publish.build_site()
        pub = publish.deploy_vercel(publish.SITE_DIR, latest_week=latest)
        import requests
        uploaded_desks = [
            d for d in work.desks if (work.wdir / "video" / "desks" / d / "published.json").is_file()
        ]
        for d in uploaded_desks:
            pj = json.loads((work.wdir / "video" / "desks" / d / "published.json").read_text(encoding="utf-8"))
            vid = pj.get("video_id")
            if vid:
                r = requests.get(f"{pub['url'].rstrip('/')}/{work.week}/{d}.html", timeout=30)
                if not r.ok or vid not in r.text:
                    raise StageError(f"live embed check failed for {work.week}/{d}.html ({vid})")
            youtube.prune_desk_intermediates(work.wdir / "video" / "desks" / d, ROOT / "video" / "out" / "desks" / d)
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
    pages = ["index.html", f"{week}/dashboard.html", f"{week}/regime.html"]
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
                if "outside file failed:" in f:
                    outside_warns.append(f"{page}: {f}")
                else:
                    real.append(f)
            if real:
                if page in ("index.html", f"{week}/dashboard.html", f"{week}/regime.html"):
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
            raise StageError(f"browser check failed on desks {bad_desks}; only {len(kept)} clean desks remain")
        for d in bad_desks:
            for src in (reports_dir / week / "desks" / f"{d}.json",):
                if src.is_file():
                    dst = job_dir / "left_out" / src.name
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    shutil.move(str(src), str(dst))
                    dropped.append(d)
        if re_render is not None:
            re_render()
        else:
            render.render_public_site(reports_dir, ROOT / "src" / "market_research" / "templates",
                                      site_dir, ROOT / "content" / "playbook.md")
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
        wdir = reports_dir / week
        if (wdir / "narrative.md").exists() and not use_shadow:
            _backup_if_public(jdir, wdir)
        acct = jobs.load_settings()["agy"]["accounts"][0]
        ctx = AgentContext(job_id, acct, min_quota_pct=int(cfg["autopilot"]["min_quota_pct"]),
                           default_model=cfg["models"].get("writer") or None)
        work = work_override or Work(friday, jdir, ctx, reports_dir=reports_dir, cfg=cfg, shadow=use_shadow)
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
        jobs.write_status(job_id, id=job_id, agent="agy", kind="autopilot", week=week,
                          asof=friday.isoformat(), state="running", phase="ticking", pid=os.getpid(),
                          created_ts=jdir.stat().st_ctime)
        out = runner.run()
        _write_report(jdir, week, out, use_shadow)
        if "publish" in out.gone and not use_shadow:
            _restore_public_backup(jdir, wdir)
        for key, subj, body in ap.alerts(week, out, videos=bool(cfg["video"]["enabled"]) and not use_shadow):
            _send_alert(key, subj, body, job_dir=jdir, shadow=use_shadow)
        state = "done" if ("publish" in out.done and (not cfg["video"]["enabled"] or out.finished(stages, "video"))) else (
            "failed" if "publish" in out.gone else "waiting"
        )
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
