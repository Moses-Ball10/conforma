#!/usr/bin/env python
"""Generate realistic synthetic test documents + master data (100% local).

    python scripts/generate_test_data.py [--out sample_data]

Creates
  sample_data/invoices/
    invoice_01_clean.pdf               born-digital, valid NIF, HT+TVA=TTC, stamp + signature
    invoice_02_math_nif_error.pdf      14-digit NIF, TTC off by 10 000 DA, /Producer = Canva
    invoice_03_blurry_no_stamp.pdf     image-only scan, heavily defocused, no stamp (blur gate)
    invoice_04_scanned_no_stamp.pdf    image-only sharp scan (OCR path), no stamp
    delivery_note_01.pdf               bon de livraison for the Delivery Note pack
  sample_data/master_data/
    vendors.csv                        ';' separated, European numbers, leading-zero NIFs
    open_pos.xlsx                      PO list with approved totals (text + numeric cells)

All company names, identifiers and amounts are fictitious.
"""
from __future__ import annotations

import argparse
import csv
import io
import random
import sys
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path

import pymupdf as fitz  # PyMuPDF
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from PIL import Image, ImageFilter
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

TODAY = date.today()
BUYER = {
    "name": "SPA Atlas Industries",
    "address": ["Cité du 5 Juillet, Bt 12", "16111 Bab Ezzouar, Alger"],
    "nif": "000916011112222",
}


@dataclass
class Line:
    designation: str
    qty: float
    unit_price: float

    @property
    def total(self) -> float:
        return round(self.qty * self.unit_price, 2)


@dataclass
class InvoiceSpec:
    filename: str
    supplier: str
    address: list[str]
    nif_printed: str
    nis: str
    rc: str
    ai: str
    number: str
    issued: date
    po: str | None
    lines: list[Line]
    tva_rate: float = 0.19
    ttc_override: float | None = None
    stamp: bool = True
    producer: str = "ReportLab PDF Library - www.reportlab.com"
    creator: str = "ERP Facturation v4.2"
    stamp_color: tuple[float, float, float] = (0.12, 0.27, 0.70)
    extra_notes: list[str] = field(default_factory=list)

    @property
    def ht(self) -> float:
        return round(sum(l.total for l in self.lines), 2)

    @property
    def tva(self) -> float:
        return round(self.ht * self.tva_rate, 2)

    @property
    def ttc(self) -> float:
        return self.ttc_override if self.ttc_override is not None else round(self.ht + self.tva, 2)


def fr_amount(v: float) -> str:
    """1190000.0 -> '1 190 000,00' (French/Algerian formatting)."""
    s = f"{v:,.2f}"
    return s.replace(",", " ").replace(".", ",")


def fr_date(d: date) -> str:
    return d.strftime("%d/%m/%Y")


# ---------------------------------------------------------------------------
# Drawing helpers
# ---------------------------------------------------------------------------
def draw_stamp(c: canvas.Canvas, x: float, y: float, name: str, color: tuple[float, float, float]) -> None:
    c.saveState()
    c.setStrokeColorRGB(*color)
    c.setFillColorRGB(*color)
    c.setLineWidth(2.2)
    c.circle(x, y, 23 * mm, stroke=1, fill=0)
    c.setLineWidth(1)
    c.circle(x, y, 18 * mm, stroke=1, fill=0)
    c.setFont("Helvetica-Bold", 7.5)
    words = name.upper()
    import math
    radius = 20.4 * mm
    start = 160
    span = 140
    for i, ch in enumerate(words):
        angle = math.radians(start - span * i / max(len(words) - 1, 1))
        cx, cy = x + radius * math.cos(angle), y + radius * math.sin(angle)
        c.saveState()
        c.translate(cx, cy)
        c.rotate(math.degrees(angle) - 90)
        c.drawCentredString(0, -2.5, ch)
        c.restoreState()
    c.setFont("Helvetica-Bold", 9)
    c.drawCentredString(x, y + 3, "CACHET")
    c.setFont("Helvetica", 6.5)
    c.drawCentredString(x, y - 6, "La Direction")
    c.restoreState()


