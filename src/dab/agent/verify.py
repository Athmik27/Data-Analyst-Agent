"""Programmatic answer verification: every number in the report must be traceable.

This is a cheap, deterministic hallucination check. A number is "grounded" if it matches
(allowing rounding, thousands separators, %, k/M/B abbreviations and sign) a value that
appeared in a tool output, in the user's question, or is a small integer / calendar year.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

_NUM = re.compile(
    r"(?<![\w.])[-\u2212+]?\$?\d[\d,]*(?:\.\d+)?\s?(?:%|(?:million|billion|thousand)s?(?![A-Za-z])|[kKmMbB](?![A-Za-z]))?",
    re.IGNORECASE,
)
_SCALE = {"k": 1e3, "m": 1e6, "b": 1e9}
_WORDS = (("million", "m"), ("billion", "b"), ("thousand", "k"))


@dataclass
class VerificationResult:
    ok: bool
    ungrounded: list[str]
    checked: int


def _parse(token: str) -> tuple[float, int, str, bool] | None:
    t = token.strip().lower().replace("\u2212", "-").replace("$", "").replace(",", "")
    unit = ""
    for word, u in _WORDS:
        if t.endswith(word) or t.endswith(word + "s"):
            unit, t = u, t[: t.rfind(word)].strip()
            break
    else:
        if t and t[-1] in "%kmb":
            unit, t = t[-1], t[:-1].strip()
    try:
        value = float(t)
    except ValueError:
        return None
    decimals = len(t.split(".")[1]) if "." in t else 0
    return value, decimals, unit, "." not in t


def numbers_in(text: str) -> list[float]:
    out = []
    for m in _NUM.finditer(text or ""):
        parsed = _parse(m.group(0))
        if parsed:
            out.append(parsed[0])
    return out


def _matches(candidate: float, decimals: int, scale: float, source: float) -> bool:
    """True if `source` could have been rounded/abbreviated to `candidate`."""
    c, s = abs(candidate), abs(source)
    if abs(s - c) <= 0.5 * 10 ** (-decimals) * scale + 1e-9:
        return True
    return scale == 1 and c >= 1000 and s != 0 and abs(s - c) / s <= 0.005


def verify_report(report: str, source_numbers: list[float], allowed_text: str = "") -> VerificationResult:
    allowed = set(numbers_in(allowed_text))
    ungrounded: list[str] = []
    checked = 0
    for m in _NUM.finditer(report):
        token = m.group(0).strip()
        parsed = _parse(token)
        if not parsed:
            continue
        value, decimals, unit, is_int = parsed
        if is_int and not unit and (abs(value) <= 12 or 1900 <= abs(value) <= 2100):
            continue  # ordinals, months, calendar years
        if abs(value) in {abs(a) for a in allowed}:
            continue
        checked += 1
        if unit in _SCALE:
            candidates = [(value * _SCALE[unit], decimals, _SCALE[unit])]
        elif unit == "%":
            candidates = [(value, decimals, 1.0), (value / 100.0, decimals + 2, 1.0)]
        else:
            candidates = [(value, decimals, 1.0)]
        ok = any(_matches(c, d, sc, src) for c, d, sc in candidates for src in source_numbers)
        if not ok:
            ungrounded.append(token)
    return VerificationResult(ok=not ungrounded, ungrounded=ungrounded, checked=checked)
