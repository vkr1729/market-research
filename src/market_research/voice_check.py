"""Did the voice say what the script says? Finds wrong numbers, cut-off lines and repeated words."""

from __future__ import annotations

import difflib
import re

ONES = {w: i for i, w in enumerate(("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen "
                                    "sixteen seventeen eighteen nineteen").split())}
TENS = {w: i * 10 for i, w in enumerate("twenty thirty forty fifty sixty seventy eighty ninety".split(), 2)}
ORDINALS = dict(zip("first second third fourth fifth sixth seventh eighth ninth tenth eleventh twelfth thirteenth fourteenth fifteenth "
                    "sixteenth seventeenth eighteenth nineteenth twentieth thirtieth".split(), [*range(1, 21), 30]))
BIG = {"thousand": 1e3, "million": 1e6, "billion": 1e9, "trillion": 1e12}
SUFFIX = {"k": "thousand", "m": "million", "b": "billion", "bn": "billion", "t": "trillion", "tn": "trillion", "%": "percent", "bp": "basis points",
          "bps": "basis points"}


def tokens(text: str) -> list[str]:
    """Lower-case words with every number, spoken or written, as '#value'."""
    text = text.lower().replace("’", "'").replace("−", "-")
    # Collapse Whisper's spaced punctuation inside numbers (e.g. "1 .8 %", "7 ,431", "18 .65").
    text = re.sub(r"(\d)\s+([.,])\s*(\d)", r"\1\2\3", text)
    text = re.sub(r"(?<=\d),(?=\d{3})", "", text)
    # Normalize curve-spread shorthand heard by Whisper (e.g. "2s10s" vs spoken "twos tens").
    text = re.sub(r"\b2s10s\b", "twos tens", text)
    text = re.sub(r"\b2s30s\b", "twos thirties", text)
    text = re.sub(r"\b5s30s\b", "fives thirties", text)
    # Preserve leading minus signs attached to numbers so sign flips are caught (not ranges like 10%-12%).
    text = re.sub(r"(?<![a-z0-9%)])-(?=\$?\d)", "minus ", text)
    text = re.sub(r"\$\s?(\d+(?:\.\d+)?)\s*(k|m|bn|b|tn|t|thousand|million|billion|trillion)?\b",
                  lambda m: f"{m[1]} {SUFFIX.get(m[2], m[2] or '')} dollars", text)
    text = re.sub(r"(\d)\s?(%|bps?\b|bn\b|tn\b|[kmbt]\b)", lambda m: f"{m[1]} {SUFFIX[m[2]]}", text)
    text = re.sub(r"\bbps?\b", "basis points", text)
    words = re.findall(r"\d+(?:\.\d+)?(?:st|nd|rd|th)?|[a-z]+(?:'[a-z]+)?", text.replace("-", " "))
    out: list[str] = []
    i = 0
    while i < len(words):
        got = _number(words, i)
        if got is None:
            out.append(words[i])
            i += 1
        else:
            value, i = got
            out.append(f"#{value:g}" if value < 1e6 else f"#{value:.6g}")
    return out


def _small(words: list[str], i: int) -> tuple[float, int] | None:
    """A number below 1000 without decimals: 'two hundred and four', '73rd', 'twenty first'."""
    w = words[i] if i < len(words) else ""
    if m := re.fullmatch(r"(\d+(?:\.\d+)?)(?:st|nd|rd|th)?", w):
        return float(m[1]), i + 1
    if w in ORDINALS:
        return ORDINALS[w], i + 1
    if w in TENS:
        value, i = TENS[w], i + 1
        nxt = words[i] if i < len(words) else ""
        unit = ONES.get(nxt, ORDINALS.get(nxt, 0))
        value, i = (value + unit, i + 1) if 0 < unit < 10 else (value, i)
    elif w in ONES:
        value, i = ONES[w], i + 1
    else:
        return None
    if value < 100 and words[i: i + 1] == ["hundred"]:
        value, i = value * 100, i + 1
        rest = _small(words, i + 1 if words[i: i + 1] == ["and"] else i)
        if rest and rest[0] < 100:
            value, i = value + rest[0], rest[1]
    return value, i


def _number(words: list[str], i: int) -> tuple[float, int] | None:
    first = _small(words, i)
    if first is None:
        return None
    if words[i] in ("second", "first") and i and words[i - 1] in ("the", "a"):
        return None  # "the first", "a second": ordinary words
    value, i = first
    if words[i: i + 1] == ["point"] and i + 1 < len(words) and (words[i + 1] in ONES or words[i + 1] in TENS):
        digits, i = "", i + 1
        while i < len(words) and (words[i] in ONES or words[i] in TENS):
            part = _small(words, i)
            digits, i = digits + f"{part[0]:g}", part[1]
        if value == int(value):
            value = value + float(f"0.{digits}")
    elif value in (19, 20) and (pair := _small(words, i)) and 10 <= pair[0] < 100:  # "twenty twenty six"
        return value * 100 + pair[0], pair[1]
    if i < len(words) and words[i] in BIG:
        mult = BIG[words[i]]
        value, i = value * mult, i + 1
        if words[i: i + 1] == ["point"] and i + 1 < len(words) and (words[i + 1] in ONES or words[i + 1] in TENS):
            digits, i = "", i + 1
            while i < len(words) and (words[i] in ONES or words[i] in TENS):
                part = _small(words, i)
                digits, i = digits + f"{part[0]:g}", part[1]
            if value == int(value):
                value = value + float(f"0.{digits}")
        else:
            rest = _small(words, i + 1 if words[i: i + 1] == ["and"] else i)
            if rest and rest[0] < 1000:
                if i < len(words) and rest[1] < len(words) and words[rest[1]] in BIG and BIG[words[rest[1]]] < mult:
                    sub, j = _number(words, i + 1 if words[i: i + 1] == ["and"] else i)  # type: ignore[misc]
                    if sub < mult:
                        value, i = value + sub, j
                elif mult == 1000:
                    value, i = value + rest[0], rest[1]
        if words[i: i + 1] == ["point"] and i + 1 < len(words) and (words[i + 1] in ONES or words[i + 1] in TENS):
            digits, i = "", i + 1
            while i < len(words) and (words[i] in ONES or words[i] in TENS):
                part = _small(words, i)
                digits, i = digits + f"{part[0]:g}", part[1]
            if value == int(value):
                value = value + float(f"0.{digits}")
    return value, i


def score(script: str, heard: str) -> dict:
    want, got = tokens(script), tokens(heard)
    same = sum(b.size for b in difflib.SequenceMatcher(a=want, b=got, autojunk=False).get_matching_blocks())
    missing = [t for t in want if t[0] == "#"]
    extra = [t for t in got if t[0] == "#"]
    for t in list(missing):
        if t in extra:
            missing.remove(t)
            extra.remove(t)
    match = same / max(len(want), len(got), 1)
    return {"match": round(match, 3), "numbers_missing": missing, "numbers_extra": extra}


def needs_retake(s: dict, min_match: float = 0.85) -> bool:
    return s["match"] < min_match or bool(s["numbers_missing"])