def draw_signature(c: canvas.Canvas, x: float, y: float) -> None:
    c.saveState()
    c.setStrokeColorRGB(0.05, 0.08, 0.3)
    c.setLineWidth(1.3)
    p = c.beginPath()
    p.moveTo(x, y)
    p.curveTo(x + 10, y + 25, x + 22, y - 18, x + 34, y + 8)
    p.curveTo(x + 44, y + 26, x + 52, y - 12, x + 66, y + 4)
    p.curveTo(x + 74, y + 12, x + 82, y - 4, x + 98, y + 2)
    c.drawPath(p, stroke=1, fill=0)
    c.restoreState()


def build_invoice_pdf(spec: InvoiceSpec) -> bytes:
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    c.setTitle(f"Facture {spec.number}")
    c.setAuthor(spec.supplier)
    c.setCreator(spec.creator)
    if hasattr(c, "setProducer"):
        c.setProducer(spec.producer)
    W, H = A4
    left, right = 18 * mm, W - 18 * mm

    # Supplier header
    c.setFillColor(colors.HexColor("#0f2a4a"))
    c.rect(0, H - 9 * mm, W, 9 * mm, stroke=0, fill=1)
    c.setFillColor(colors.black)
    c.setFont("Helvetica-Bold", 16)
    c.drawString(left, H - 24 * mm, spec.supplier)
    c.setFont("Helvetica", 9)
    for i, line in enumerate(spec.address):
        c.drawString(left, H - (30 + 4.5 * i) * mm, line)
    yid = H - (30 + 4.5 * len(spec.address) + 2) * mm
    c.setFont("Helvetica", 8.5)
    c.drawString(left, yid, f"RC : {spec.rc}     NIF : {spec.nif_printed}")
    c.drawString(left, yid - 4.5 * mm, f"NIS : {spec.nis}     AI : {spec.ai}")

    # Title block
    c.setFont("Helvetica-Bold", 20)
    c.drawRightString(right, H - 24 * mm, "FACTURE / INVOICE")
    c.setFont("Helvetica", 10)
    c.drawRightString(right, H - 31 * mm, f"N° Facture / Invoice No : {spec.number}")
    c.drawRightString(right, H - 36 * mm, f"Date : {fr_date(spec.issued)}")
    if spec.po:
        c.drawRightString(right, H - 41 * mm, f"Bon de commande / PO : {spec.po}")

    # Buyer
    by = H - 62 * mm
    c.setStrokeColor(colors.HexColor("#9aa7b8"))
    c.roundRect(W / 2, by - 22 * mm, right - W / 2, 26 * mm, 3, stroke=1, fill=0)
    c.setFont("Helvetica-Bold", 9)
    c.drawString(W / 2 + 4 * mm, by - 1 * mm, "Client / Bill to")
    c.setFont("Helvetica", 9.5)
    c.drawString(W / 2 + 4 * mm, by - 6.5 * mm, BUYER["name"])
    for i, line in enumerate(BUYER["address"]):
        c.drawString(W / 2 + 4 * mm, by - (11 + 4.5 * i) * mm, line)
    c.setFont("Helvetica", 8.5)
    c.drawString(W / 2 + 4 * mm, by - 20 * mm, f"NIF client : {BUYER['nif']}")

    # Lines table
    ty = H - 98 * mm
    cols = [left, left + 92 * mm, left + 112 * mm, left + 142 * mm, right]
    c.setFillColor(colors.HexColor("#e8eef6"))
    c.rect(left, ty - 2 * mm, right - left, 8 * mm, stroke=0, fill=1)
    c.setFillColor(colors.black)
    c.setFont("Helvetica-Bold", 9)
    heads = ["Désignation / Description", "Qté", "P.U. HT (DA)", "Montant HT (DA)"]
    c.drawString(cols[0] + 2 * mm, ty, heads[0])
    c.drawRightString(cols[2] - 2 * mm, ty, heads[1])
    c.drawRightString(cols[3] - 2 * mm, ty, heads[2])
    c.drawRightString(cols[4] - 2 * mm, ty, heads[3])
    c.setFont("Helvetica", 9.5)
    y = ty - 9 * mm
    for ln in spec.lines:
        c.drawString(cols[0] + 2 * mm, y, ln.designation)
        c.drawRightString(cols[2] - 2 * mm, y, f"{ln.qty:g}")
        c.drawRightString(cols[3] - 2 * mm, y, fr_amount(ln.unit_price))
        c.drawRightString(cols[4] - 2 * mm, y, fr_amount(ln.total))
        c.setStrokeColor(colors.HexColor("#d5dce6"))
        c.line(left, y - 3 * mm, right, y - 3 * mm)
        y -= 8 * mm

    # Totals
    tx, y = W / 2 + 10 * mm, y - 8 * mm
    rows = [("Total HT", spec.ht), (f"TVA {int(spec.tva_rate * 100)} %", spec.tva), ("Total TTC", spec.ttc)]
    for label, val in rows:
        bold = label == "Total TTC"
        c.setFont("Helvetica-Bold" if bold else "Helvetica", 11 if bold else 10)
        c.drawString(tx, y, f"{label} :")
        c.drawRightString(right - 2 * mm, y, f"{fr_amount(val)} DA")
        y -= 7 * mm
    c.setFont("Helvetica-Oblique", 8.5)
    c.drawString(left, y - 4 * mm, "Arrêtée la présente facture à la somme indiquée en Total TTC (toutes taxes comprises).")
    c.drawString(left, y - 9 * mm, "Mode de paiement : virement bancaire à 30 jours  —  Payment terms: bank transfer, 30 days.")
    for i, note in enumerate(spec.extra_notes):
        c.drawString(left, y - (14 + 5 * i) * mm, note)

    # Stamp & signature
    if spec.stamp:
        draw_stamp(c, right - 38 * mm, 52 * mm, spec.supplier, spec.stamp_color)
        draw_signature(c, right - 70 * mm, 40 * mm)
        c.setFont("Helvetica", 8)
        c.setFillColor(colors.black)
        c.drawString(right - 78 * mm, 30 * mm, "Cachet et signature / Stamp & signature")

    # Footer
    c.setFont("Helvetica", 7.5)
    c.setFillColor(colors.HexColor("#4a5568"))
    c.drawString(left, 14 * mm, f"{spec.supplier} — RIB fictif : 00799999 0012345678 91 — banque de démonstration")
    c.drawRightString(right, 14 * mm, "Page 1/1")
    c.showPage()
    c.save()
    return buf.getvalue()


