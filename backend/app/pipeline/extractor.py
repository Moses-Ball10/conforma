"""Stage 3 — structured extraction with a local VLM + deterministic bbox grounding.

* `build_extraction_model` turns the queue's JSONB schema into a Pydantic
  model via `create_model`; every field is `{evidence_quote, value, page,
  confidence}` with nullable value/quote/page so the model can say "absent"
  instead of inventing data.
* `LocalOllamaExtractor` sends page images (+ the locally extracted text layer
  as a hint) to Ollama with `format=<model JSON schema>` and temperature 0.
* Coordinates never come from the VLM: `ground_field` locates the returned
  `evidence_quote` (falling back to the value) among the Stage-2 word boxes
  using rapidfuzz sliding windows and merges the matching words' boxes.
"""
from __future__ import annotations

import json
import re
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any, Optional

from pydantic import BaseModel, Field, create_model
from rapidfuzz import fuzz

from ..ollama_adapter import OllamaAdapter
from .normalize import coerce_value, parse_date, strip_accents, value_to_text

UNGROUNDED_CONFIDENCE_CAP = 0.5
MISMATCH_CONFIDENCE_CAP = 0.6
GROUNDING_MIN_SCORE = 80.0


# ---------------------------------------------------------------------------
# Dynamic schema
# ---------------------------------------------------------------------------
class _StringField(BaseModel):
    evidence_quote: Optional[str] = Field(max_length=120, description="exact text copied from the document, or null")
    value: Optional[str] = Field(max_length=160, description="normalized value, or null if absent")
    page: Optional[int] = Field(description="1-based page number where the value appears, or null")
    confidence: float = Field(ge=0, le=1, description="0..1 certainty that value is correct")


class _NumberField(BaseModel):
    evidence_quote: Optional[str] = Field(max_length=120, description="exact text copied from the document, or null")
    value: Optional[float] = Field(description="plain number with '.' decimal, or null if absent")
    page: Optional[int] = Field(description="1-based page number where the value appears, or null")
    confidence: float = Field(ge=0, le=1, description="0..1 certainty that value is correct")


class _BooleanField(BaseModel):
    evidence_quote: Optional[str] = Field(max_length=120, description="short description of the visual evidence, or null")
    value: Optional[bool] = Field(description="true/false, or null if it cannot be determined")
    page: Optional[int] = Field(description="1-based page number, or null")
    confidence: float = Field(ge=0, le=1, description="0..1 certainty that value is correct")


_TYPE_MODELS: dict[str, type[BaseModel]] = {
    "string": _StringField, "number": _NumberField, "boolean": _BooleanField,
}


def build_extraction_model(schema: list[dict[str, Any]], name: str = "DocumentExtraction") -> type[BaseModel]:
    """Create a Pydantic model from queue.schema_json (aliases keep any field name safe)."""
    definitions: dict[str, Any] = {}
    for i, f in enumerate(schema):
        model = _TYPE_MODELS.get(f.get("type", "string"), _StringField)
        definitions[f"f_{i}"] = (model, Field(alias=f["name"], description=f.get("description") or f.get("label")))
    return create_model(name, __config__=None, **definitions)  # type: ignore[call-overload]


