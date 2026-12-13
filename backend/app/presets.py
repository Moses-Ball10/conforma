"""Built-in country/document rule packs.

Packs are *data*: importing one copies its field schema and declarative rules
into a queue's JSONB config, where the admin can edit everything.  Nothing here
is referenced by the pipeline at runtime.
"""
from __future__ import annotations

import copy
from typing import Any

BASIC = "Basic Information"
AMOUNTS = "Amounts & Tax"
VENDOR = "Vendor & Compliance"
LOGISTICS = "Logistics"

ALGERIAN_INVOICE: dict[str, Any] = {
    "key": "algerian_invoice",
    "name": "Algerian Commercial Invoice Pack",
    "description": (
        "Facture commerciale (Algérie): NIF/NIS/RC identifiers, HT/TVA/TTC arithmetic, "
        "19%/9% TVA rates, stamp (cachet) presence, vendor & PO master-data lookups."
    ),
    "schema": [
        {"name": "supplier_name", "label": "Supplier", "section": VENDOR, "type": "string",
         "description": "Legal name of the supplier/seller (raison sociale du fournisseur) printed in the header, not the buyer."},
        {"name": "supplier_nif", "label": "Supplier NIF", "section": VENDOR, "type": "string",
         "description": "Supplier tax identification number (NIF, Numéro d'Identification Fiscale). Digits only, remove spaces."},
        {"name": "invoice_number", "label": "Invoice #", "section": BASIC, "type": "string",
         "description": "Invoice number (N° Facture / Invoice No.)."},
        {"name": "amount_ttc", "label": "Total TTC", "section": AMOUNTS, "type": "number",
         "description": "Total amount including all taxes (Total TTC / Net à payer). Plain number, '.' decimal, no currency, no thousands separators."},
        {"name": "invoice_date", "label": "Invoice date", "section": BASIC, "type": "string",
         "description": "Invoice issue date (Date de facture). Normalize to YYYY-MM-DD."},
        {"name": "po_number", "label": "PO number", "section": BASIC, "type": "string",
         "description": "Purchase order reference (Bon de commande, BC, PO) if printed, exactly as written."},
        {"name": "supplier_nis", "label": "Supplier NIS", "section": VENDOR, "type": "string",
         "description": "Supplier statistical identification number (NIS, Numéro d'Identification Statistique). Digits only."},
        {"name": "supplier_rc", "label": "Supplier RC", "section": VENDOR, "type": "string",
         "description": "Supplier trade register number (RC, Registre de Commerce) exactly as printed."},
        {"name": "amount_ht", "label": "Total HT", "section": AMOUNTS, "type": "number",
         "description": "Total amount excluding taxes (Total HT / Montant HT). Plain number, '.' decimal."},
        {"name": "amount_tva", "label": "TVA", "section": AMOUNTS, "type": "number",
         "description": "Total VAT amount (TVA). Plain number, '.' decimal."},
        {"name": "has_stamp", "label": "Company stamp", "section": VENDOR, "type": "boolean",
         "description": "true if a company stamp/seal (cachet) is visibly applied on the document, false otherwise."},
    ],
    "rules": [
        {"id": "supplier_required", "type": "required", "field": "supplier_name", "severity": "error",
         "automation_blocker": True, "description": "Supplier name must be present", "message": "Supplier name is missing"},
        {"id": "nif_required", "type": "required", "field": "supplier_nif", "severity": "error",
         "automation_blocker": True, "description": "NIF must be present", "message": "Supplier NIF is missing"},
        {"id": "nif_format", "type": "regex", "field": "supplier_nif", "severity": "error",
         "automation_blocker": True, "description": "NIF must have exactly 15 digits",
         "message": "Supplier NIF must be exactly 15 digits",
         "params": {"pattern": r"^\d{15}$", "ignore_whitespace": True}},
        {"id": "nis_format", "type": "regex", "field": "supplier_nis", "severity": "warning",
         "automation_blocker": False, "description": "NIS should have 15 digits",
         "message": "Supplier NIS should be 15 digits",
         "params": {"pattern": r"^\d{15}$", "ignore_whitespace": True}},
        {"id": "rc_required", "type": "required", "field": "supplier_rc", "severity": "warning",
         "automation_blocker": False, "description": "RC number should be printed", "message": "Supplier RC number is missing"},
        {"id": "invoice_number_required", "type": "required", "field": "invoice_number", "severity": "error",
         "automation_blocker": True, "description": "Invoice number must be present", "message": "Invoice number is missing"},
        {"id": "invoice_date_not_future", "type": "date_window", "field": "invoice_date", "severity": "error",
         "automation_blocker": True, "description": "Invoice date cannot be in the future",
         "message": "Invoice date is missing, unreadable or in the future",
         "params": {"not_future": True}},
        {"id": "invoice_date_recent", "type": "date_window", "field": "invoice_date", "severity": "warning",
         "automation_blocker": False, "description": "Invoice should be less than a year old",
         "message": "Invoice is older than 365 days",
         "params": {"not_future": False, "max_age_days": 365}},
        {"id": "ttc_required", "type": "required", "field": "amount_ttc", "severity": "error",
         "automation_blocker": True, "description": "Total TTC must be present", "message": "Total TTC is missing"},
        {"id": "ht_plus_tva_equals_ttc", "type": "formula", "field": "amount_ttc", "severity": "error",
         "automation_blocker": True, "description": "HT + TVA must equal TTC (±1.00)",
         "message": "HT + TVA does not equal TTC (tolerance 1.00)",
         "params": {"expression": "abs(amount_ht + amount_tva - amount_ttc) <= 1.0",
                    "fields": ["amount_ht", "amount_tva", "amount_ttc"]}},
        {"id": "tva_rate_valid", "type": "formula", "field": "amount_tva", "severity": "warning",
         "automation_blocker": False, "description": "TVA should be 19% (standard) or 9% (reduced) of HT",
         "message": "TVA is neither 19% nor 9% of HT",
         "params": {"expression": "abs(amount_tva - amount_ht * 0.19) <= 1.0 or abs(amount_tva - amount_ht * 0.09) <= 1.0",
                    "fields": ["amount_tva", "amount_ht"]}},
        {"id": "stamp_present", "type": "equals", "field": "has_stamp", "severity": "warning",
         "automation_blocker": False, "description": "A company stamp (cachet) should be present",
         "message": "No company stamp (cachet) detected on the invoice",
         "params": {"value": True}},
        {"id": "po_required", "type": "required", "field": "po_number", "severity": "warning",
         "automation_blocker": True, "description": "A PO reference is expected", "message": "PO number is missing"},
        {"id": "vendor_active", "type": "csv_lookup", "field": "supplier_nif", "severity": "warning",
         "automation_blocker": True, "description": "Supplier NIF must exist in the active vendors list",
         "message": "Supplier NIF not found in active vendors",
         "params": {"dataset_name": "active_vendors", "lookup_column": "nif", "fuzzy_threshold": 85}},
        {"id": "po_open_and_within_budget", "type": "csv_lookup", "field": "po_number", "severity": "error",
         "automation_blocker": True, "description": "PO must be open and TTC within the approved total",
         "message": "PO not found in open POs, or TTC exceeds the PO approved total",
         "params": {"dataset_name": "open_pos", "lookup_column": "po_number", "fuzzy_threshold": 90,
                    "compare": {"field": "amount_ttc", "operator": "<=", "column": "approved_total", "tolerance": 1.0}}},
    ],
}

