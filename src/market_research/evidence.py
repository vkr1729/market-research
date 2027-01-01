"""Every number and every cause in an essay must have a source. Code checks what code can; a reviewer checks the rest."""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from html import escape
from typing import Any

MAX_PER_PARAGRAPH, MAX_PER_SENTENCE = 6, 3
SCALES = {1, 100, 1000, 0.01, 0.001, 1e-6, 1e-9, 1e-12}
KINDS = {"figure", "news_figure", "news", "cause"}
MONTH = (r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|"
         r"nov(?:ember)?|dec(?:ember)?)")
# Digits that are names, dates or lengths of time rather than market figures.
NOT_FIGURES = tuple(re.compile(p, re.I) for p in (
    r"\b\d{4}-\d{2}(?:-\d{2}|\b)", r"\b\d{4}-W\d{1,2}\b",
    rf"\b{MONTH}\.?\s+\d{{1,2}}(?:st|nd|rd|th)?(?!\s*(?:%|bp|percent\b|[.,]\d))(?:\s*(?:[–-]|,|and|to)\s*\d{{1,2}}\b(?!\s*(?:%|bp|percent\b|[.,]\d)))*(?:,?\s+\d{{4}})?\b",
    rf"\b\d{{1,2}}(?:st|nd|rd|th)?\s+{MONTH}\b", r"(?<!\w)['’]\d{2}\b",
    r"\b(?:S&P|Nasdaq|Nifty|Russell|FTSE|Nikkei|Dow|CAC|STOXX|Euro Stoxx|ASX|CSI|DAX)(?:[- ]?(?:50|100|200|225|300|30|40|500|600|1000|2000|3000))\b",
    r"\bQ[1-4](?:\s+\d{4})?\b", r"\bH\.\d+(?:\.\d+)?\b", r"\bG-?(?:7|10|20)\b", r"\bSection\s+\d+\b", r"\bS\.\s*\d{3,5}\b",
    r"\b\d+s\d+s(?:\d+s)?\b", r"\bp\d{1,2}\b", r"(?<![$€£₹.\d])\b\d+[dwmy](?:\d+[dwmy])?\b",
    r"\b\d+(?:\s*[–-]\s*\d+)?[\s-]+(?:trading\s+|calendar\s+|business\s+)?(?:days?|weeks?|months?|years?|quarters?|sessions?|hours?|minutes?)\b",
    r"\b\d{1,2}:\d{2}\b", r"(?<![$€£₹\d,.])\b(?:19|20)\d{2}s?\b(?!\s*(?:%|bp|percent\b|,\d))",
))
FIGURE = re.compile(
    r"(?P<sign>[+−-]?)(?P<cur>[$€£₹]?)(?P<num>(?:\d+(?:,\d{3})*(?:\.\d+)?|\.\d+))"
    r"(?:\s?(?P<unit>%|percent\b|bps?\b|basis points?\b|percentage points?\b|points?\b|pp\b|x\b|×|σ|tn\b|bn\b|trillion\b|billion\b|million\b|[TBMK]\b|(?:st|nd|rd|th)\b))?", re.I)
UNITS = {"percent": "%", "bps": "bp", "basis point": "bp", "basis points": "bp", "percentage point": "pp", "percentage points": "pp", "point": "pt",
         "points": "pt", "×": "x", "trillion": "T", "tn": "T", "billion": "B", "bn": "B", "million": "M", "st": "th", "nd": "th", "rd": "th"}
DOWN = re.compile(r"\b(?:fell|fall(?:s|en|ing)?|down|lower|drop(?:s|ped)?|lost|los(?:es|ing)|declin\w+|slid|slipp?ed|shed|eased|narrow\w*|tighten\w*|"
                  r"below|under|drain\w*|shrank|cut|off|cheaper|weaken\w*|trail\w*|lagg\w*)\b", re.I)
UP = re.compile(r"\b(?:rose|ris(?:e|es|en|ing)|up|higher|gain\w*|added|climb\w*|jump\w*|advanc\w*|widen\w*|above|over|grew|increas\w*|"
                r"rall(?:y|ied)|surg\w*|strengthen\w*|outperform\w*)\b", re.I)