def raw_fields(payload: dict[str, Any], schema: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Per-field dicts from the model's JSON; anything malformed becomes an empty (null) field."""
    return {f["name"]: (payload.get(f["name"]) if isinstance(payload.get(f["name"]), dict) else {}) for f in schema}


# ---------------------------------------------------------------------------
# Grounding
# ---------------------------------------------------------------------------
def _norm_token(text: str) -> str:
    t = strip_accents(text).lower()
    return re.sub(r"[^a-z0-9%.,/:\-]", "", t)


def _compact(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", strip_accents(text).lower())


def _digits(text: str) -> str:
    return re.sub(r"\D", "", text)


def _merge_boxes(words: list[dict[str, Any]]) -> list[float]:
    return [
        round(min(w["b"][0] for w in words), 5), round(min(w["b"][1] for w in words), 5),
        round(max(w["b"][2] for w in words), 5), round(max(w["b"][3] for w in words), 5),
    ]


@dataclass
class GroundingMatch:
    page: int
    bbox: list[float]
    score: float
    matched_text: str


def _best_window(words: list[dict[str, Any]], query: str, max_extra: int = 2) -> tuple[float, int, int]:
    """Return (score, start, end) of the best word window for `query`."""
    q_tokens = [t for t in (_norm_token(x) for x in query.split()) if t]
    if not q_tokens or not words:
        return 0.0, 0, 0
    q_joined, q_compact = " ".join(q_tokens), _compact(query)
    toks = [_norm_token(w["t"]) for w in words]
    comp = [_compact(w["t"]) for w in words]
    n = len(q_tokens)
    best = (0.0, 0, 0)
    for size in range(max(1, n - max_extra), n + max_extra + 1):
        for start in range(0, len(words) - size + 1):
            end = start + size
            window = " ".join(toks[start:end])
            score = fuzz.ratio(q_joined, window)
            if q_compact:
                score = max(score, fuzz.ratio(q_compact, "".join(comp[start:end])))
            # Prefer tighter windows on ties.
            if score > best[0] + 1e-9 or (abs(score - best[0]) < 1e-9 and size < best[2] - best[1]):
                best = (score, start, end)
    return best


def _numeric_candidates(value: float) -> set[str]:
    cands = {_digits(f"{value:.2f}"), _digits(f"{value:.3f}")}
    if float(value).is_integer():
        cands.add(_digits(f"{int(value)}"))
    return {c.lstrip("0") or "0" for c in cands if c}


def _find_number(words: list[dict[str, Any]], value: float) -> tuple[int, int] | None:
    targets = _numeric_candidates(abs(value))
    for size in range(1, 6):
        for start in range(0, len(words) - size + 1):
            chunk = words[start:start + size]
            if not all(any(c.isdigit() for c in w["t"]) or w["t"] in {",", "."} for w in chunk):
                continue
            digits = _digits("".join(w["t"] for w in chunk)).lstrip("0") or "0"
            if digits in targets:
                return start, start + size
    return None


def ground_field(
    *,
    quote: str | None,
    value: Any,
    field_type: str,
    pages: list[dict[str, Any]],
    preferred_page: int | None,
) -> GroundingMatch | None:
    """Locate a field on the page word boxes. `pages` = ocr_words_json."""
    if field_type == "boolean":
        return None
    ordered = sorted(pages, key=lambda p: (p["page"] != preferred_page, p["page"]))
    value_text = value_to_text(value) if value is not None else None
    best: GroundingMatch | None = None

    for page in ordered:
        words = page.get("words") or []
        if not words:
            continue
        bonus = 2.0 if page["page"] == preferred_page else 0.0
        # 1) evidence quote, then tighten to the value inside the window.
        if quote and quote.strip():
            score, s, e = _best_window(words, quote)
            if score >= GROUNDING_MIN_SCORE:
                window = words[s:e]
                span = (s, e)
                if value_text and len(window) > 1:
                    if field_type == "number" and isinstance(value, (int, float)):
                        sub = _find_number(window, float(value))
                        if sub:
                            span = (s + sub[0], s + sub[1])
                    else:
                        vs, v_s, v_e = _best_window(window, value_text, max_extra=1)
                        if vs >= 88:
                            span = (s + v_s, s + v_e)
                        elif (target := parse_date(value_text)) is not None:
                            # Normalised dates (2026-11-28) vs printed (28/11/2026): match by meaning.
                            for i, w in enumerate(window):
                                if any(c.isdigit() for c in w["t"]) and parse_date(w["t"]) == target:
                                    span = (s + i, s + i + 1)
                                    break
                chosen = words[span[0]:span[1]]
                cand = GroundingMatch(page["page"], _merge_boxes(chosen), float(score) + bonus,
                                      " ".join(w["t"] for w in chosen))
                if best is None or cand.score > best.score:
                    best = cand
        # 2) the value itself.
        if value_text:
            if field_type == "number" and isinstance(value, (int, float)):
                span = _find_number(words, float(value))
                if span:
                    chosen = words[span[0]:span[1]]
                    cand = GroundingMatch(page["page"], _merge_boxes(chosen), 95.0 + bonus,
                                          " ".join(w["t"] for w in chosen))
                    if best is None or cand.score > best.score:
                        best = cand
            elif len(_compact(value_text)) >= 3:
                score, s, e = _best_window(words, value_text)
                if score >= GROUNDING_MIN_SCORE:
                    chosen = words[s:e]
                    cand = GroundingMatch(page["page"], _merge_boxes(chosen), float(score) + bonus,
                                          " ".join(w["t"] for w in chosen))
                    if best is None or cand.score > best.score:
                        best = cand
        if best and best.score >= 99 + bonus:
            break
    if best:
        best.score = min(100.0, best.score)
    return best


def finalize_field(
    raw: dict[str, Any] | None,
    field_spec: dict[str, Any],
    pages_words: list[dict[str, Any]],
    page_count: int,
    source: str = "ai",
) -> dict[str, Any]:
    """Coerce, ground and score one field returned by the model."""
    raw = raw or {}
    ftype = field_spec.get("type", "string")
    value = coerce_value(raw.get("value"), ftype)
    quote = raw.get("evidence_quote")
    quote = quote.strip()[:300] if isinstance(quote, str) and quote.strip() else None
    page = raw.get("page") if isinstance(raw.get("page"), int) and 1 <= raw.get("page") <= max(page_count, 1) else None
    try:
        model_conf = float(raw.get("confidence", 0.0) or 0.0)
    except (TypeError, ValueError):
        model_conf = 0.0
    model_conf = max(0.0, min(1.0, model_conf))
    confidence = model_conf
    bbox, grounding_score, grounded_text = None, None, None
    has_text_layer = any(p.get("words") for p in pages_words)

    if value is not None and ftype != "boolean":
        match = ground_field(quote=quote, value=value, field_type=ftype, pages=pages_words, preferred_page=page)
        if match:
            bbox, grounding_score, grounded_text, page = match.bbox, round(match.score, 1), match.matched_text, match.page
        elif has_text_layer:
            confidence = min(confidence, UNGROUNDED_CONFIDENCE_CAP)
        if ftype == "number" and quote and isinstance(value, float) and any(c.isdigit() for c in quote):
            # The quote may carry labels with digits ("TVA 19 % : 190 000,00"): require the
            # value's digit string to occur inside the quote's digits rather than parsing it whole.
            quote_digits = _digits(quote)
            if not any(c in quote_digits for c in _numeric_candidates(abs(value))):
                confidence = min(confidence, MISMATCH_CONFIDENCE_CAP)

    return {
        "value": value,
        "confidence": round(confidence, 3),
        "model_confidence": round(model_conf, 3),
        "evidence_quote": quote,
        "page": page,
        "bbox": bbox,
        "grounding_score": grounding_score,
        "grounded_text": grounded_text,
        "source": source,
        "original_value": value,
    }


# ---------------------------------------------------------------------------
# Prompting helpers
# ---------------------------------------------------------------------------
def page_text_hint(page: dict[str, Any], max_chars: int = 3500) -> str:
    """Rebuild reading-order lines from word boxes (y-proximity grouping)."""
    words = page.get("words") or []
    if not words:
        return ""
    lines: list[list[dict[str, Any]]] = []
    for w in sorted(words, key=lambda w: ((w["b"][1] + w["b"][3]) / 2, w["b"][0])):
        cy, h = (w["b"][1] + w["b"][3]) / 2, max(w["b"][3] - w["b"][1], 1e-4)
        if lines:
            last = lines[-1]
            ly = sum((x["b"][1] + x["b"][3]) / 2 for x in last) / len(last)
            if abs(cy - ly) <= h * 0.6:
                last.append(w)
                continue
        lines.append([w])
    text = "\n".join(" ".join(x["t"] for x in sorted(line, key=lambda x: x["b"][0])) for line in lines)
    return text[:max_chars]


EXTRACTION_SYSTEM = (
    "You are a meticulous document data-extraction engine for accounts-payable documents "
    "(French/English/Arabic). Extract ONLY what is visibly printed on the document images.\n"
    "Rules:\n"
    "1. Never guess or infer missing data. If a field is not printed or is illegible, return value=null, "
    "evidence_quote=null, page=null and confidence<=0.3.\n"
    "2. evidence_quote must be copied character-for-character from the document: the shortest span that "
    "contains the value (max ~60 characters).\n"
    "3. value is normalized: numbers as plain numbers with '.' as decimal separator and no thousands "
    "separators or currency; dates as YYYY-MM-DD; booleans true/false from visual inspection.\n"
    "4. page is the 1-based index of the image where the value appears.\n"
    "5. confidence is your honest probability (0..1) that value is exactly right.\n"
    "6. Distinguish the supplier/seller (issuer, usually in the header) from the buyer/client."
)


def field_catalog(schema: list[dict[str, Any]]) -> str:
    return "\n".join(
        f"- {f['name']} ({f.get('type', 'string')}): {f.get('label', '')}. {f.get('description', '')}".strip()
        for f in schema
    )


# ---------------------------------------------------------------------------
# Extractors
# ---------------------------------------------------------------------------
class BaseExtractor(ABC):
    @abstractmethod
    def extract(self, schema: list[dict[str, Any]], page_images: list[bytes],
                pages_words: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
        """Return raw per-field dicts {evidence_quote, value, page, confidence}."""

    @abstractmethod
    def repair(self, schema: list[dict[str, Any]], page_images: list[bytes], pages_words: list[dict[str, Any]],
               failures: list[dict[str, Any]], current: dict[str, Any]) -> dict[str, dict[str, Any]]:
        """Re-check specific fields given validation errors (one call)."""


class LocalOllamaExtractor(BaseExtractor):
    def __init__(self, adapter: OllamaAdapter, text_hint: bool = True, max_pages: int = 4) -> None:
        self.adapter = adapter
        self.text_hint = text_hint
        self.max_pages = max_pages

    def _hint_block(self, pages_words: list[dict[str, Any]], n_pages: int) -> str:
        if not self.text_hint:
            return ""
        blocks = []
        for p in pages_words[:n_pages]:
            hint = page_text_hint(p)
            if hint:
                blocks.append(f"--- page {p['page']} text layer ({p.get('source', 'ocr')}) ---\n{hint}")
        if not blocks:
            return ""
        return ("\n\nMachine-read text of the pages (may contain OCR noise; the image is authoritative, "
                "use this to copy exact characters):\n" + "\n".join(blocks))

    def extract(self, schema, page_images, pages_words):
        images = page_images[: self.max_pages]
        model = build_extraction_model(schema)
        user = (
            f"The document has {len(page_images)} page(s); {len(images)} image(s) attached in page order.\n"
            f"Extract these fields:\n{field_catalog(schema)}"
            f"{self._hint_block(pages_words, len(images))}\n\nReturn JSON with every field key present."
        )
        payload = self.adapter.chat_structured(system=EXTRACTION_SYSTEM, user=user, schema=model,
                                               images=images, purpose="extract", validate=False)
        return raw_fields(payload, schema)

    def repair(self, schema, page_images, pages_words, failures, current):
        target_names = []
        for failure in failures:
            for name in failure.get("fields") or [failure.get("field")]:
                if name and name not in target_names:
                    target_names.append(name)
        sub_schema = [f for f in schema if f["name"] in target_names and f.get("type") != "boolean"]
        if not sub_schema:
            return {}
        model = build_extraction_model(sub_schema, name="RepairExtraction")
        problems = "\n".join(f"- {f.get('message')} (fields: {', '.join(f.get('fields') or [f.get('field')])})"
                             for f in failures)
        current_lines = "\n".join(f"- {f['name']}: {value_to_text(current.get(f['name']))}" for f in sub_schema)
        user = (
            "A deterministic validation check failed on your previous extraction:\n"
            f"{problems}\n\nPreviously extracted values:\n{current_lines}\n\n"
            "Re-read ONLY these fields very carefully on the image, digit by digit. Report exactly what is "
            "printed. If the document itself is inconsistent, return the printed values unchanged — "
            "never alter a value just to make the check pass.\n"
            f"Fields:\n{field_catalog(sub_schema)}"
            f"{self._hint_block(pages_words, min(len(page_images), self.max_pages))}\n\nReturn JSON."
        )
        payload = self.adapter.chat_structured(system=EXTRACTION_SYSTEM, user=user, schema=model,
                                               images=page_images[: self.max_pages], purpose="repair",
                                               num_predict=1024, validate=False)
        return raw_fields(payload, sub_schema)
