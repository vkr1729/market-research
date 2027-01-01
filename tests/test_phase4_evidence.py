"""Phase 4 integration tests: evidence rendering, link checks/cache, reviewer flow, data traps, M10 tolerance."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from market_research import autopilot_runner as ar
from market_research import desks, facts, render
from market_research.agent_io import AgentResult
from market_research.stages import StageError
from market_research.video import context_pack, script_check, storyboard_check

ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = ROOT / "src" / "market_research" / "templates"


def _snap() -> dict[str, Any]:
    return {
        "week": "2026-W52",
        "asof": "2026-12-25",
        "generated_at": "2026-12-26T00:00:00Z",
        "groups": {"order": ["Equities", "Rates"], "labels": {"Equities": "Equities", "Rates": "Rates"}},
        "regime": {"score": 5, "max": 8, "label": "Constructive", "pillars": []},
        "instruments": [
            {
                "key": "spx",
                "label": "S&P 500",
                "group": "Equities",
                "unit": "price",
                "last": 7431.0,
                "chg_1w": 1.77,
                "chg_1m": 2.1,
                "chg_3m": 4.2,
                "chg_ytd": 12.3,
                "vs_200d": 0.5,
                "z_1w": 0.8,
                "last_date": "2026-12-24",
            },
            {
                "key": "us10y",
                "label": "10Y Treasury",
                "group": "Rates",
                "unit": "yield",
                "last": 5.04,
                "chg_1w": -6.0,
                "chg_1m": 4.0,
                "chg_3m": 10.0,
                "chg_ytd": 20.0,
                "vs_200d": 1.0,
                "z_1w": -0.4,
                "last_date": "2026-12-24",
            },
        ],
        "positioning": [],
        "breadth": {},
        "liquidity": {},
    }


def _desk_and_evidence(
    *,
    headline: str = "S&P 500 rose +1.77%",
    paragraph: str = "The S&P 500 rose +1.77% while Reuters reported calm holiday trading.",
    claims: list[dict[str, Any]] | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    desk = {
        "schema_version": "1.0",
        "desk_id": "equities",
        "week": "2026-W52",
        "mode": "active",
        "thesis_headline": headline,
        "deck": "Calm tape into year-end.",
        "essay_paragraphs": [{"id": "p1", "text": paragraph}],
        "sources": [{"name": "FRED", "url": "https://fred.stlouisfed.org"}],
    }
    if claims is None:
        claims = [
            {
                "id": "c1",
                "kind": "figure",
                "where": "headline",
                "span": "+1.77%",
                "calc": {"op": "value", "args": ["instruments.spx.chg_1w"]},
                "note": "S&P 500 weekly return from snapshot.",
            },
            {
                "id": "c2",
                "kind": "figure",
                "where": "p1",
                "span": "+1.77%",
                "calc": {"op": "value", "args": ["instruments.spx.chg_1w"]},
                "note": "S&P 500 1w change (<script>alert(1)</script>).",
            },
            {
                "id": "c3",
                "kind": "news",
                "where": "p1",
                "span": "Reuters reported calm holiday trading",
                "url": "https://example.com/holiday",
                "source_name": "Reuters",
                "published": "2026-12-24",
                "quote": "Calm holiday trading lifted stocks quietly",
            },
        ]
    return desk, {"desk_id": "equities", "claims": claims}


def _write_week(tmp_path: Path, desk: dict[str, Any], ev: dict[str, Any] | None) -> Path:
    wdir = tmp_path / "2026-W52"
    (wdir / "desks").mkdir(parents=True, exist_ok=True)
    (wdir / "evidence").mkdir(parents=True, exist_ok=True)
    (wdir / "snapshot.json").write_text(json.dumps(_snap()), encoding="utf-8")
    (wdir / "desks" / "equities.json").write_text(json.dumps(desk), encoding="utf-8")
    if ev is not None:
        (wdir / "evidence" / "equities.json").write_text(json.dumps(ev), encoding="utf-8")
    return wdir


def test_desk_page_with_and_without_evidence_and_escapes(tmp_path: Path) -> None:
    snap = _snap()
    desk, ev = _desk_and_evidence(
        paragraph="The S&P 500 rose +1.77% while <b>raw</b> and Reuters reported calm holiday trading.",
    )
    w_ev = _write_week(tmp_path / "with_ev", desk, ev)
    out_ev = tmp_path / "out_ev"
    base_ctx = {
        "by_key": {r["key"]: r for r in snap["instruments"]},
        "groups": {},
        "positioning": {},
        "available_desks": {"equities"},
        "prev_week": None,
        "next_week": None,
        "liquidity": {},
        "ytd_label": "YTD",
        "ytd_note": "",
        "sofr_rates": {},
    }
    ctx_ev = render._build_desk_context(
        w_ev, "equities", desk, snap, {}, base_ctx,
        mode="public", embed_unlisted=False,
    )
    html_ev = render._make_template_env(TEMPLATES).get_template("desk.html.j2").render(**ctx_ev)
    assert 'class="ev"' in html_ev
    assert 'class="ev-pop"' in html_ev
    assert 'class="ev-link"' in html_ev
    assert 'popovertarget="ev-equities-c2"' in html_ev
    assert "<script>alert(1)</script>" not in html_ev
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html_ev
    assert "<b>raw</b>" not in html_ev
    assert "&lt;b&gt;raw&lt;/b&gt;" in html_ev
    assert str(out_ev)  # silence unused

    # Older week without evidence file keeps plain rendering without popovers.
    w_old = _write_week(tmp_path / "no_ev", desk, None)
    ctx_old = render._build_desk_context(
        w_old, "equities", desk, snap, {}, base_ctx,
        mode="public", embed_unlisted=False,
    )
    html_old = render._make_template_env(TEMPLATES).get_template("desk.html.j2").render(**ctx_old)
    assert 'class="ev"' not in html_old
    assert 'class="ev-link"' not in html_old
    assert "S&amp;P 500 rose +1.77%" in html_old


def test_check_desk_links_statuses_and_cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from market_research import links

    monkeypatch.setattr(links, "_resolve", lambda _h: ["93.184.216.34"])
    desk, ev = _desk_and_evidence(
        paragraph="One two three four five six.",
        claims=[
            {"id": "ok", "kind": "news", "where": "p1", "span": "One", "url": "https://a.example/1",
             "source_name": "A", "published": "2026-12-24", "quote": "alpha beta gamma delta"},
            {"id": "blk", "kind": "news", "where": "p1", "span": "two", "url": "https://b.example/2",
             "source_name": "B", "published": "2026-12-24", "quote": "alpha beta gamma delta"},
            {"id": "mis", "kind": "news", "where": "p1", "span": "three", "url": "https://c.example/3",
             "source_name": "C", "published": "2026-12-24", "quote": "not on that page at all"},
            {"id": "dead", "kind": "news", "where": "p1", "span": "four", "url": "https://d.example/4",
             "source_name": "D", "published": "2026-12-24", "quote": "alpha beta gamma delta"},
            {"id": "priv", "kind": "news", "where": "p1", "span": "five", "url": "http://127.0.0.1/secret",
             "source_name": "E", "published": "2026-12-24", "quote": "alpha beta gamma delta"},
        ],
    )
    wdir = _write_week(tmp_path, desk, ev)
    calls: list[str] = []

    class _Resp:
        def __init__(self, status: int, text: str, url: str) -> None:
            self.status_code = status
            self._body = text.encode("utf-8")
            self.encoding = "utf-8"
            self.url = url
            self.headers = {"Content-Type": "text/html"}

        def __enter__(self) -> _Resp:
            return self

        def __exit__(self, *_a: Any) -> None:
            pass

        def iter_content(self, _chunk: int):
            yield self._body

        def close(self) -> None:
            pass

    def _fake_get(url: str, **_kw: Any) -> _Resp:
        calls.append(url)
        if "a.example" in url:
            return _Resp(200, "<p>alpha beta gamma delta</p>", url)
        if "b.example" in url:
            return _Resp(403, "Forbidden", url)
        if "c.example" in url:
            return _Resp(200, "<p>something completely different</p>", url)
        return _Resp(404, "Not found", url)

    errs, warns = desks.check_desk_links(wdir, "equities", get=_fake_get)
    assert len(calls) == 4  # private URL refused before fetching
    assert len(warns) == 1 and warns[0].startswith("blk:")
    assert any(e.startswith("mis: link check quote_missing") for e in errs)
    assert any(e.startswith("dead: link check dead") for e in errs)
    assert any(e.startswith("priv: link check refused") for e in errs)
    assert (wdir / "evidence" / "equities.links.json").is_file()

    # Second run inside 1-day TTL caches terminal verdicts (verified/dead/quote_missing) and retries transient 403.
    calls.clear()
    errs2, warns2 = desks.check_desk_links(wdir, "equities", get=_fake_get)
    assert calls == ["https://b.example/2"]
    assert errs2 == errs and warns2 == warns


class _FakeCtx:
    def __init__(self, handler) -> None:
        self.handler = handler
        self.calls: list[dict[str, Any]] = []
        self.notes: list[dict[str, Any]] = []

    def agent(self, prompt: str, *, label: str, writable: list[Path], model: str | None = None,
              timeout_s: int = 3600, schema: dict | None = None, conversation: str | None = None) -> AgentResult:
        self.calls.append({"prompt": prompt, "label": label, "writable": writable, "model": model,
                           "schema": schema, "conversation": conversation})
        return self.handler(prompt, label, writable, model, schema, conversation)

    def note(self, label: str, res: AgentResult) -> None:
        self.notes.append({"label": label, "ok": res.ok})


def test_reviewer_rejects_skipped_claim(tmp_path: Path) -> None:
    desk, ev = _desk_and_evidence()
    wdir = _write_week(tmp_path, desk, ev)

    def _handler(_p, label, _w, _m, _s, conv):
        assert conv is None
        assert label == "equities:review"
        return AgentResult(ok=True, structured={"desk_id": "equities", "verdicts": [
            {"claim_id": "c1", "verdict": "supported", "reason": "", "evidence_url": "", "suggested_text": ""},
            # intentionally omit c2 and c3
        ]})

    ctx = _FakeCtx(_handler)
    with pytest.raises(StageError, match="skipped claim id"):
        ar._review_desk_evidence(ctx, wdir, "equities", reviewer_model="rev-m", link_checker=lambda *_: ([], []))


def test_claim_failing_after_repair_triggers_deletion_then_fails_if_left(tmp_path: Path) -> None:
    desk, ev = _desk_and_evidence()
    wdir = _write_week(tmp_path / "a", desk, ev)

    def _all_verdicts_round1():
        return {"desk_id": "equities", "verdicts": [
            {"claim_id": "c1", "verdict": "supported", "reason": "", "evidence_url": "", "suggested_text": ""},
            {"claim_id": "c2", "verdict": "supported", "reason": "", "evidence_url": "", "suggested_text": ""},
            {"claim_id": "c3", "verdict": "overstated", "reason": "Source is older.", "evidence_url": "", "suggested_text": ""},
        ]}

    # Case A: writer repairs c3, reviewer still rejects c3, writer leaves c3 in place -> StageError.
    def _bad_delete(_p, label, _w, _m, _s, _c):
        if label == "equities:review":
            return AgentResult(ok=True, structured=_all_verdicts_round1())
        if label == "equities:repair":
            ev_data = json.loads((wdir / "evidence" / "equities.json").read_text(encoding="utf-8"))
            ev_data["claims"][2]["quote"] = "Updated quote still not right"
            (wdir / "evidence" / "equities.json").write_text(json.dumps(ev_data), encoding="utf-8")
            return AgentResult(ok=True)
        if label == "equities:review2":
            return AgentResult(ok=True, structured={"desk_id": "equities", "verdicts": [
                {"claim_id": "c3", "verdict": "contradicted", "reason": "Still wrong.", "evidence_url": "", "suggested_text": ""},
            ]})
        # equities:delete does nothing -> must fail!
        return AgentResult(ok=True)

    ctx_fail = _FakeCtx(_bad_delete)
    with pytest.raises(StageError, match="still present after deletion"):
        ar._review_desk_evidence(ctx_fail, wdir, "equities", reviewer_model="rev-m", link_checker=lambda *_: ([], []))

    # Case B: writer actually deletes c3 on delete step -> passes.
    wdir_b = _write_week(tmp_path / "b", desk, ev)
    def _good_delete(_p, label, _w, _m, _s, _c):
        if label == "equities:review":
            return AgentResult(ok=True, structured=_all_verdicts_round1())
        if label == "equities:repair":
            ev_data = json.loads((wdir_b / "evidence" / "equities.json").read_text(encoding="utf-8"))
            ev_data["claims"][2]["quote"] = "Updated quote still not right"
            (wdir_b / "evidence" / "equities.json").write_text(json.dumps(ev_data), encoding="utf-8")
            return AgentResult(ok=True)
        if label == "equities:review2":
            return AgentResult(ok=True, structured={"desk_id": "equities", "verdicts": [
                {"claim_id": "c3", "verdict": "contradicted", "reason": "Still wrong.", "evidence_url": "", "suggested_text": ""},
            ]})
        if label == "equities:delete":
            d_data = json.loads((wdir_b / "desks" / "equities.json").read_text(encoding="utf-8"))
            d_data["essay_paragraphs"][0]["text"] = "The S&P 500 rose +1.77%."
            (wdir_b / "desks" / "equities.json").write_text(json.dumps(d_data), encoding="utf-8")
            ev_data = json.loads((wdir_b / "evidence" / "equities.json").read_text(encoding="utf-8"))
            ev_data["claims"] = [c for c in ev_data["claims"] if c["id"] != "c3"]
            (wdir_b / "evidence" / "equities.json").write_text(json.dumps(ev_data), encoding="utf-8")
            return AgentResult(ok=True)
        raise AssertionError(f"unexpected label {label}")

    ctx_ok = _FakeCtx(_good_delete)
    out = ar._review_desk_evidence(ctx_ok, wdir_b, "equities", reviewer_model="rev-m", link_checker=lambda *_: ([], []))
    assert out["repaired"] is True and out["deleted"] is True and out["claims"] == 2
    assert [c["label"] for c in ctx_ok.calls] == ["equities:review", "equities:repair", "equities:review2", "equities:delete"]
    assert all(c["model"] == "rev-m" and c["conversation"] is None and c["writable"] == []
               for c in ctx_ok.calls if c["label"].startswith("equities:review"))


def test_data_traps_in_facts_and_context_pack() -> None:
    snap = _snap()
    snap["asof"] = "2026-12-25"
    txt = facts.facts_text(snap)
    assert "## Data warnings (read first)" in txt
    assert "Christmas" in txt or "futures expiry" in txt.lower() or "quarter" in txt.lower()
    pack = context_pack.build_context_pack(snap, "equities")
    assert isinstance(pack.get("data_traps"), list) and pack["data_traps"]


def test_m10_precision_tolerance_and_storyboard_cited_values() -> None:
    assert script_check._unit_tolerance("pct", 1.77, 1.8) == pytest.approx(0.05)
    assert script_check._unit_tolerance("pct", 1.77, 1.77) == pytest.approx(0.005)
    assert script_check._unit_tolerance("bp", -6.0, -6) == pytest.approx(0.5)

    snap = _snap()
    sb = {
        "schema_version": "4.0",
        "desk_id": "equities",
        "desk_label": "Equities",
        "week": "2026-W52",
        "fps": 24,
        "scenes": [
            {"id": "hook_01", "archetype": "hook_title", "chapter": "", "start_cue": None,
             "headline": "Calm tape", "reveals": [], "props": {"headline": "Calm tape", "veo_theme": "equities_hall"}},
            {"id": "end", "archetype": "end_slate", "chapter": "", "start_cue": None,
             "headline": "Sources", "reveals": [], "sources": ["FRED"]},
        ],
        "cited_values": [{"ref": "instruments.spx.chg_1w", "value": 9.99, "unit": "pct"}],
    }
    errs, _ = storyboard_check.validate_storyboard(sb, snapshot=snap)
    assert any("storyboard cited_values" in e for e in errs)