def rasterize(pdf_bytes: bytes, *, dpi: int, blur: float = 0.0, noise: int = 0, seed: int = 7) -> bytes:
    """Turn a born-digital PDF into an image-only 'scanned' PDF."""
    src = fitz.open(stream=pdf_bytes, filetype="pdf")
    out = fitz.open()
    rng = random.Random(seed)
    for page in src:
        pix = page.get_pixmap(dpi=dpi, colorspace=fitz.csGRAY)
        img = Image.frombytes("L", (pix.width, pix.height), pix.samples)
        if noise:
            px = img.load()
            for _ in range(img.width * img.height // 60):
                x, y = rng.randrange(img.width), rng.randrange(img.height)
                px[x, y] = max(0, min(255, px[x, y] + rng.randint(-noise, noise)))
        if blur:
            img = img.filter(ImageFilter.GaussianBlur(blur))
        buf = io.BytesIO()
        img.convert("RGB").save(buf, format="JPEG", quality=85)
        new_page = out.new_page(width=page.rect.width, height=page.rect.height)
        new_page.insert_image(new_page.rect, stream=buf.getvalue())
    out.set_metadata({"producer": "Scanner HP ScanJet Pro 3000", "creator": "HP Scan"})
    data = out.tobytes(deflate=True, garbage=3)
    src.close()
    out.close()
    return data


def build_delivery_note() -> bytes:
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    c.setCreator("ERP Logistique v2")
    W, H = A4
    left, right = 18 * mm, W - 18 * mm
    c.setFont("Helvetica-Bold", 15)
    c.drawString(left, H - 24 * mm, "SARL El Baraka Équipements")
    c.setFont("Helvetica", 9)
    c.drawString(left, H - 30 * mm, "Zone Industrielle Rouiba, Lot 45, 16012 Alger")
    c.setFont("Helvetica-Bold", 18)
    c.drawRightString(right, H - 24 * mm, "BON DE LIVRAISON")
    c.setFont("Helvetica", 10)
    c.drawRightString(right, H - 31 * mm, "N° BL : BL-2026-0388")
    c.drawRightString(right, H - 36 * mm, f"Date de livraison : {fr_date(TODAY - timedelta(days=3))}")
    c.drawRightString(right, H - 41 * mm, "Bon de commande / PO : PO-2026-0017")
    c.drawString(left, H - 52 * mm, f"Destinataire / Customer : {BUYER['name']}")
    c.drawString(left, H - 57 * mm, "Transporteur / Carrier : Tafna Express")
    y = H - 75 * mm
    c.setFont("Helvetica-Bold", 9)
    c.drawString(left, y, "Désignation")
    c.drawRightString(right - 40 * mm, y, "Qté commandée")
    c.drawRightString(right, y, "Qté livrée")
    c.setFont("Helvetica", 9.5)
    items = [("Compresseur d'air industriel 500L", 2, 2), ("Kit de maintenance compresseur", 4, 4),
             ("Flexible haute pression 20 m", 10, 10)]
    for name, ordered, delivered in items:
        y -= 8 * mm
        c.drawString(left, y, name)
        c.drawRightString(right - 40 * mm, y, str(ordered))
        c.drawRightString(right, y, str(delivered))
    y -= 12 * mm
    c.setFont("Helvetica-Bold", 10)
    c.drawString(left, y, "Quantité totale livrée : 16")
    c.drawString(left, y - 6 * mm, "Nombre de colis : 5")
    c.setFont("Helvetica", 8.5)
    c.drawString(left, 45 * mm, "Réception sans réserve — Received in good condition.")
    c.drawString(right - 70 * mm, 60 * mm, "Signature du réceptionnaire")
    draw_signature(c, right - 66 * mm, 48 * mm)
    draw_stamp(c, left + 30 * mm, 70 * mm, "SARL El Baraka Équipements", (0.12, 0.27, 0.70))
    c.showPage()
    c.save()
    return buf.getvalue()


# ---------------------------------------------------------------------------
# Master data
# ---------------------------------------------------------------------------
VENDORS = [
    ("000216012345678", "SARL El Baraka Équipements", "000216010012345", "16/00-0123456B12", "Alger", "active", 25_000_000),
    ("000316098765432", "EURL Atlas Distribution", "000316019988776", "31/00-0987654B15", "Oran", "active", 4_500_000.5),
    ("001516077712345", "SPA Soummam Maintenance", "001516020033445", "15/00-0777123B09", "Tizi Ouzou", "active", 8_200_000),
]


def make_vendors_csv(path: Path) -> None:
    rng = random.Random(42)
    cities = ["Alger", "Oran", "Constantine", "Annaba", "Blida", "Sétif", "Béjaïa", "Tlemcen", "Batna"]
    forms = ["SARL", "EURL", "SPA", "SNC"]
    words = ["Nour", "Sahel", "Tassili", "Hoggar", "Djurdjura", "Mitidja", "Chelia", "Medina", "Zianide",
             "Numidia", "Cirta", "Ifri", "Atlas", "Rym", "Sabil", "Ennasr", "Amel", "Wiam"]
    sectors = ["Distribution", "Services", "Industries", "BTP", "Import-Export", "Informatique", "Transport"]
    rows = list(VENDORS)
    used = {v[0] for v in rows}
    while len(rows) < 60:
        wilaya = rng.randint(1, 58)
        nif = f"{rng.randint(0, 9)}{wilaya:02d}{rng.randint(0, 99):02d}{rng.randint(0, 10**10 - 1):010d}"
        if nif in used:
            continue
        used.add(nif)
        name = f"{rng.choice(forms)} {rng.choice(words)} {rng.choice(sectors)}"
        nis = f"{rng.randint(0, 10**15 - 1):015d}"
        rc = f"{wilaya:02d}/00-{rng.randint(0, 9999999):07d}B{rng.randint(0, 25):02d}"
        status = "active" if rng.random() > 0.12 else "blocked"
        rows.append((nif, name, nis, rc, rng.choice(cities), status, round(rng.uniform(1e5, 5e7), 2)))
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh, delimiter=";")
        w.writerow(["NIF", " Raison Sociale ", "NIS", "N° RC", "Ville", "Statut", "Plafond Annuel (DA)"])
        for nif, name, nis, rc, city, status, ceiling in rows:
            # Mixed whitespace on purpose: the importer must trim it.
            w.writerow([nif, f"  {name} ", nis, rc, city, status, fr_amount(ceiling)])