DELIVERY_NOTE: dict[str, Any] = {
    "key": "delivery_note",
    "name": "Generic Delivery Note Pack",
    "description": "Bon de livraison / delivery note: references, dates, quantities, receiver signature and PO match.",
    "schema": [
        {"name": "delivery_note_number", "label": "Delivery note #", "section": BASIC, "type": "string",
         "description": "Delivery note number (N° Bon de livraison / BL)."},
        {"name": "supplier_name", "label": "Supplier", "section": VENDOR, "type": "string",
         "description": "Name of the shipping supplier/company."},
        {"name": "delivery_date", "label": "Delivery date", "section": BASIC, "type": "string",
         "description": "Delivery date. Normalize to YYYY-MM-DD."},
        {"name": "po_number", "label": "PO number", "section": BASIC, "type": "string",
         "description": "Purchase order reference, exactly as written."},
        {"name": "customer_name", "label": "Customer", "section": BASIC, "type": "string",
         "description": "Name of the receiving customer."},
        {"name": "total_quantity", "label": "Total quantity", "section": LOGISTICS, "type": "number",
         "description": "Total quantity of goods delivered (sum of line quantities)."},
        {"name": "total_packages", "label": "Packages", "section": LOGISTICS, "type": "number",
         "description": "Number of packages/colis, if printed."},
        {"name": "carrier_name", "label": "Carrier", "section": LOGISTICS, "type": "string",
         "description": "Carrier / transporter name, if printed."},
        {"name": "has_signature", "label": "Receiver signature", "section": VENDOR, "type": "boolean",
         "description": "true if a handwritten receiver signature is visible."},
        {"name": "has_stamp", "label": "Stamp", "section": VENDOR, "type": "boolean",
         "description": "true if a company stamp/seal is visible."},
    ],
    "rules": [
        {"id": "dn_number_required", "type": "required", "field": "delivery_note_number", "severity": "error",
         "automation_blocker": True, "message": "Delivery note number is missing"},
        {"id": "dn_supplier_required", "type": "required", "field": "supplier_name", "severity": "error",
         "automation_blocker": True, "message": "Supplier is missing"},
        {"id": "dn_date_not_future", "type": "date_window", "field": "delivery_date", "severity": "error",
         "automation_blocker": True, "message": "Delivery date is missing or in the future",
         "params": {"not_future": True}},
        {"id": "dn_quantity_positive", "type": "formula", "field": "total_quantity", "severity": "error",
         "automation_blocker": True, "message": "Total quantity must be greater than zero",
         "params": {"expression": "total_quantity > 0", "fields": ["total_quantity"]}},
        {"id": "dn_po_required", "type": "required", "field": "po_number", "severity": "warning",
         "automation_blocker": True, "message": "PO number is missing"},
        {"id": "dn_po_known", "type": "csv_lookup", "field": "po_number", "severity": "warning",
         "automation_blocker": True, "message": "PO not found in open POs",
         "params": {"dataset_name": "open_pos", "lookup_column": "po_number", "fuzzy_threshold": 90}},
        {"id": "dn_signed", "type": "equals", "field": "has_signature", "severity": "warning",
         "automation_blocker": True, "message": "Receiver signature not detected",
         "params": {"value": True}},
    ],
}

PRESETS: dict[str, dict[str, Any]] = {p["key"]: p for p in (ALGERIAN_INVOICE, DELIVERY_NOTE)}


def list_presets() -> list[dict[str, Any]]:
    return [
        {"key": p["key"], "name": p["name"], "description": p["description"],
         "field_count": len(p["schema"]), "rule_count": len(p["rules"])}
        for p in PRESETS.values()
    ]


def get_preset(key: str) -> dict[str, Any]:
    if key not in PRESETS:
        raise KeyError(key)
    preset = copy.deepcopy(PRESETS[key])
    for rule in preset["rules"]:
        rule.setdefault("enabled", True)
        rule.setdefault("params", {})
        rule.setdefault("description", rule.get("message", ""))
    return preset


def merge_preset(schema: list[dict], rules: list[dict], preset: dict) -> tuple[list[dict], list[dict]]:
    """Append preset fields/rules that the queue does not already define."""
    names = {f["name"] for f in schema}
    rule_ids = {r["id"] for r in rules}
    merged_schema = list(schema) + [f for f in preset["schema"] if f["name"] not in names]
    merged_rules = list(rules) + [r for r in preset["rules"] if r["id"] not in rule_ids]
    return merged_schema, merged_rules