HEDGE = re.compile(r"\b(?:consistent with|one reading|suggests?|may|might|could|likely|appears?|seems?|probably|plausib\w+|in our reading)\b", re.I)


@dataclass(frozen=True)
class Figure:
    start: int
    end: int
    text: str
    value: float
    decimals: int
    unit: str       # "%", "bp", "pp", "pt", "x", "σ", "T", "B", "M", "K", "th", or ""
    signed: bool


def figures(text: str) -> list[Figure]:
    masked = text
    for pat in NOT_FIGURES:
        masked = pat.sub(lambda m: "\x00" * len(m[0]), masked)  # same length, so positions stay valid
    out: list[Figure] = []
    for m in FIGURE.finditer(masked):
        start, before = m.start(), masked[m.start() - 1] if m.start() else " "
        sign = m["sign"]
        if sign and (before.isalnum() or before in "%)\x00"):  # "4.00-4.25%" or masked "April 10-12%"
            sign, start = "", start + 1
        elif not sign and (before.isalpha() or before in ".,"):
            continue
        end = m.end("unit") if m["unit"] else m.end("num")
        if end < len(masked) and masked[end].isalpha():
            continue
        raw = (m["unit"] or "").lower()
        unit = UNITS.get(raw, raw.upper() if raw in ("t", "b", "m", "k") else raw)
        num = m["num"].replace(",", "")
        out.append(Figure(start, end, text[start:end], float(num) * (-1 if sign in ("−", "-") else 1),
                          len(num.partition(".")[2]), unit, bool(sign)))
    for i in range(len(out) - 2, -1, -1):  # "4.00–4.25%" and "4 to 6 bp": the first number shares the unit
        a, b = out[i], out[i + 1]
        if not a.unit and b.unit and re.fullmatch(r"\s*(?:[–-]|to|and|or)\s*", text[a.end:b.start]):
            out[i] = Figure(a.start, a.end, a.text, a.value, a.decimals, b.unit, a.signed)
    return out


# ---------------- what an essay consists of ----------------
def blocks(desk: dict) -> dict[str, str]:
    """Every text a reader sees, by the name that claims use in `where`: p1, p2, headline, deck, ..."""
    out = {"headline": desk.get("thesis_headline"), "deck": desk.get("deck"), "implication": desk.get("desk_implication"),
           "unchanged": desk.get("whats_unchanged")}
    for i, p in enumerate(desk.get("essay_paragraphs") or [], 1):
        out[f"p{i}"] = p.get("text") if isinstance(p, dict) else p
    return {k: v for k, v in out.items() if isinstance(v, str) and v.strip()}


def locate(text: str, claim: dict) -> tuple[int, int] | None:
    span, pos = claim.get("span") or "", -1
    for _ in range(int(claim.get("occurrence", 1))):
        pos = text.find(span, pos + 1)
        if not span or pos < 0:
            return None
    return pos, pos + len(span)


# ---------------- recomputing ----------------
def compute(calc: dict, lookup: Callable[[str], Any]) -> float:
    vals = []
    for ref in calc.get("args") or []:
        v = lookup(ref)
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            raise ValueError(f"{ref!r} is not a number in snapshot.json")
        vals.append(float(v))
    op, scale = calc.get("op"), calc.get("scale", 1)
    if scale not in SCALES:
        raise ValueError(f"scale {scale!r} is not allowed")
    if (op == "value" and len(vals) != 1) or (op in ("diff", "ratio", "pct_change") and len(vals) != 2) or not vals:
        raise ValueError(f"{op!r} has the wrong number of args")
    if op in ("ratio", "pct_change") and vals[1] == 0:
        raise ValueError("division by zero")
    got = {"value": lambda: vals[0], "diff": lambda: vals[0] - vals[1], "sum": lambda: sum(vals),
           "ratio": lambda: vals[0] / vals[1], "pct_change": lambda: (vals[0] / vals[1] - 1) * 100}.get(op)
    if got is None:
        raise ValueError(f"unknown op {op!r}")
    return got() * scale