def make_open_pos_xlsx(path: Path) -> None:
    wb = Workbook()
    ws = wb.active
    ws.title = "Open POs"
    ws.append(["PO Number", "Vendor NIF", "Vendor", "Approved Total (DA)", "Status", "Issue Date"])
    for cell in ws[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="0F2A4A")
    pos = [
        ("PO-2026-0017", "000216012345678", "SARL El Baraka Équipements", "1 250 000,00", "open"),
        ("PO-2026-0023", "000316098765432", "EURL Atlas Distribution", 600000, "open"),
        ("PO-2026-0031", "001516077712345", "SPA Soummam Maintenance", "300 000,00", "open"),
        ("PO-2026-0044", "000216012345678", "SARL El Baraka Équipements", "75 500,00", "open"),
        ("PO-2026-0009", "000316098765432", "EURL Atlas Distribution", 120000.5, "closed"),
    ]
    rng = random.Random(9)
    for i in range(50, 90):
        pos.append((f"PO-2026-{i:04d}", f"0{rng.randint(10**13, 10**14 - 1)}", "Divers fournisseur",
                    fr_amount(rng.uniform(1e4, 9e6)), rng.choice(["open", "open", "closed"])))
    for po, nif, vendor, total, status in pos:
        ws.append([po, nif, vendor, total, status, (TODAY - timedelta(days=rng.randint(10, 90))).isoformat()])
    for col, width in zip("ABCDEF", (16, 20, 32, 20, 10, 12)):
        ws.column_dimensions[col].width = width
    # Keep NIFs as text so leading zeros survive.
    for row in ws.iter_rows(min_row=2, min_col=2, max_col=2):
        for cell in row:
            cell.number_format = "@"
    wb.save(path)


