"""Bounding-box grounding of VLM answers against local word boxes."""
from __future__ import annotations

from app.pipeline.extractor import build_extraction_model, finalize_field, ground_field, page_text_hint


def _line(words, y, x0=0.05, step=0.08):
    out, x = [], x0
    for w in words:
        width = 0.01 * len(w)
        out.append({"t": w, "b": [round(x, 4), y, round(x + width, 4), y + 0.015]})
        x += width + 0.01
    return out


PAGE = {
    "page": 1,
    "source": "native",
    "words": (
        _line(["SARL", "El", "Baraka", "Equipements"], 0.05)
        + _line(["NIF", ":", "000216012345678"], 0.08)
        + _line(["Facture", "N°", "FAC-2026-0042"], 0.15)
        + _line(["Total", "HT", ":", "1", "000", "000,00", "DA"], 0.70)
        + _line(["Total", "TTC", ":", "1", "190", "000,00", "DA"], 0.74)
    ),
}


def _box_of(words):
    return [min(w["b"][0] for w in words), min(w["b"][1] for w in words),
            max(w["b"][2] for w in words), max(w["b"][3] for w in words)]


def test_quote_grounding_tightens_to_value():
    m = ground_field(quote="NIF : 000216012345678", value="000216012345678", field_type="string",
                     pages=[PAGE], preferred_page=1)
    assert m is not None and m.page == 1 and m.score >= 95
    nif_word = next(w for w in PAGE["words"] if w["t"] == "000216012345678")
    assert m.bbox == _box_of([nif_word])


def test_number_grounding_merges_thousand_groups():
    m = ground_field(quote="Total TTC : 1 190 000,00 DA", value=1190000.0, field_type="number",
                     pages=[PAGE], preferred_page=1)
    assert m is not None
    expected = [w for w in PAGE["words"] if w["b"][1] == 0.74 and w["t"] in ("1", "190", "000,00")]
    assert m.bbox == _box_of(expected)


def test_value_only_fallback_when_quote_is_wrong():
    m = ground_field(quote="completely unrelated text", value=1000000.0, field_type="number",
                     pages=[PAGE], preferred_page=None)
    assert m is not None and m.bbox[1] == 0.70


def test_fuzzy_quote_with_ocr_noise():
    m = ground_field(quote="Facture N° FAC-2026-0O42", value="FAC-2026-0042", field_type="string",
                     pages=[PAGE], preferred_page=1)
    assert m is not None and m.matched_text == "FAC-2026-0042"


def test_ungrounded_value_lowers_confidence():
    f = finalize_field({"value": "Imaginary Vendor SPA", "evidence_quote": "Imaginary Vendor SPA",
                        "page": 1, "confidence": 0.97},
                       {"name": "supplier_name", "type": "string"}, [PAGE], 1)
    assert f["bbox"] is None and f["confidence"] <= 0.5 and f["model_confidence"] == 0.97


def test_finalize_number_field_grounded_and_coerced():
    f = finalize_field({"value": "1 190 000,00", "evidence_quote": "1 190 000,00", "page": 1, "confidence": 0.9},
                       {"name": "amount_ttc", "type": "number"}, [PAGE], 1)
    assert f["value"] == 1190000.0 and f["bbox"] is not None and f["confidence"] == 0.9
    assert f["original_value"] == 1190000.0


def test_null_value_has_no_box():
    f = finalize_field({"value": None, "evidence_quote": None, "page": None, "confidence": 0.1},
                       {"name": "po_number", "type": "string"}, [PAGE], 1)
    assert f["value"] is None and f["bbox"] is None


def test_dynamic_model_schema_allows_null_values():
    schema = [{"name": "supplier_nif", "type": "string", "description": "NIF"},
              {"name": "amount_ttc", "type": "number"}, {"name": "has_stamp", "type": "boolean"}]
    model = build_extraction_model(schema)
    js = model.model_json_schema()
    assert set(js["properties"]) == {"supplier_nif", "amount_ttc", "has_stamp"}
    assert set(js["required"]) == {"supplier_nif", "amount_ttc", "has_stamp"}
    parsed = model.model_validate({
        "supplier_nif": {"evidence_quote": None, "value": None, "page": None, "confidence": 0.1},
        "amount_ttc": {"evidence_quote": "1 190,00", "value": 1190.0, "page": 1, "confidence": 0.9},
        "has_stamp": {"evidence_quote": "blue round stamp", "value": True, "page": 1, "confidence": 0.8},
    })
    dumped = parsed.model_dump(by_alias=True)
    assert dumped["supplier_nif"]["value"] is None and dumped["amount_ttc"]["value"] == 1190.0


def test_page_text_hint_rebuilds_lines():
    hint = page_text_hint(PAGE)
    lines = hint.splitlines()
    assert lines[0] == "SARL El Baraka Equipements"
    assert "Total TTC : 1 190 000,00 DA" in lines


def test_quote_with_label_digits_is_not_a_mismatch():
    f = finalize_field({"value": 190000.0, "evidence_quote": "TVA 19 % : 190 000,00 DA", "page": 1, "confidence": 0.9},
                       {"name": "amount_tva", "type": "number"}, [PAGE], 1)
    assert f["confidence"] == 0.9
    g = finalize_field({"value": 150000.0, "evidence_quote": "TVA 19 % : 190 000,00 DA", "page": 1, "confidence": 0.9},
                       {"name": "amount_tva", "type": "number"}, [PAGE], 1)
    assert g["confidence"] <= 0.6


def test_iso_date_value_tightens_to_printed_date():
    page = {"page": 1, "source": "native", "words": _line(["Date", ":", "28/11/2026"], 0.2)}
    m = ground_field(quote="Date : 28/11/2026", value="2026-11-28", field_type="string", pages=[page], preferred_page=1)
    assert m is not None and m.matched_text == "28/11/2026"
