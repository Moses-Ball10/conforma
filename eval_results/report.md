# Validation test: does Conforma need AI to read the documents?

10 synthetic, labelled documents. Same rule packs, master data and routing for every reader; only the reader changes.

## Results

| Measure | Rules only (no AI) | Conforma (Qwen3-VL 2B) |
|---|---|---|
| Field accuracy, all fields | **81.3%** (87/107) | **97.2%** (104/107) |
| Text and number fields | **84.0%** (79/94) | **98.9%** (93/94) |
| Fields on known layouts (A, B, C, T1, T2) | 61/64 (95.3%) | 63/64 (98.4%) |
| Fields on new layouts (D, M, T3) | 26/43 (60.5%) | 41/43 (95.3%) |
| Visual yes/no fields (stamp, signature) | **61.5%** (8/13) | **84.6%** (11/13) |
| Documents with every field right | 3/10 | 7/10 |
| Planted problems caught (recall) | 6/6 (100%) | 6/6 (100%) |
| Sent to a person when needed: precision | 71.4% | 62.5% |
| Sent to a person when needed: recall | 100.0% | 100.0% |
| Routing correct (approve / review / reject) | 8/10 | 7/10 |
| Blocking false alarms | 9 | 6 |
| **TVA at risk stopped before the G50** | **456 832 DA** of 456 832 DA (4/4 invoices) | **456 832 DA** of 456 832 DA (4/4 invoices) |
| Values located on the page (highlight) | n/a | 91/94 |
| Median seconds per document | 0.1 | 104.1 |

*Precision*: of the documents sent to a person, the share that really needed one. *Recall*: of the documents that needed a person, the share that was sent. *TVA at risk*: TVA on invoices whose supplier identifiers (NIF, NIS, RC, active vendor) or TVA arithmetic are wrong, which should not be deducted in the G50 return until fixed.

## Document by document

| Document | Layout | Planted problem | Should be | Rules only (no AI) | Conforma (Qwen3-VL 2B) |
|---|---|---|---|---|---|
| d01_clean | A | clean | approved | ✅ approved, 11/11 fields | ✅ approved, 11/11 fields |
| d02_math_error | B | HT + TVA != TTC | needs review | ✅ needs review, 11/11 fields | ✅ needs review, 11/11 fields |
| d03_nif_14_digits | D (new) | NIF with 14 digits, new layout | needs review | ✅ needs review, 8/11 fields | ✅ needs review, 11/11 fields |
| d04_unknown_vendor | M (new) | supplier not in vendor list, new layout, 2 pages | needs review | ✅ needs review, 9/11 fields | ✅ needs review, 11/11 fields |
| s01_clean_scan | C | clean, scan | approved | ✅ approved, 10/11 fields | ✅ approved, 11/11 fields |
| s02_math_error_photocopy | D (new) | HT + TVA != TTC, new layout, photocopy | needs review | ✅ needs review, 5/11 fields | ✅ needs review, 10/11 fields |
| s03_no_stamp_photocopy | A | no stamp, photocopy | approved | ✅ approved, 11/11 fields | ❌ needs review, 11/11 fields |
| n01_clean | T1 | clean | approved | ❌ needs review, 9/10 fields | ❌ needs review, 9/10 fields |
| n02_no_signature | T2 | no signature | needs review | ✅ needs review, 9/10 fields | ✅ needs review, 10/10 fields |
| n03_clean_new_layout | T3 (new) | clean, new layout | approved | ❌ needs review, 4/10 fields | ❌ needs review, 9/10 fields |

## Accuracy by queue

| Queue | Rules only (no AI) | Conforma (Qwen3-VL 2B) |
|---|---|---|
| invoices_digital | 39/44 (88.6%), 0 s/doc | 44/44 (100.0%), 115 s/doc |
| invoices_scanned | 26/33 (78.8%), 3 s/doc | 32/33 (97.0%), 112 s/doc |
| delivery_notes | 22/30 (73.3%), 0 s/doc | 28/30 (93.3%), 71 s/doc |

## Accuracy by field

| Field | Rules only (no AI) | Conforma (Qwen3-VL 2B) |
|---|---|---|
| delivery_note:carrier_name | 3/3 | 3/3 |
| delivery_note:customer_name | 2/3 | 3/3 |
| delivery_note:delivery_date | 2/3 | 3/3 |
| delivery_note:delivery_note_number | 2/3 | 3/3 |
| delivery_note:has_signature | 0/3 | 1/3 |
| delivery_note:has_stamp | 3/3 | 3/3 |
| delivery_note:po_number | 3/3 | 3/3 |
| delivery_note:supplier_name | 3/3 | 3/3 |
| delivery_note:total_packages | 2/3 | 3/3 |
| delivery_note:total_quantity | 2/3 | 3/3 |
| invoice:amount_ht | 7/7 | 7/7 |
| invoice:amount_ttc | 7/7 | 7/7 |
| invoice:amount_tva | 7/7 | 7/7 |
| invoice:has_stamp | 5/7 | 7/7 |
| invoice:invoice_date | 4/7 | 7/7 |
| invoice:invoice_number | 4/7 | 7/7 |
| invoice:po_number | 7/7 | 7/7 |
| invoice:supplier_name | 6/7 | 7/7 |
| invoice:supplier_nif | 6/7 | 6/7 |
| invoice:supplier_nis | 6/7 | 7/7 |
| invoice:supplier_rc | 6/7 | 7/7 |