# ---------------------------------------------------------------------------
def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", default=str(ROOT / "sample_data"))
    args = parser.parse_args()
    out = Path(args.out)
    inv_dir, md_dir = out / "invoices", out / "master_data"
    inv_dir.mkdir(parents=True, exist_ok=True)
    md_dir.mkdir(parents=True, exist_ok=True)

    baraka = InvoiceSpec(
        filename="invoice_01_clean.pdf", supplier="SARL El Baraka Équipements",
        address=["Zone Industrielle Rouiba, Lot 45", "16012 Rouiba, Alger — Tél : 023 86 45 10"],
        nif_printed="000216012345678", nis="000216010012345", rc="16/00-0123456B12", ai="16012345678",
        number="FAC-2026-0142", issued=TODAY - timedelta(days=6), po="PO-2026-0017",
        lines=[Line("Compresseur d'air industriel 500L", 2, 380_000.00),
               Line("Kit de maintenance compresseur", 4, 45_000.00),
               Line("Flexible haute pression 20 m", 10, 6_000.00)],
    )
    atlas = InvoiceSpec(
        filename="invoice_02_math_nif_error.pdf", supplier="EURL Atlas Distribution",
        address=["12 Boulevard de l'ALN", "31000 Oran — Tél : 041 33 22 11"],
        nif_printed="00031609876543",  # one digit missing -> regex error + fuzzy vendor match
        nis="000316019988776", rc="31/00-0987654B15", ai="31098765432",
        number="ATL/2026/0907", issued=TODAY - timedelta(days=12), po="PO-2026-0023",
        lines=[Line("Palettes de papier A4 80g (carton de 5 ramettes)", 300, 1_200.00),
               Line("Toner laser haute capacité", 30, 3_000.00)],
        ttc_override=None, producer="Canva", creator="Canva",
        stamp_color=(0.55, 0.1, 0.45),
    )
    atlas.ttc_override = round(atlas.ht + atlas.tva + 10_000.00, 2)  # arithmetic error on the document
    sonatrade = InvoiceSpec(
        filename="invoice_03_blurry_no_stamp.pdf", supplier="SPA Soummam Maintenance",
        address=["Route nationale 12, Oued Aïssi", "15000 Tizi Ouzou — Tél : 026 21 54 87"],
        nif_printed="001516077712345", nis="001516020033445", rc="15/00-0777123B09", ai="15077712345",
        number="SNT-26-00731", issued=TODAY - timedelta(days=4), po="PO-2026-0031",
        lines=[Line("Maintenance préventive groupe électrogène", 1, 180_000.00),
               Line("Pièces de rechange (filtres, courroies)", 1, 70_000.00)],
        stamp=False,
    )
    scanned = InvoiceSpec(
        filename="invoice_04_scanned_no_stamp.pdf", supplier="SPA Soummam Maintenance",
        address=sonatrade.address, nif_printed="001516077712345", nis="001516020033445",
        rc="15/00-0777123B09", ai="15077712345", number="SNT-26-00745", issued=TODAY - timedelta(days=2),
        po="PO-2026-0031",
        lines=[Line("Maintenance corrective compresseur", 1, 200_000.00),
               Line("Main d'oeuvre technicien (heures)", 10, 5_000.00)],
        stamp=False,
    )

    from app.pipeline.preflight import blur_score  # noqa: E402 - backend on sys.path

    (inv_dir / baraka.filename).write_bytes(build_invoice_pdf(baraka))
    (inv_dir / atlas.filename).write_bytes(build_invoice_pdf(atlas))
    blurry = rasterize(build_invoice_pdf(sonatrade), dpi=110, blur=3.2, noise=18)
    (inv_dir / sonatrade.filename).write_bytes(blurry)
    sharp = rasterize(build_invoice_pdf(scanned), dpi=200, blur=0.0, noise=10)
    (inv_dir / scanned.filename).write_bytes(sharp)
    (inv_dir / "delivery_note_01.pdf").write_bytes(build_delivery_note())

    make_vendors_csv(md_dir / "vendors.csv")
    make_open_pos_xlsx(md_dir / "open_pos.xlsx")

    # Report sharpness as the pre-flight stage will see it (200 DPI, max 1500 px).
    for name in ("invoice_03_blurry_no_stamp.pdf", "invoice_04_scanned_no_stamp.pdf"):
        doc = fitz.open(inv_dir / name)
        page = doc[0]
        zoom = 200 / 72
        zoom *= min(1.0, 1500 / (max(page.rect.width, page.rect.height) * zoom))
        png = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom)).tobytes("png")
        print(f"  {name:38s} blur score = {blur_score(png):8.1f}")
        doc.close()

    print(f"\nWrote test documents to {inv_dir}")
    for spec in (baraka, atlas, sonatrade, scanned):
        print(f"  {spec.filename:38s} HT={fr_amount(spec.ht):>14s}  TVA={fr_amount(spec.tva):>12s}  "
              f"TTC={fr_amount(spec.ttc):>14s}  NIF={spec.nif_printed}  stamp={spec.stamp}")
    print(f"Wrote master data to {md_dir}: vendors.csv (60 vendors), open_pos.xlsx (45 POs)")


if __name__ == "__main__":
    main()
