"""Deterministic value normalisation shared by the rules engine and master data.

Pure functions only — no I/O, no AI.
"""
from __future__ import annotations

import math
import re
import unicodedata
from datetime import date, datetime
from typing import Any

from dateutil import parser as date_parser

_SPACE_CHARS = "     '’`"
_NUMBER_CHARS_RE = re.compile(r"[^0-9,.\-+()−]")


def strip_accents(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


def normalize_key(value: Any) -> str:
    """Lowercase, trim, strip accents and keep only [a-z0-9].

    `"  000 216-012 345/678 "` -> `"000216012345678"`, `"Sarl El-Baraka "` -> `"sarlelbaraka"`.
    """
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    text = strip_accents(str(value)).lower().strip()
    return re.sub(r"[^a-z0-9]", "", text)


def clean_whitespace(value: str) -> str:
    text = value.replace(" ", " ").replace(" ", " ")
    return re.sub(r"\s+", " ", text).strip()


def detect_decimal_separator(samples: list[str]) -> str | None:
    """Infer a column's decimal separator from its values ('.' or ',')."""
    comma = dot = 0
    for raw in samples:
        s = str(raw).strip()
        if re.search(r",\d{1,2}$", s) or re.search(r"\.\d{3},\d+$", s):
            comma += 1
        elif re.search(r"\.\d{1,2}$", s) or re.search(r",\d{3}\.\d+$", s):
            dot += 1
    if comma == dot == 0:
        return None
    return "," if comma > dot else "."


def parse_number(raw: Any, decimal: str | None = None) -> float | None:
    """Parse human/European formatted numbers.

    `12 500,50` -> 12500.5, `1.250.000,00 DA` -> 1250000.0, `12,500.50` -> 12500.5,
    `(1 200,00)` -> -1200.0.  Returns None when no number can be read.
    """
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        f = float(raw)
        return f if math.isfinite(f) else None
    s = str(raw).strip()
    if not s:
        return None
    if re.search(r"\d\s*[-/]\s*\d", s.strip("-\u2212 ")):
        return None  # dates (2026-10-05, 05/10/2026) and codes (16/00-0123456) are not numbers
    negative = (s.startswith("(") and s.endswith(")")) or s.startswith("-") or s.startswith("−") or s.endswith("-")
    for ch in _SPACE_CHARS:
        s = s.replace(ch, "")
    s = _NUMBER_CHARS_RE.sub("", s).replace("(", "").replace(")", "")
    s = s.replace("−", "").replace("-", "").replace("+", "")
    if not any(c.isdigit() for c in s):
        return None

    has_comma, has_dot = "," in s, "." in s
    if has_comma and has_dot:
        # Both present: the right-most one is the decimal separator (1.250,50 / 1,250.50).
        if s.rfind(",") > s.rfind("."):
            s = s.replace(".", "").replace(",", ".")
        else:
            s = s.replace(",", "")
    elif has_comma or has_dot:
        sep = "," if has_comma else "."
        parts = s.split(sep)
        if len(parts) > 2:
            s = s.replace(sep, "")  # repeated separator = thousands grouping: 1.250.000 / 1,250,000
        elif len(parts[1]) == 3 and parts[0] not in ("", "0"):
            # Genuinely ambiguous (1,500 / 12.500): use the column's convention when known,
            # otherwise comma = thousands (1,500) and dot = decimal (12.500 -> 12.5).
            is_decimal = (decimal == sep) if decimal in (",", ".") else (sep == ".")
            s = s.replace(sep, ".") if is_decimal else s.replace(sep, "")
        else:
            s = s.replace(sep, ".")  # 12500,50 / 12500.5
    s = s.strip(".")
    try:
        value = float(s)
    except ValueError:
        return None
    if not math.isfinite(value):
        return None
    return -value if negative else value


_FRENCH_MONTHS = {
    "janvier": "january", "fevrier": "february", "février": "february", "mars": "march",
    "avril": "april", "mai": "may", "juin": "june", "juillet": "july", "aout": "august",
    "août": "august", "septembre": "september", "octobre": "october", "novembre": "november",
    "decembre": "december", "décembre": "december", "janv": "jan", "fevr": "feb", "févr": "feb",
    "avr": "apr", "juil": "jul", "sept": "sep", "oct": "oct", "nov": "nov", "dec": "dec", "déc": "dec",
}
_ISO_DATE_RE = re.compile(r"^\s*(\d{4})-(\d{1,2})-(\d{1,2})")


def parse_date(raw: Any) -> date | None:
    """Parse ISO, day-first numeric (dd/mm/yyyy) and French/English month names."""
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, datetime):
        return raw.date()
    if isinstance(raw, date):
        return raw
    s = clean_whitespace(str(raw))
    if not s:
        return None
    m = _ISO_DATE_RE.match(s)
    if m:
        try:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            return None
    lowered = s.lower()
    for fr, en in sorted(_FRENCH_MONTHS.items(), key=lambda kv: -len(kv[0])):
        lowered = re.sub(rf"\b{re.escape(fr)}\.?\b", en, lowered)
    lowered = re.sub(r"\b(le|du|en date du|date)\b", " ", lowered)
    try:
        return date_parser.parse(lowered, dayfirst=True, fuzzy=True).date()
    except (ValueError, OverflowError, TypeError):
        return None


_TRUE_STRINGS = {"true", "yes", "oui", "1", "y", "vrai", "present", "présent", "x"}
_FALSE_STRINGS = {"false", "no", "non", "0", "n", "faux", "absent", ""}


def parse_bool(raw: Any) -> bool | None:
    if raw is None:
        return None
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, (int, float)):
        return bool(raw)
    s = str(raw).strip().lower()
    if s in _TRUE_STRINGS:
        return True
    if s in _FALSE_STRINGS:
        return False
    return None


def coerce_value(raw: Any, field_type: str) -> Any:
    """Coerce a raw (AI or human) value into the schema type; None stays None."""
    if raw is None:
        return None
    if field_type == "number":
        return parse_number(raw)
    if field_type == "boolean":
        return parse_bool(raw)
    text = clean_whitespace(str(raw)) if not isinstance(raw, str) else raw.strip()
    return text or None


def normalize_header(name: Any, index: int) -> str:
    """`"Montant TTC (DA)"` -> `"montant_ttc_da"`, `"N° Fournisseur"` -> `"n_fournisseur"`."""
    text = strip_accents(str(name or "")).lower().strip()
    text = re.sub(r"[^a-z0-9]+", "_", text).strip("_")
    if not text:
        text = f"column_{index + 1}"
    if text[0].isdigit():
        text = f"col_{text}"
    return text[:63]


def value_to_text(value: Any) -> str | None:
    """Stable text representation used for corrections/export CSV."""
    if value is None:
        return None
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        if value.is_integer():
            return str(int(value))
        return f"{value:.2f}" if round(value, 2) == value else repr(value)
    return str(value)