def natural_unit(ref: str, lookup: Callable[[str], Any]) -> str | None:
    """Unit of an instrument field, by the same rules as facts.py. None means code cannot tell."""
    m = re.fullmatch(r"instruments\.([^.]+)\.(.+)", ref)
    kind = lookup(f"instruments.{m[1]}.unit") if m else None
    if kind and re.match(r"chg_|from_(?:hi|lo)", m[2]):
        return "%" if kind == "price" else "bp"
    return "%" if kind == "yield" and m[2] == "last" else None


def compare(fig: Figure, claim: dict, text: str, lookup: Callable[[str], Any]) -> tuple[list[str], list[str]]:
    """(errors, doubts). Doubts go to the reviewer: word order is a clue, not proof."""
    calc = claim.get("calc") or {}
    try:
        actual = compute(calc, lookup)
    except ValueError as exc:
        return [f"{fig.text!r}: {exc}"], []
    errors, doubts = [], []
    half = 0.5 * 10 ** -fig.decimals + 1e-9
    if abs(abs(actual) - abs(fig.value)) > half:
        errors.append(f"{fig.text!r}: data gives {actual:.{fig.decimals + 2}f}")
    elif fig.signed and abs(actual) > half and (actual < 0) != (fig.value < 0):
        errors.append(f"{fig.text!r}: wrong sign, data gives {actual:+.{fig.decimals}f}")
    elif not fig.signed and abs(actual) > half:
        before = re.split(r"[.;:](?=\s)", text[max(0, fig.start - 60): fig.start])[-1]
        after = re.split(r"[.,;:](?=\s|$)", text[fig.end: fig.end + 25])[0]
        near = [(len(before) - m.end(), way) for way, rx in ((-1, DOWN), (1, UP)) for m in rx.finditer(before)]
        near += [(m.start(), way) for way, rx in ((-1, DOWN), (1, UP)) for m in rx.finditer(after)]
        way = min(near)[1] if near else 0
        if actual < 0 and way == 0:
            doubts.append(f"{fig.text!r}: the data is negative ({actual:+.{fig.decimals}f}) but the text does not say so")
        elif way and (actual < 0) != (way < 0) and (
            calc.get("op") != "value" or any(re.search(r"\.(?:chg_|from_)", r) for r in (calc.get("args") or []))
        ) or way > 0 > actual:
            doubts.append(f"{fig.text!r}: the wording may point the wrong way, data gives {actual:+.{fig.decimals}f}")
    units = {u for r in calc.get("args") or [] if (u := natural_unit(r, lookup))} if calc.get("op") == "value" else set()
    if units and calc.get("scale", 1) == 1 and fig.unit not in units:
        errors.append(f"{fig.text!r}: the data is in {units.pop()}, the text says {fig.unit or 'nothing'}")
    return errors, doubts


