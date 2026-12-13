#!/usr/bin/env python
"""Generate the labelled validation set: 10 synthetic documents across 3 queues.

    python scripts/generate_eval_set.py          # -> eval_data/

eval_data/
  invoices_digital/   4 born-digital Algerian invoices
  invoices_scanned/   3 image-only scans (1 sharp scan, 2 photocopies: grey paper, low contrast, rotation)
  delivery_notes/     3 bons de livraison
  master_data/        eval_vendors.csv, eval_open_pos.xlsx
  ground_truth.json   printed values per field + the rules expected to fail

Layouts A, B, C, T1 and T2 are the ones the no-AI baseline was written for; D (identifiers
in the footer), M (two pages, totals on page 2) and T3 (boxed delivery note) are new
suppliers' layouts.  All companies, identifiers and amounts are fictitious; fixed seed.
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import math
import random
import sys
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path

import pymupdf as fitz
from openpyxl import Workbook
from PIL import Image, ImageFilter
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas

sys.path.insert(0, str(Path(__file__).resolve().parent))
from generate_test_data import BUYER, draw_signature, draw_stamp  # noqa: E402

TODAY = date.today()
W, H = A4
FR_MONTHS = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août",
             "septembre", "octobre", "novembre", "décembre"]


# ---------------------------------------------------------------------------
# Formatting
# ---------------------------------------------------------------------------
def money(v: float, style: str) -> str:
    s = f"{v:,.2f}"  # 1,190,000.00
    if style == "fr":
        return s.replace(",", " ").replace(".", ",")
    if style == "de":
        return s.replace(",", "X").replace(".", ",").replace("X", ".")
    return s


def fmt_date(d: date, style: str) -> str:
    if style == "slash":
        return d.strftime("%d/%m/%Y")
    if style == "dash":
        return d.strftime("%d-%m-%Y")
    if style == "long":
        return f"{d.day} {FR_MONTHS[d.month - 1]} {d.year}"
    return d.isoformat()


# ---------------------------------------------------------------------------
# Parties
# ---------------------------------------------------------------------------
@dataclass
class Vendor:
    name: str
    city: str
    street: str
    nif: str
    nis: str
    rc: str
    ai: str
    stamp_color: tuple[float, float, float]


def make_vendors(rng: random.Random) -> list[Vendor]:
    specs = [
        ("SARL El Baraka Équipements", "16012 Rouiba, Alger", "Zone Industrielle Rouiba, Lot 45", 16),
        ("EURL Atlas Distribution", "31000 Oran", "12 Boulevard de l'ALN", 31),
        ("SPA Soummam Maintenance", "15000 Tizi Ouzou", "Route nationale 12, Oued Aïssi", 15),
        ("SARL Numidia Informatique", "25000 Constantine", "Cité Daksi, Bloc C n° 7", 25),
        ("EURL Hoggar Fournitures", "11000 Tamanrasset", "Avenue de l'Indépendance", 11),
        ("SNC Benali et Fils", "09000 Blida", "Rue des Frères Bouchama", 9),
        ("SARL Tassili Emballages", "19000 Sétif", "Zone d'activité El Hidhab", 19),
        ("SPA Mitidja Agro-Industrie", "09400 Boufarik", "Route de Chebli, km 3", 9),
        ("EURL Cirta Bureautique", "25000 Constantine", "Rue Abane Ramdane n° 22", 25),
        ("SARL Rym Transport et Logistique", "06000 Béjaïa", "Port de Béjaïa, hangar 14", 6),
        ("SPA Djurdjura Matériaux", "10000 Bouira", "Zone industrielle Oued El Bardi", 10),
        ("SARL Sahel Pharma Distribution", "23000 Annaba", "Cité Seybouse, lot 118", 23),
        ("SARL Mirage Import Export", "16000 Alger", "Rue Didouche Mourad n° 90", 16),  # NOT in master data
    ]
    inks = [(0.12, 0.27, 0.70), (0.42, 0.18, 0.55), (0.05, 0.35, 0.45), (0.55, 0.10, 0.20)]
    out = []
    for i, (name, city, street, wilaya) in enumerate(specs):
        nif = f"{rng.randint(0, 9)}{wilaya:02d}{rng.randint(10, 99)}{rng.randint(0, 10**10 - 1):010d}"
        nis = f"{rng.randint(0, 9)}{wilaya:02d}{rng.randint(10, 99)}{rng.randint(0, 10**10 - 1):010d}"
        rc = f"{wilaya:02d}/00-{rng.randint(1000000, 9999999)}B{rng.randint(10, 24)}"
        ai = f"{wilaya:02d}{rng.randint(10**8, 10**9 - 1)}"
        out.append(Vendor(name, city, street, nif, nis, rc, ai, inks[i % len(inks)]))
    return out


CARRIERS = ["Tafna Express", "Hodna Fret", "Sahara Logistique", "Zibans Transport", "Rapid Colis DZ"]

PRODUCTS = [
    ("Compresseur d'air industriel 500L", 380_000), ("Kit de maintenance compresseur", 45_000),
    ("Flexible haute pression 20 m", 6_000), ("Ramette papier A4 80g (carton de 5)", 1_200),
    ("Toner laser haute capacité", 3_000), ("Ordinateur portable 15 pouces", 118_000),
    ("Écran 24 pouces IPS", 32_500), ("Palette bois 120x80", 2_400), ("Carton double cannelure", 85),
    ("Ciment CPJ 42,5 (sac 50 kg)", 1_150), ("Rond à béton Ø12 (barre 12 m)", 2_950),
    ("Gants nitrile (boîte de 100)", 1_480), ("Maintenance préventive groupe électrogène", 180_000),
    ("Main d'oeuvre technicien (heure)", 5_000), ("Transport frigorifique Alger-Annaba", 95_000),
]


# ---------------------------------------------------------------------------
# Specs
# ---------------------------------------------------------------------------
@dataclass
class Invoice:
    id: str
    queue: str
    layout: str
    vendor: Vendor
    number: str
    issued: date
    po: str | None
    lines: list[tuple[str, float, float]]
    tva_rate: float = 0.19
    ttc_delta: float = 0.0
    nif_printed: str | None = None
    stamp: bool = True
    money_style: str = "fr"
    date_style: str = "slash"
    scan: str | None = None  # None | sharp | rotated | blurry
    expected: list[str] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)

    @property
    def ht(self) -> float:
        return round(sum(q * p for _, q, p in self.lines), 2)

    @property
    def tva(self) -> float:
        return round(self.ht * self.tva_rate, 2)

    @property
    def ttc(self) -> float:
        return round(self.ht + self.tva + self.ttc_delta, 2)

    @property
    def nif(self) -> str:
        return self.nif_printed or self.vendor.nif


@dataclass
class DeliveryNote:
    id: str
    layout: str
    vendor: Vendor
    number: str
    delivered: date
    po: str | None
    items: list[tuple[str, int]]
    packages: int
    carrier: str
    signature: bool = True
    bold_signature: bool = False
    stamp: bool = True
    reservation: str | None = None
    date_style: str = "slash"
    scan: str | None = None
    expected: list[str] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)

    @property
    def total_qty(self) -> int:
        return sum(q for _, q in self.items)


# ---------------------------------------------------------------------------
# Invoice layouts
# ---------------------------------------------------------------------------
def _new_canvas(title: str, author: str) -> tuple[io.BytesIO, canvas.Canvas]:
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    c.setTitle(title)
    c.setAuthor(author)
    c.setCreator("ERP Facturation")
    return buf, c


def _lines_table(c: canvas.Canvas, inv: Invoice, y: float, grid: bool, english: bool) -> float:
    left, right = 18 * mm, W - 18 * mm
    cols = [left, left + 92 * mm, left + 112 * mm, left + 142 * mm, right]
    heads = (["Description", "Qty", "Unit price", "Amount"] if english
             else ["Désignation", "Qté", "P.U. HT", "Montant HT"])
    c.setFillColor(colors.HexColor("#eceff3" if not grid else "#ffffff"))
    c.rect(left, y - 2.5 * mm, right - left, 8 * mm, stroke=1 if grid else 0, fill=1)
    c.setFillColor(colors.black)
    c.setFont("Helvetica-Bold", 9)
    c.drawString(cols[0] + 2 * mm, y, heads[0])
    for i, h in enumerate(heads[1:], start=2):
        c.drawRightString(cols[i] - 2 * mm, y, h)
    c.setFont("Helvetica", 9.5)
    y -= 9 * mm
    for name, qty, price in inv.lines:
        c.drawString(cols[0] + 2 * mm, y, name)
        c.drawRightString(cols[2] - 2 * mm, y, f"{qty:g}")
        c.drawRightString(cols[3] - 2 * mm, y, money(price, inv.money_style))
        c.drawRightString(cols[4] - 2 * mm, y, money(qty * price, inv.money_style))
        c.setStrokeColor(colors.HexColor("#c9d0d8"))
        if grid:
            c.rect(left, y - 3 * mm, right - left, 8 * mm, stroke=1, fill=0)
        else:
            c.line(left, y - 3 * mm, right, y - 3 * mm)
        y -= 8 * mm
    return y


def _stamp_block(c: canvas.Canvas, inv: Invoice, x: float, y: float) -> None:
    if inv.stamp:
        draw_stamp(c, x, y, inv.vendor.name, inv.vendor.stamp_color)
        draw_signature(c, x - 32 * mm, y - 12 * mm)


def invoice_layout_a(inv: Invoice) -> bytes:
    """Classic: supplier block top-left, title block top-right."""
    buf, c = _new_canvas(f"Facture {inv.number}", inv.vendor.name)
    left, right = 18 * mm, W - 18 * mm
    v = inv.vendor
    c.setFillColor(colors.HexColor("#123456"))
    c.rect(0, H - 8 * mm, W, 8 * mm, stroke=0, fill=1)
    c.setFillColor(colors.black)
    c.setFont("Helvetica-Bold", 15)
    c.drawString(left, H - 24 * mm, v.name)
    c.setFont("Helvetica", 9)
    c.drawString(left, H - 30 * mm, v.street)
    c.drawString(left, H - 34.5 * mm, v.city)
    c.setFont("Helvetica", 8.5)
    c.drawString(left, H - 41 * mm, f"RC : {v.rc}     NIF : {inv.nif}")
    c.drawString(left, H - 45.5 * mm, f"NIS : {v.nis}     AI : {v.ai}")
    c.setFont("Helvetica-Bold", 19)
    c.drawRightString(right, H - 24 * mm, "FACTURE")
    c.setFont("Helvetica", 10)
    c.drawRightString(right, H - 31 * mm, f"N° Facture : {inv.number}")
    c.drawRightString(right, H - 36 * mm, f"Date : {fmt_date(inv.issued, inv.date_style)}")
    if inv.po:
        c.drawRightString(right, H - 41 * mm, f"Bon de commande : {inv.po}")
    c.setFont("Helvetica-Bold", 9)
    c.drawString(W / 2 + 4 * mm, H - 60 * mm, "Client")
    c.setFont("Helvetica", 9.5)
    c.drawString(W / 2 + 4 * mm, H - 65 * mm, BUYER["name"])
    c.drawString(W / 2 + 4 * mm, H - 69.5 * mm, BUYER["address"][1])
    y = _lines_table(c, inv, H - 92 * mm, grid=False, english=False) - 8 * mm
    tx = W / 2 + 10 * mm
    for label, val, bold in (("Total HT", inv.ht, False), (f"TVA {inv.tva_rate * 100:g} %", inv.tva, False),
                             ("Total TTC", inv.ttc, True)):
        c.setFont("Helvetica-Bold" if bold else "Helvetica", 11 if bold else 10)
        c.drawString(tx, y, f"{label} :")
        c.drawRightString(right - 2 * mm, y, f"{money(val, inv.money_style)} DA")
        y -= 7 * mm
    c.setFont("Helvetica-Oblique", 8.5)
    c.drawString(left, y - 6 * mm, "Paiement par virement à 30 jours.")
    _stamp_block(c, inv, right - 38 * mm, 55 * mm)
    c.showPage()
    c.save()
    return buf.getvalue()


def invoice_layout_b(inv: Invoice) -> bytes:
    """Administrative: centred title, boxed parties, reference strip, gridded table."""
    buf, c = _new_canvas(f"Facture {inv.number}", inv.vendor.name)
    left, right = 16 * mm, W - 16 * mm
    v = inv.vendor
    c.setFont("Helvetica-Bold", 22)
    c.drawCentredString(W / 2, H - 22 * mm, "F A C T U R E")
    box_top, box_h = H - 30 * mm, 42 * mm
    c.setStrokeColor(colors.black)
    c.rect(left, box_top - box_h, (right - left) / 2 - 3 * mm, box_h)
    c.rect(W / 2 + 3 * mm, box_top - box_h, (right - left) / 2 - 3 * mm, box_h)
    c.setFont("Helvetica-Bold", 8)
    c.drawString(left + 3 * mm, box_top - 5 * mm, "Fournisseur")
    c.drawString(W / 2 + 6 * mm, box_top - 5 * mm, "Client")
    c.setFont("Helvetica-Bold", 10.5)
    c.drawString(left + 3 * mm, box_top - 11 * mm, v.name)
    c.drawString(W / 2 + 6 * mm, box_top - 11 * mm, BUYER["name"])
    c.setFont("Helvetica", 8.5)
    rows = [v.street, v.city, f"N.I.F : {inv.nif}", f"N.I.S : {v.nis}", f"R.C : {v.rc}", f"Art. Imp. : {v.ai}"]
    for i, r in enumerate(rows):
        c.drawString(left + 3 * mm, box_top - (16 + 4.3 * i) * mm, r)
    for i, r in enumerate(BUYER["address"] + [f"N.I.F : {BUYER['nif']}"]):
        c.drawString(W / 2 + 6 * mm, box_top - (16 + 4.3 * i) * mm, r)
    strip = box_top - box_h - 10 * mm
    c.rect(left, strip - 2.5 * mm, right - left, 8 * mm)
    c.setFont("Helvetica", 9.5)
    c.drawString(left + 3 * mm, strip, f"Facture N° : {inv.number}")
    c.drawString(left + 70 * mm, strip, f"Date : {fmt_date(inv.issued, inv.date_style)}")
    if inv.po:
        c.drawString(left + 125 * mm, strip, f"BC N° : {inv.po}")
    y = _lines_table(c, inv, strip - 14 * mm, grid=True, english=False) - 6 * mm
    bx = W / 2 + 15 * mm
    rows = [("Montant HT", inv.ht), (f"T.V.A ({inv.tva_rate * 100:g} %)", inv.tva), ("Net à payer", inv.ttc)]
    c.rect(bx, y - 3 * len(rows) * 7 * mm / 3 + 3 * mm, right - bx, len(rows) * 7 * mm + 2 * mm)
    for label, val in rows:
        c.setFont("Helvetica-Bold" if label == "Net à payer" else "Helvetica", 10)
        c.drawString(bx + 3 * mm, y, label)
        c.drawRightString(right - 3 * mm, y, money(val, inv.money_style))
        y -= 7 * mm
    c.setFont("Helvetica", 8.5)
    c.drawString(left, y - 4 * mm, "Montants exprimés en dinars algériens (DZD).")
    _stamp_block(c, inv, left + 40 * mm, 48 * mm)
    c.showPage()
    c.save()
    return buf.getvalue()


def invoice_layout_c(inv: Invoice) -> bytes:
    """Bilingual key-value: English-first labels in a left column."""
    buf, c = _new_canvas(f"Invoice {inv.number}", inv.vendor.name)
    left, right = 20 * mm, W - 20 * mm
    v = inv.vendor
    c.setFont("Helvetica-Bold", 14)
    c.drawString(left, H - 22 * mm, v.name)
    c.setFont("Helvetica", 9)
    c.drawString(left, H - 27.5 * mm, f"{v.street}, {v.city}")
    c.setFont("Helvetica-Bold", 12)
    c.drawRightString(right, H - 22 * mm, "INVOICE / FACTURE")
    c.setStrokeColor(colors.HexColor("#999999"))
    c.line(left, H - 32 * mm, right, H - 32 * mm)
    kv = [("Invoice No.", inv.number), ("Invoice date", fmt_date(inv.issued, inv.date_style))]
    if inv.po:
        kv.append(("Purchase order", inv.po))
    kv += [("Tax ID (NIF)", inv.nif), ("Stat. ID (NIS)", v.nis), ("Trade register (RC)", v.rc)]
    y = H - 40 * mm
    for k, val in kv:
        c.setFont("Helvetica", 9)
        c.setFillColor(colors.HexColor("#555555"))
        c.drawString(left, y, k)
        c.setFillColor(colors.black)
        c.setFont("Helvetica-Bold", 9.5)
        c.drawString(left + 38 * mm, y, val)
        y -= 5.5 * mm
    c.setFont("Helvetica", 9)
    c.drawString(W / 2 + 15 * mm, H - 40 * mm, "Bill to:")
    c.setFont("Helvetica-Bold", 9.5)
    c.drawString(W / 2 + 15 * mm, H - 45.5 * mm, BUYER["name"])
    c.setFont("Helvetica", 9)
    c.drawString(W / 2 + 15 * mm, H - 50.5 * mm, BUYER["address"][1])
    y = _lines_table(c, inv, y - 10 * mm, grid=False, english=True) - 8 * mm
    tx = W / 2 + 5 * mm
    for label, val, bold in (("Subtotal (HT)", inv.ht, False), (f"VAT {inv.tva_rate * 100:g}%", inv.tva, False),
                             ("Total due (TTC)", inv.ttc, True)):
        c.setFont("Helvetica-Bold" if bold else "Helvetica", 10.5 if bold else 9.5)
        c.drawString(tx, y, label)
        c.drawRightString(right, y, f"DZD {money(val, inv.money_style)}")
        y -= 6.5 * mm
    _stamp_block(c, inv, right - 40 * mm, 50 * mm)
    c.showPage()
    c.save()
    return buf.getvalue()


def draw_signature_bold(c: canvas.Canvas, x: float, y: float) -> None:
    c.saveState()
    c.setStrokeColorRGB(0.04, 0.07, 0.35)
    c.setLineWidth(2.6)
    p = c.beginPath()
    p.moveTo(x, y)
    p.curveTo(x + 14, y + 34, x + 30, y - 26, x + 48, y + 12)
    p.curveTo(x + 62, y + 36, x + 74, y - 18, x + 92, y + 6)
    p.curveTo(x + 104, y + 18, x + 116, y - 8, x + 136, y + 3)
    p.moveTo(x + 20, y - 10)
    p.lineTo(x + 120, y - 6)
    c.drawPath(p, stroke=1, fill=0)
    c.restoreState()


def invoice_layout_d(inv: Invoice) -> bytes:
    """Modern: colour band, metadata grid, per-line VAT column, identifiers only in the footer."""
    buf, c = _new_canvas(f"Facture {inv.number}", inv.vendor.name)
    left, right = 26 * mm, W - 16 * mm
    v = inv.vendor
    c.setFillColor(colors.HexColor("#0e5e57"))
    c.rect(0, 0, 14 * mm, H, stroke=0, fill=1)
    c.setFillColor(colors.black)
    c.setFont("Helvetica-Bold", 17)
    c.drawRightString(right, H - 22 * mm, v.name)
    c.setFont("Helvetica", 9)
    c.drawRightString(right, H - 28 * mm, v.street)
    c.drawRightString(right, H - 32.5 * mm, v.city)
    c.setFont("Helvetica-Bold", 26)
    c.setFillColor(colors.HexColor("#0e5e57"))
    c.drawString(left, H - 24 * mm, "Facture")
    c.setFillColor(colors.black)
    cells = [("Numéro", inv.number), ("Date d'émission", fmt_date(inv.issued, inv.date_style)),
             ("Commande", inv.po or "—"), ("Client", BUYER["name"]), ("Échéance", "30 jours"), ("Devise", "DZD")]
    gx, gy, cw, ch = left, H - 44 * mm, (right - left) / 3, 13 * mm
    for i, (k, val) in enumerate(cells):
        x, y = gx + (i % 3) * cw, gy - (i // 3) * ch
        c.setStrokeColor(colors.HexColor("#b9c7c4"))
        c.rect(x, y - ch + 4 * mm, cw, ch, stroke=1, fill=0)
        c.setFont("Helvetica", 7.5)
        c.setFillColor(colors.HexColor("#4b5b58"))
        c.drawString(x + 2.5 * mm, y, k)
        c.setFillColor(colors.black)
        c.setFont("Helvetica-Bold", 9.5)
        c.drawString(x + 2.5 * mm, y - 5 * mm, val)
    y = gy - 2 * ch - 8 * mm
    c.setFont("Helvetica-Bold", 8.5)
    heads = [("Article", left), ("Qté", left + 88 * mm), ("P.U. HT", left + 112 * mm),
             (f"TVA", left + 132 * mm), ("Total HT", right)]
    for i, (h, x) in enumerate(heads):
        (c.drawString if i == 0 else c.drawRightString)(x + (2 * mm if i == 0 else -2 * mm), y, h)
    c.setFont("Helvetica", 9)
    for name, qty, price in inv.lines:
        y -= 7.5 * mm
        c.drawString(left + 2 * mm, y, name)
        c.drawRightString(left + 86 * mm, y, f"{qty:g}")
        c.drawRightString(left + 110 * mm, y, money(price, inv.money_style))
        c.drawRightString(left + 130 * mm, y, f"{inv.tva_rate * 100:g}%")
        c.drawRightString(right - 2 * mm, y, money(qty * price, inv.money_style))
        c.setStrokeColor(colors.HexColor("#dde4e2"))
        c.line(left, y - 2.5 * mm, right, y - 2.5 * mm)
    y -= 12 * mm
    for label, val, bold in (("Total HT", inv.ht, False), ("Total TVA", inv.tva, False), ("Total TTC", inv.ttc, True)):
        c.setFont("Helvetica-Bold" if bold else "Helvetica", 11 if bold else 9.5)
        c.drawRightString(right - 45 * mm, y, label)
        c.drawRightString(right - 2 * mm, y, money(val, inv.money_style))
        y -= 6.5 * mm
    _stamp_block(c, inv, left + 40 * mm, 55 * mm)
    c.setStrokeColor(colors.HexColor("#0e5e57"))
    c.line(left, 22 * mm, right, 22 * mm)
    c.setFont("Helvetica", 7.5)
    c.drawString(left, 17 * mm, f"{v.name}   RC {v.rc}   NIF {inv.nif}   NIS {v.nis}   AI {v.ai}")
    c.drawString(left, 12.5 * mm, "Banque Extérieure d'Algérie, RIB 002 00123 0123456789 12")
    c.showPage()
    c.save()
    return buf.getvalue()


def invoice_layout_m(inv: Invoice) -> bytes:
    """Two pages: header and first lines on page 1, remaining lines + totals + stamp on page 2."""
    buf, c = _new_canvas(f"Facture {inv.number}", inv.vendor.name)
    left, right = 18 * mm, W - 18 * mm
    v = inv.vendor
    split = max(1, len(inv.lines) - 3)

    def table(rows, y):
        c.setFont("Helvetica-Bold", 9)
        c.drawString(left + 2 * mm, y, "Désignation")
        c.drawRightString(left + 110 * mm, y, "Qté")
        c.drawRightString(left + 140 * mm, y, "P.U. HT")
        c.drawRightString(right - 2 * mm, y, "Montant HT")
        c.setFont("Helvetica", 9.5)
        for name, qty, price in rows:
            y -= 8 * mm
            c.drawString(left + 2 * mm, y, name)
            c.drawRightString(left + 110 * mm, y, f"{qty:g}")
            c.drawRightString(left + 140 * mm, y, money(price, inv.money_style))
            c.drawRightString(right - 2 * mm, y, money(qty * price, inv.money_style))
            c.setStrokeColor(colors.HexColor("#cfd6dd"))
            c.line(left, y - 3 * mm, right, y - 3 * mm)
        return y

    c.setFont("Helvetica-Bold", 15)
    c.drawString(left, H - 24 * mm, v.name)
    c.setFont("Helvetica", 9)
    c.drawString(left, H - 30 * mm, f"{v.street}, {v.city}")
    c.setFont("Helvetica", 8.5)
    c.drawString(left, H - 36 * mm, f"NIF : {inv.nif}   NIS : {v.nis}   RC : {v.rc}")
    c.setFont("Helvetica-Bold", 18)
    c.drawRightString(right, H - 24 * mm, "FACTURE")
    c.setFont("Helvetica", 10)
    c.drawRightString(right, H - 31 * mm, f"N° {inv.number}")
    c.drawRightString(right, H - 36 * mm, f"du {fmt_date(inv.issued, inv.date_style)}")
    if inv.po:
        c.drawRightString(right, H - 41 * mm, f"Réf. commande : {inv.po}")
    c.setFont("Helvetica", 9.5)
    c.drawString(left, H - 54 * mm, f"Client : {BUYER['name']}, {BUYER['address'][1]}")
    table(inv.lines[:split], H - 70 * mm)
    c.setFont("Helvetica-Oblique", 9)
    c.drawRightString(right, 20 * mm, "Suite page 2 / 2")
    c.showPage()
    c.setFont("Helvetica", 8.5)
    c.drawString(left, H - 16 * mm, f"{v.name}, facture N° {inv.number} (suite)")
    y = table(inv.lines[split:], H - 30 * mm) - 12 * mm
    for label, val, bold in (("Total HT", inv.ht, False), (f"TVA {inv.tva_rate * 100:g} %", inv.tva, False),
                             ("Net à payer TTC", inv.ttc, True)):
        c.setFont("Helvetica-Bold" if bold else "Helvetica", 11 if bold else 10)
        c.drawString(W / 2 + 5 * mm, y, label)
        c.drawRightString(right - 2 * mm, y, f"{money(val, inv.money_style)} DA")
        y -= 7 * mm
    _stamp_block(c, inv, right - 38 * mm, 60 * mm)
    c.setFont("Helvetica-Oblique", 9)
    c.drawRightString(right, 20 * mm, "Page 2 / 2")
    c.showPage()
    c.save()
    return buf.getvalue()


INVOICE_LAYOUTS = {"A": invoice_layout_a, "B": invoice_layout_b, "C": invoice_layout_c,
                   "D": invoice_layout_d, "M": invoice_layout_m}


# ---------------------------------------------------------------------------
# Delivery note layouts
# ---------------------------------------------------------------------------
def delivery_layout_t3(dn: DeliveryNote) -> bytes:
    """Boxed form: ordered vs delivered columns, totals box, large signature panel."""
    buf, c = _new_canvas(f"BL {dn.number}", dn.vendor.name)
    left, right = 16 * mm, W - 16 * mm
    v = dn.vendor
    c.setLineWidth(1)
    c.rect(left, H - 40 * mm, right - left, 26 * mm)
    c.setFont("Helvetica-Bold", 13)
    c.drawString(left + 4 * mm, H - 22 * mm, v.name)
    c.setFont("Helvetica", 8.5)
    c.drawString(left + 4 * mm, H - 27.5 * mm, f"{v.street}, {v.city}")
    c.drawString(left + 4 * mm, H - 32 * mm, f"RC {v.rc}")
    c.setFont("Helvetica-Bold", 15)
    c.drawRightString(right - 4 * mm, H - 22 * mm, "BON DE LIVRAISON")
    c.setFont("Helvetica-Bold", 11)
    c.drawRightString(right - 4 * mm, H - 29 * mm, dn.number)
    c.setFont("Helvetica", 9.5)
    c.drawRightString(right - 4 * mm, H - 35 * mm, f"Livré le {fmt_date(dn.delivered, dn.date_style)}")
    y = H - 50 * mm
    c.drawString(left, y, f"Client : {BUYER['name']}")
    c.drawString(left, y - 5.5 * mm, f"Votre commande : {dn.po}" if dn.po else "Votre commande : non communiquée")
    c.drawString(left, y - 11 * mm, f"Transporteur : {dn.carrier}")
    y -= 24 * mm
    c.setFont("Helvetica-Bold", 9)
    c.rect(left, y - 3 * mm, right - left, 8 * mm)
    c.drawString(left + 2 * mm, y, "Désignation")
    c.drawRightString(right - 40 * mm, y, "Commandé")
    c.drawRightString(right - 3 * mm, y, "Livré")
    c.setFont("Helvetica", 9.5)
    for name, qty in dn.items:
        y -= 8 * mm
        c.rect(left, y - 3 * mm, right - left, 8 * mm)
        c.drawString(left + 2 * mm, y, name)
        c.drawRightString(right - 40 * mm, y, str(qty))
        c.drawRightString(right - 3 * mm, y, str(qty))
    y -= 16 * mm
    c.rect(left, y - 12 * mm, 80 * mm, 17 * mm)
    c.setFont("Helvetica-Bold", 10)
    c.drawString(left + 3 * mm, y, f"Total livré : {dn.total_qty}")
    c.drawString(left + 3 * mm, y - 7 * mm, f"Colis : {dn.packages}")
    if dn.reservation:
        c.setFillColor(colors.HexColor("#1f3a8a"))
        c.setFont("Helvetica-Oblique", 11)
        c.drawString(left, 90 * mm, f"Réserves : {dn.reservation}")
        c.setFillColor(colors.black)
    c.setFont("Helvetica-Bold", 9)
    c.drawString(right - 85 * mm, 80 * mm, "Visa et signature du client")
    c.rect(right - 85 * mm, 40 * mm, 85 * mm, 36 * mm)
    if dn.signature:
        (draw_signature_bold if dn.bold_signature else draw_signature)(c, right - 78 * mm, 55 * mm)
    if dn.stamp:
        draw_stamp(c, left + 32 * mm, 55 * mm, v.name, v.stamp_color)
    c.showPage()
    c.save()
    return buf.getvalue()


def delivery_layout(dn: DeliveryNote) -> bytes:
    if dn.layout == "T3":
        return delivery_layout_t3(dn)
    buf, c = _new_canvas(f"BL {dn.number}", dn.vendor.name)
    left, right = 18 * mm, W - 18 * mm
    v = dn.vendor
    english = dn.layout == "T2"
    c.setFont("Helvetica-Bold", 14)
    c.drawString(left, H - 22 * mm, v.name)
    c.setFont("Helvetica", 9)
    c.drawString(left, H - 27.5 * mm, f"{v.street}, {v.city}")
    c.setFont("Helvetica-Bold", 16 if not english else 13)
    c.drawRightString(right, H - 22 * mm, "BON DE LIVRAISON" if not english else "DELIVERY NOTE / BON DE LIVRAISON")
    c.setFont("Helvetica", 10)
    labels = (("N° BL", "Date de livraison", "Bon de commande", "Destinataire", "Transporteur") if not english
              else ("Delivery note No.", "Delivery date", "Customer PO", "Deliver to", "Carrier"))
    rows = [(labels[0], dn.number), (labels[1], fmt_date(dn.delivered, dn.date_style))]
    if dn.po:
        rows.append((labels[2], dn.po))
    rows += [(labels[3], BUYER["name"]), (labels[4], dn.carrier)]
    y = H - 38 * mm
    for k, val in rows:
        c.drawString(left, y, f"{k} : {val}")
        y -= 5.5 * mm
    y -= 6 * mm
    c.setFont("Helvetica-Bold", 9)
    c.drawString(left, y, "Désignation" if not english else "Item")
    c.drawRightString(right, y, "Qté livrée" if not english else "Qty delivered")
    c.setFont("Helvetica", 9.5)
    for name, qty in dn.items:
        y -= 7.5 * mm
        c.drawString(left, y, name)
        c.drawRightString(right, y, str(qty))
        c.setStrokeColor(colors.HexColor("#cccccc"))
        c.line(left, y - 2.5 * mm, right, y - 2.5 * mm)
    y -= 12 * mm
    c.setFont("Helvetica-Bold", 10)
    c.drawString(left, y, (f"Quantité totale livrée : {dn.total_qty}" if not english
                           else f"Total quantity delivered: {dn.total_qty}"))
    c.drawString(left, y - 6 * mm, (f"Nombre de colis : {dn.packages}" if not english else f"Packages: {dn.packages}"))
    if dn.reservation:
        c.setFillColor(colors.HexColor("#1f3a8a"))
        c.setFont("Helvetica-Oblique", 11)
        c.drawString(left, 80 * mm, f"Réserves : {dn.reservation}")
        c.setFillColor(colors.black)
    c.setFont("Helvetica", 8.5)
    c.drawString(right - 70 * mm, 62 * mm, "Signature du réceptionnaire" if not english else "Receiver signature")
    c.rect(right - 72 * mm, 36 * mm, 70 * mm, 24 * mm)
    if dn.signature:
        (draw_signature_bold if dn.bold_signature else draw_signature)(c, right - 64 * mm, 46 * mm)
    if dn.stamp:
        draw_stamp(c, left + 30 * mm, 50 * mm, v.name, v.stamp_color)
    c.showPage()
    c.save()
    return buf.getvalue()


# ---------------------------------------------------------------------------
# Scanning
# ---------------------------------------------------------------------------
def scan(pdf_bytes: bytes, mode: str, seed: int) -> bytes:
    rng = random.Random(seed)
    dpi, blur, noise, angle = {"sharp": (190, 0.0, 10, 0.0), "rotated": (180, 0.4, 12, 0.7),
                               "blurry": (110, 3.2, 18, 0.0), "photocopy": (150, 0.6, 22, 1.2)}[mode]
    src = fitz.open(stream=pdf_bytes, filetype="pdf")
    out = fitz.open()
    for page in src:
        pix = page.get_pixmap(dpi=dpi, colorspace=fitz.csGRAY)
        img = Image.frombytes("L", (pix.width, pix.height), pix.samples)
        if angle:
            img = img.rotate(angle * (1 if rng.random() > 0.5 else -1), resample=Image.BICUBIC, fillcolor=255)
        px = img.load()
        for _ in range(img.width * img.height // 70):
            x, y = rng.randrange(img.width), rng.randrange(img.height)
            px[x, y] = max(0, min(255, px[x, y] + rng.randint(-noise, noise)))
        if blur:
            img = img.filter(ImageFilter.GaussianBlur(blur))
        if mode == "photocopy":  # grey paper, washed-out toner
            img = img.point(lambda v: int(70 + v * 0.62))
        b = io.BytesIO()
        img.convert("RGB").save(b, format="JPEG", quality=82)
        p = out.new_page(width=page.rect.width, height=page.rect.height)
        p.insert_image(p.rect, stream=b.getvalue())
    out.set_metadata({"producer": "Canon imageRUNNER scan", "creator": "Scan to PDF"})
    data = out.tobytes(deflate=True, garbage=3)
    src.close()
    out.close()
    return data


# ---------------------------------------------------------------------------
# The plan: explicit, so every issue type is covered
# ---------------------------------------------------------------------------
NEW_LAYOUTS = {"D", "M", "T3"}  # layouts the no-AI baseline has no patterns for


def build_plan(vendors: list[Vendor], rng: random.Random):
    """10 documents over the 3 queues, one planted problem each (or none).

    Layouts A, B, C (invoices) and T1, T2 (delivery notes) are "known": the no-AI
    baseline was written for them.  D (identifiers in the footer), M (two pages,
    totals on page 2) and T3 (boxed delivery note) are new suppliers' layouts.
    """
    known, unknown = vendors[:12], vendors[12]
    po_seq = iter(range(1101, 1999))
    num_formats = [lambda n: f"FAC-2026-{n:04d}", lambda n: f"F26/{n:04d}", lambda n: f"INV-26-{n:04d}",
                   lambda n: f"2026/{n:04d}", lambda n: f"FA{n:05d}", lambda n: f"FAC/{n:04d}/26"]

    def lines(k: int) -> list[tuple[str, float, float]]:
        picks = rng.sample(PRODUCTS, k)
        return [(name, float(rng.choice([1, 2, 3, 4, 5, 10, 12, 20, 50]) if price < 50_000 else rng.choice([1, 2])),
                 float(price)) for name, price in picks]

    def inv(id_, queue, layout, vendor_i, *, k=3, money_style="fr", date_style="slash", days=None, po=True,
            **kw) -> Invoice:
        vendor = unknown if vendor_i == "unknown" else known[vendor_i]
        return Invoice(
            id=id_, queue=queue, layout=layout, vendor=vendor,
            number=num_formats[rng.randrange(len(num_formats))](rng.randint(100, 9999)),
            issued=TODAY - timedelta(days=days if days is not None else rng.randint(2, 40)),
            po=f"PO-2026-{next(po_seq)}" if po else None, lines=lines(k), money_style=money_style,
            date_style=date_style, **kw)

    D, S = "invoices_digital", "invoices_scanned"
    invoices = [
        inv("d01_clean", D, "A", 0, tags=["clean"]),
        inv("d02_math_error", D, "B", 1, money_style="de", date_style="long", ttc_delta=10_000,
            expected=["ht_plus_tva_equals_ttc"], tags=["HT + TVA != TTC"]),
        inv("d03_nif_14_digits", D, "D", 2, money_style="en", date_style="iso", expected=["nif_format"],
            tags=["NIF with 14 digits", "new layout"]),
        inv("d04_unknown_vendor", D, "M", "unknown", k=7, expected=["vendor_active"],
            tags=["supplier not in vendor list", "new layout, 2 pages"]),
        inv("s01_clean_scan", S, "C", 3, scan="sharp", money_style="en", date_style="iso", tags=["clean", "scan"]),
        inv("s02_math_error_photocopy", S, "D", 4, scan="photocopy", ttc_delta=-2_500.5,
            expected=["ht_plus_tva_equals_ttc"], tags=["HT + TVA != TTC", "new layout", "photocopy"]),
        inv("s03_no_stamp_photocopy", S, "A", 5, scan="photocopy", stamp=False, expected=["stamp_present"],
            tags=["no stamp", "photocopy"]),
    ]
    for i in invoices:
        if "nif_14" in i.id:
            i.nif_printed = i.vendor.nif[:7] + i.vendor.nif[8:]

    dn_seq = iter(range(300, 999))

    def dn(id_, layout, vendor_i, *, po="known", days=None, **kw) -> DeliveryNote:
        items = [(name, rng.choice([1, 2, 4, 5, 10, 20, 40])) for name, _ in rng.sample(PRODUCTS, rng.randint(2, 4))]
        po_value = {"known": f"PO-2026-{next(po_seq)}", "unknown": f"PO-2026-{rng.randint(7000, 7999)}", None: None}[po]
        return DeliveryNote(
            id=id_, layout=layout, vendor=known[vendor_i],
            number=rng.choice([f"BL-2026-{next(dn_seq):04d}", f"BL/26/{next(dn_seq):04d}"]),
            delivered=TODAY - timedelta(days=days if days is not None else rng.randint(1, 20)), po=po_value,
            items=items, packages=rng.randint(1, 12), carrier=rng.choice(CARRIERS), **kw)

    notes = [
        dn("n01_clean", "T1", 6, tags=["clean"]),
        dn("n02_no_signature", "T2", 7, signature=False, expected=["dn_signed"], tags=["no signature"]),
        dn("n03_clean_new_layout", "T3", 8, bold_signature=True, date_style="long", tags=["clean", "new layout"]),
    ]
    return known, invoices, notes


# ---------------------------------------------------------------------------
def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", default=None)
    ap.add_argument("--seed", type=int, default=2026)
    args = ap.parse_args()
    args.out = args.out or str(Path(__file__).resolve().parents[1] / "eval_data")
    rng = random.Random(args.seed)
    out = Path(args.out)
    for sub in ("invoices_digital", "invoices_scanned", "delivery_notes", "master_data"):
        (out / sub).mkdir(parents=True, exist_ok=True)

    vendors = make_vendors(rng)
    known, invoices, notes = build_plan(vendors, rng)
    truth = []

    for i, iv in enumerate(invoices):
        pdf = INVOICE_LAYOUTS[iv.layout](iv)
        if iv.scan:
            pdf = scan(pdf, iv.scan, seed=args.seed + i)
        rel = f"{iv.queue}/{iv.id}.pdf"
        (out / rel).write_bytes(pdf)
        truth.append({
            "file": rel, "queue": iv.queue, "doc_type": "invoice", "layout": iv.layout,
            "new_layout": iv.layout in NEW_LAYOUTS,
            "money_style": iv.money_style, "date_style": iv.date_style, "scan": iv.scan, "tags": iv.tags,
            "expected_failures": iv.expected, "expected_rejected": iv.scan == "blurry",
            "fields": {
                "supplier_name": iv.vendor.name, "supplier_nif": iv.nif, "invoice_number": iv.number,
                "amount_ttc": iv.ttc, "invoice_date": iv.issued.isoformat(), "po_number": iv.po,
                "supplier_nis": iv.vendor.nis, "supplier_rc": iv.vendor.rc, "amount_ht": iv.ht,
                "amount_tva": iv.tva, "has_stamp": iv.stamp,
            },
        })
    for i, n in enumerate(notes):
        pdf = delivery_layout(n)
        if n.scan:
            pdf = scan(pdf, n.scan, seed=args.seed + 100 + i)
        rel = f"delivery_notes/{n.id}.pdf"
        (out / rel).write_bytes(pdf)
        truth.append({
            "file": rel, "queue": "delivery_notes", "doc_type": "delivery_note", "layout": n.layout,
            "new_layout": n.layout in NEW_LAYOUTS,
            "date_style": n.date_style, "scan": n.scan, "tags": n.tags, "expected_failures": n.expected,
            "expected_rejected": False,
            "fields": {
                "delivery_note_number": n.number, "supplier_name": n.vendor.name,
                "delivery_date": n.delivered.isoformat(), "po_number": n.po, "customer_name": BUYER["name"],
                "total_quantity": float(n.total_qty), "total_packages": float(n.packages),
                "carrier_name": n.carrier, "has_signature": n.signature, "has_stamp": n.stamp,
            },
        })

    # Master data: known vendors (+ filler), every PO except the deliberately unknown ones.
    with open(out / "master_data" / "eval_vendors.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh, delimiter=";")
        w.writerow(["NIF", "Raison Sociale", "Ville", "Statut", "Plafond Annuel (DA)"])
        for v in known:
            w.writerow([v.nif, v.name, v.city.split(" ", 1)[1], "active", money(rng.uniform(1e6, 5e7), "fr")])
        for k in range(30):
            w.writerow([f"0{rng.randint(10**13, 10**14 - 1)}", f"SARL Fournisseur {k + 1}", "Alger", "active",
                        money(rng.uniform(1e5, 1e7), "fr")])
    wb = Workbook()
    ws = wb.active
    ws.append(["PO Number", "Vendor NIF", "Approved Total (DA)", "Status"])
    for iv in invoices:
        if iv.po:
            approved = iv.ttc * 0.8 if "over_budget" in iv.id else math.ceil(iv.ttc * 1.15 + 1000)
            ws.append([iv.po, iv.vendor.nif, money(approved, "fr"), "open"])
    for n in notes:
        if n.po and "unknown_po" not in n.id:
            ws.append([n.po, n.vendor.nif, money(rng.uniform(1e5, 2e6), "fr"), "open"])
    for row in ws.iter_rows(min_row=2, min_col=2, max_col=2):
        for cell in row:
            cell.number_format = "@"
    wb.save(out / "master_data" / "eval_open_pos.xlsx")

    (out / "ground_truth.json").write_text(json.dumps(truth, ensure_ascii=False, indent=2), encoding="utf-8")
    counts = {}
    for t in truth:
        counts[t["queue"]] = counts.get(t["queue"], 0) + 1
    print(f"wrote {len(truth)} documents to {out}: {counts}")


if __name__ == "__main__":
    main()