## Rules only (no AI): details

Routing (expected -> actual):

* APPROVED -> APPROVED: 3
* APPROVED -> NEEDS_REVIEW: 2
* NEEDS_REVIEW -> NEEDS_REVIEW: 5

Planted problems not caught:

* none

Blocking checks that failed on a document without that planted problem:

* invoices_digital/d03_nif_14_digits.pdf: `supplier_required` Supplier name is missing (misread: supplier_name)
* invoices_digital/d03_nif_14_digits.pdf: `invoice_number_required` Invoice number is missing (misread: invoice_number)
* invoices_digital/d04_unknown_vendor.pdf: `invoice_number_required` Invoice number is missing (misread: invoice_number)
* invoices_scanned/s02_math_error_photocopy.pdf: `nif_required` Supplier NIF is missing (misread: supplier_nif)
* invoices_scanned/s02_math_error_photocopy.pdf: `invoice_number_required` Invoice number is missing (misread: invoice_number)
* delivery_notes/n01_clean.pdf: `dn_signed` Receiver signature not detected (misread: has_signature)
* delivery_notes/n03_clean_new_layout.pdf: `dn_number_required` Delivery note number is missing (misread: delivery_note_number)
* delivery_notes/n03_clean_new_layout.pdf: `dn_quantity_positive` Cannot verify: Total quantity missing (misread: total_quantity)
* delivery_notes/n03_clean_new_layout.pdf: `dn_signed` Receiver signature not detected (misread: has_signature)

Fields read wrong:

* invoices_digital/d03_nif_14_digits.pdf: `supplier_name` printed `SPA Soummam Maintenance`, read `None`
* invoices_digital/d03_nif_14_digits.pdf: `invoice_number` printed `F26/7849`, read `None`
* invoices_digital/d03_nif_14_digits.pdf: `invoice_date` printed `2026-10-26`, read `None`
* invoices_digital/d04_unknown_vendor.pdf: `invoice_number` printed `2026/2723`, read `None`
* invoices_digital/d04_unknown_vendor.pdf: `invoice_date` printed `2026-11-24`, read `None`
* invoices_scanned/s01_clean_scan.pdf: `has_stamp` printed `True`, read `False`
* invoices_scanned/s02_math_error_photocopy.pdf: `supplier_nif` printed `511566275258690`, read `None`
* invoices_scanned/s02_math_error_photocopy.pdf: `invoice_number` printed `FAC/5075/26`, read `None`
* invoices_scanned/s02_math_error_photocopy.pdf: `invoice_date` printed `2026-11-04`, read `None`
* invoices_scanned/s02_math_error_photocopy.pdf: `supplier_nis` printed `111616676307749`, read `None`
* invoices_scanned/s02_math_error_photocopy.pdf: `supplier_rc` printed `11/00-2953672B16`, read `None`
* invoices_scanned/s02_math_error_photocopy.pdf: `has_stamp` printed `True`, read `False`
* delivery_notes/n01_clean.pdf: `has_signature` printed `True`, read `None`
* delivery_notes/n02_no_signature.pdf: `has_signature` printed `False`, read `None`
* delivery_notes/n03_clean_new_layout.pdf: `delivery_note_number` printed `BL/26/0305`, read `None`
* delivery_notes/n03_clean_new_layout.pdf: `delivery_date` printed `2026-11-28`, read `None`
* delivery_notes/n03_clean_new_layout.pdf: `customer_name` printed `SPA Atlas Industries`, read `None`
* delivery_notes/n03_clean_new_layout.pdf: `total_quantity` printed `46.0`, read `None`
* delivery_notes/n03_clean_new_layout.pdf: `total_packages` printed `6.0`, read `None`
* delivery_notes/n03_clean_new_layout.pdf: `has_signature` printed `True`, read `None`

## Conforma (Qwen3-VL 2B): details

Routing (expected -> actual):

* APPROVED -> APPROVED: 2
* APPROVED -> NEEDS_REVIEW: 3
* NEEDS_REVIEW -> NEEDS_REVIEW: 5

Planted problems not caught:

* none

Blocking checks that failed on a document without that planted problem:

* invoices_scanned/s02_math_error_photocopy.pdf: `confidence:supplier_nif` Low extraction confidence (50% < 85%) (misread: supplier_nif)
* invoices_scanned/s02_math_error_photocopy.pdf: `confidence:supplier_nis` Low extraction confidence (50% < 85%)
* invoices_scanned/s02_math_error_photocopy.pdf: `confidence:supplier_rc` Low extraction confidence (50% < 85%)
* invoices_scanned/s03_no_stamp_photocopy.pdf: `confidence:has_stamp` Low extraction confidence (0% < 85%)
* delivery_notes/n01_clean.pdf: `dn_signed` Receiver signature not detected (misread: has_signature)
* delivery_notes/n03_clean_new_layout.pdf: `dn_signed` Receiver signature not detected (misread: has_signature)

Fields read wrong:

* invoices_scanned/s02_math_error_photocopy.pdf: `supplier_nif` printed `511566275258690`, read `511566275256890`
* delivery_notes/n01_clean.pdf: `has_signature` printed `True`, read `False`
* delivery_notes/n03_clean_new_layout.pdf: `has_signature` printed `True`, read `False`