# ---------------- the audit ----------------
def audit(desk: dict, evidence: dict, lookup: Callable[[str], Any]) -> tuple[list[str], list[str]]:
    texts, errors, doubts = blocks(desk), [], []
    claims = evidence.get("claims") or []
    by_id = {c.get("id"): c for c in claims}
    if len(by_id) != len(claims):
        errors.append("claim ids must be unique")
    spans: dict[str, list[tuple[int, int, dict]]] = {k: [] for k in texts}
    for c in claims:
        cid, kind, where = c.get("id"), c.get("kind"), c.get("where")
        at = locate(texts[where], c) if where in texts else None
        if kind not in KINDS or at is None:
            errors.append(f"{cid}: unknown kind {kind!r}" if kind not in KINDS else f"{cid}: span not found in {where!r}")
            continue
        text, inside = texts[where], [f for f in figures(texts[where]) if at[0] <= f.start and f.end <= at[1]]
        if kind == "cause":
            news = [s for s in c.get("support") or [] if by_id.get(s, {}).get("kind") in ("news", "news_figure")]
            sentence = next(
                (m.group(0) for m in re.finditer(r"[^.!?]+(?:[.!?](?!\s)[^.!?]*)*[.!?]?", text)
                 if m.start() <= at[0] and at[1] <= m.end()),
                text,
            )
            if c.get("strength") == "reported" and not news:
                errors.append(f"{cid}: a reported cause needs a supporting news claim")
            elif c.get("strength") == "inferred" and not HEDGE.search(sentence):
                errors.append(f"{cid}: our own inference must read as one (\"consistent with\", \"one reading is\")")
            elif c.get("strength") not in ("reported", "inferred"):
                errors.append(f"{cid}: strength must be 'reported' or 'inferred'")
            continue
        spans[where].append((*at, c))
        if kind == "figure":
            if len(inside) != 1:
                errors.append(f"{cid}: a figure span must hold exactly one number, {c['span']!r} has {len(inside)}")
            else:
                e, d = compare(inside[0], c, text, lookup)
                errors += [f"{cid}: {x}" for x in e]
                doubts += [f"{cid}: {x}" for x in d]
            continue
        quote = c.get("quote") or ""
        if not str(c.get("url") or "").startswith("https://") or not c.get("source_name") or not c.get("published"):
            errors.append(f"{cid}: news needs an https url, source_name and published date")
        if not 4 <= len(quote.split()) <= 25:
            errors.append(f"{cid}: the quote must be 4 to 25 words copied from the page")
        if kind == "news" and inside:
            errors.append(f"{cid}: this span holds a number, use kind 'news_figure'")
        known = {(abs(q.value), q.unit) for q in figures(quote)}
        errors += [f"{cid}: {f.text!r} is not in the quote" for f in inside if (abs(f.value), f.unit) not in known]
    for where, text in texts.items():
        taken = sorted(spans[where], key=lambda s: s[:2])
        errors += [f"{b[2].get('id')}: overlaps {a[2].get('id')}" for a, b in zip(taken, taken[1:]) if b[0] < a[1]]
        figs = figures(text)
        errors += [f"{where}: {f.text!r} has no source" for f in figs if not any(a <= f.start and f.end <= b for a, b, _ in taken)]
        if where.startswith("p"):
            if len(figs) > MAX_PER_PARAGRAPH:
                errors.append(f"{where}: {len(figs)} figures, at most {MAX_PER_PARAGRAPH}; move the rest to a table or diagram")
            for s in re.finditer(r"[^.!?]+(?:[.!?](?!\s)[^.!?]*)*[.!?]?", text):
                n = sum(s.start() <= f.start < s.end() for f in figs)
                if n > MAX_PER_SENTENCE:
                    errors.append(f"{where}: {n} figures in one sentence, at most {MAX_PER_SENTENCE}: {s[0].strip()[:60]!r}")
    return errors, doubts


# ---------------- what readers see ----------------
def annotate(text: str, where: str, desk_id: str, claims: list[dict], clean: Callable[[str], str] = str) -> str:
    """Safe HTML. Every piece of text is escaped; only the tags written here are markup. Wrap the result in Markup()."""
    marks = []
    for c in claims:
        if c.get("where") == where and c.get("kind") in ("figure", "news", "news_figure") and (at := locate(text, c)):
            marks.append((*at, c))
    from urllib.parse import urlsplit
    out, pos, pops, used_pids = [], 0, [], set()
    for a, b, c in sorted(marks, key=lambda m: m[:2]):
        if a < pos:
            continue
        out.append(escape(clean(text[pos:a])))
        label = escape(clean(text[a:b]))
        if c["kind"] == "figure":
            base_pid = re.sub(r"[^a-z0-9-]", "-", f"ev-{desk_id}-{c.get('id')}".lower())
            pid, n = base_pid, 2
            while pid in used_pids:
                pid = f"{base_pid}-{n}"
                n += 1
            used_pids.add(pid)
            out.append(f'<button type="button" class="ev" popovertarget="{pid}">{label}</button>')
            note_txt = escape(str(c.get("note") or "From this week's data."))
            pops.append(f'<span popover id="{pid}" class="ev-pop">{note_txt}</span>')
        elif (u := str(c.get("url") or "")) and u.startswith("https://") and not any(ord(ch) < 33 or ord(ch) == 127 for ch in u):
            try:
                host = urlsplit(u).hostname
            except ValueError:
                host = None
            if host:
                tip = escape(f"{c.get('source_name')}, {c.get('published')}", quote=True)
                out.append(f'<a class="ev-link" href="{escape(u, quote=True)}" title="{tip}" rel="noopener noreferrer">{label}</a>')
            else:
                out.append(label)
        else:
            out.append(label)
        pos = b
    return "".join(out) + escape(clean(text[pos:])) + "".join(pops)
