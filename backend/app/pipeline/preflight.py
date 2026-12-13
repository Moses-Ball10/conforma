"""Stage 2 — pre-flight: render, blur gate, tamper metadata, word boxes.

All processing is local:
  * PyMuPDF renders PDF pages at 200 DPI (longest side capped at 1500 px) and
    supplies word boxes for born-digital pages (>= NATIVE_TEXT_MIN_CHARS chars);
  * Docling + its offline RapidOCR engine supplies word/cell boxes for scanned
    pages and photos (run on the exact PNG the reviewer sees, so coordinates
    line up 1:1);
  * OpenCV Laplacian variance (computed on content tiles) rejects blurry scans
    before any model call;
  * pikepdf inspects /Producer, /Creator, XMP CreatorTool and incremental
    updates for signs of editing.
All coordinates are normalised to [0..1] as [x1, y1, x2, y2] (top-left origin).
"""
from __future__ import annotations

import io
import logging
import os
import re
import tempfile
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import cv2
import pymupdf as fitz  # PyMuPDF
import numpy as np
import pikepdf
from PIL import ExifTags, Image, ImageOps

from ..config import get_settings

log = logging.getLogger("conforma.preflight")

SUSPICIOUS_TOOLS = {
    "photoshop": "Adobe Photoshop", "canva": "Canva", "gimp": "GIMP", "ilovepdf": "iLovePDF",
    "smallpdf": "Smallpdf", "sejda": "Sejda", "pdfescape": "PDFescape", "pdf24": "PDF24",
    "pdfcandy": "PDF Candy", "pdf candy": "PDF Candy", "pdffiller": "pdfFiller", "sodapdf": "Soda PDF",
    "soda pdf": "Soda PDF", "pdfelement": "PDFelement", "hipdf": "HiPDF", "dochub": "DocHub",
    "pdf-xchange editor": "PDF-XChange Editor", "phantompdf": "Foxit PhantomPDF",
    "foxit pdf editor": "Foxit PDF Editor", "inkscape": "Inkscape", "paint.net": "Paint.NET",
    "affinity": "Affinity", "pixlr": "Pixlr", "photopea": "Photopea", "pdfzorro": "PDFzorro",
    "online2pdf": "Online2PDF", "pdf2go": "PDF2Go", "sejda.com": "Sejda", "formswift": "FormSwift",
    "pdfsimpli": "PDFSimpli", "lightpdf": "LightPDF", "pdf expert": "PDF Expert",
}


class PreflightError(ValueError):
    pass


@dataclass
class RenderedPage:
    page: int
    png: bytes
    width: int
    height: int


@dataclass
class PreflightResult:
    pages: list[RenderedPage]
    words: list[dict[str, Any]] = field(default_factory=list)
    report: dict[str, Any] = field(default_factory=dict)

    @property
    def rejected(self) -> bool:
        return bool(self.report.get("rejected"))


# ---------------------------------------------------------------------------
# Rendering
# ---------------------------------------------------------------------------
def _png_bytes(img: Image.Image) -> bytes:
    out = io.BytesIO()
    img.save(out, format="PNG", optimize=False, compress_level=6)
    return out.getvalue()


def render_pdf(data: bytes, dpi: int, max_side: int) -> tuple[list[RenderedPage], fitz.Document]:
    try:
        doc = fitz.open(stream=data, filetype="pdf")
    except Exception as exc:  # noqa: BLE001
        raise PreflightError(f"unreadable PDF ({type(exc).__name__})") from None
    if doc.needs_pass:
        raise PreflightError("encrypted PDFs are not supported")
    if doc.page_count == 0:
        raise PreflightError("PDF has no pages")
    pages = []
    for i, page in enumerate(doc):
        zoom = dpi / 72.0
        w, h = page.rect.width * zoom, page.rect.height * zoom
        if max(w, h) > max_side:
            zoom *= max_side / max(w, h)
        pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=False, colorspace=fitz.csRGB)
        pages.append(RenderedPage(i + 1, pix.tobytes("png"), pix.width, pix.height))
    return pages, doc


def render_image(data: bytes, max_side: int) -> tuple[RenderedPage, dict[str, Any]]:
    try:
        with Image.open(io.BytesIO(data)) as im:
            exif_software = None
            try:
                exif = im.getexif()
                tag = next((k for k, v in ExifTags.TAGS.items() if v == "Software"), None)
                if tag and exif.get(tag):
                    exif_software = str(exif.get(tag))
            except Exception:  # noqa: BLE001 - EXIF is optional metadata
                exif_software = None
            img = ImageOps.exif_transpose(im).convert("RGB")
    except Exception as exc:  # noqa: BLE001
        raise PreflightError(f"unreadable image ({type(exc).__name__})") from None
    w, h = img.size
    scale = min(1.0, max_side / float(max(w, h)))
    if scale < 1.0:
        img = img.resize((int(w * scale), int(h * scale)), Image.LANCZOS)
    return RenderedPage(1, _png_bytes(img), img.width, img.height), {"exif_software": exif_software}


# ---------------------------------------------------------------------------
# Blur
# ---------------------------------------------------------------------------
def blur_score(png: bytes, tile: int = 96) -> float:
    """Laplacian variance over content tiles (blank paper is ignored).

    Returns the median variance of tiles that contain ink; sharp text scans are
    typically in the hundreds/thousands, defocused ones fall well below 60.
    """
    arr = cv2.imdecode(np.frombuffer(png, np.uint8), cv2.IMREAD_GRAYSCALE)
    if arr is None:
        return 0.0
    lap = cv2.Laplacian(arr, cv2.CV_64F)
    h, w = arr.shape
    variances = []
    for y in range(0, h - tile + 1, tile):
        for x in range(0, w - tile + 1, tile):
            if arr[y:y + tile, x:x + tile].std() < 12.0:
                continue
            variances.append(float(lap[y:y + tile, x:x + tile].var()))
    if len(variances) < 4:
        return float(lap.var())
    return float(np.median(variances))


# ---------------------------------------------------------------------------
# Tamper metadata
# ---------------------------------------------------------------------------
def _match_tools(*texts: str | None) -> list[str]:
    found: list[str] = []
    for t in texts:
        if not t:
            continue
        low = t.lower()
        for needle, label in SUSPICIOUS_TOOLS.items():
            if needle in low and label not in found:
                found.append(label)
    return found


def inspect_pdf_metadata(data: bytes) -> dict[str, Any]:
    meta: dict[str, Any] = {"producer": None, "creator": None, "creator_tool": None,
                            "incremental_updates": 0, "suspicious_tools": [], "warnings": []}
    try:
        with pikepdf.open(io.BytesIO(data)) as pdf:
            info = pdf.docinfo
            meta["producer"] = str(info.get("/Producer")) if info.get("/Producer") is not None else None
            meta["creator"] = str(info.get("/Creator")) if info.get("/Creator") is not None else None
            created = str(info.get("/CreationDate")) if info.get("/CreationDate") is not None else None
            modified = str(info.get("/ModDate")) if info.get("/ModDate") is not None else None
            try:
                xmp = pdf.open_metadata()
                meta["creator_tool"] = xmp.get("xmp:CreatorTool")
                xmp_producer = xmp.get("pdf:Producer")
            except Exception:  # noqa: BLE001 - malformed XMP is common
                xmp_producer = None
    except pikepdf.PasswordError:
        raise PreflightError("encrypted PDFs are not supported") from None
    except Exception:  # noqa: BLE001
        meta["warnings"].append("PDF structure could not be fully parsed")
        return meta

    meta["suspicious_tools"] = _match_tools(meta["producer"], meta["creator"], meta["creator_tool"], xmp_producer)
    for tool in meta["suspicious_tools"]:
        meta["warnings"].append(f"Created or modified with {tool}")
    eof_count = len(re.findall(rb"%%EOF", data))
    meta["incremental_updates"] = max(0, eof_count - 1)
    if meta["incremental_updates"]:
        meta["warnings"].append(f"File was modified after creation ({meta['incremental_updates']} incremental update(s))")
    if created and modified and created[:16] != modified[:16]:
        meta["warnings"].append("Modification date differs from creation date")
    return meta


# ---------------------------------------------------------------------------
# Word boxes
# ---------------------------------------------------------------------------
def native_words(doc: fitz.Document) -> list[dict[str, Any]]:
    """Per-page word boxes from the PDF text layer (normalised, reading order)."""
    out = []
    for i, page in enumerate(doc):
        rect = page.rect
        rot = page.rotation_matrix
        words = []
        chars = 0
        for x0, y0, x1, y1, text, *_ in page.get_text("words", sort=True):
            text = text.strip()
            if not text:
                continue
            r = fitz.Rect(x0, y0, x1, y1)
            if page.rotation:
                r = r * rot
            words.append({"t": text, "b": [
                round(max(0.0, r.x0 / rect.width), 5), round(max(0.0, r.y0 / rect.height), 5),
                round(min(1.0, r.x1 / rect.width), 5), round(min(1.0, r.y1 / rect.height), 5)]})
            chars += len(text)
        out.append({"page": i + 1, "source": "native", "chars": chars, "words": words})
    return out


_converter = None
_converter_lock = threading.Lock()


def _docling_models_ready(models_dir: Path) -> bool:
    """True when layout + RapidOCR weights were pre-fetched by scripts/setup_conda.sh."""
    if not models_dir.is_dir():
        return False
    has_layout = any(p.is_dir() and "layout" in p.name for p in models_dir.iterdir())
    has_ocr = (models_dir / "RapidOcr").is_dir() and any((models_dir / "RapidOcr").rglob("*.onnx"))
    return has_layout and has_ocr


def _docling_converter():
    global _converter
    with _converter_lock:
        if _converter is None:
            settings = get_settings()
            offline = _docling_models_ready(settings.docling_models_dir)
            if offline and settings.hf_hub_offline:
                # Weights are local: forbid any hub access from this process.
                os.environ["HF_HUB_OFFLINE"] = "1"
                os.environ["TRANSFORMERS_OFFLINE"] = "1"
            from docling.datamodel.base_models import InputFormat
            from docling.datamodel.pipeline_options import PdfPipelineOptions, RapidOcrOptions
            from docling.document_converter import DocumentConverter, ImageFormatOption

            opts = PdfPipelineOptions()
            if offline:
                opts.artifacts_path = settings.docling_models_dir
            opts.do_ocr = True
            opts.do_table_structure = False
            opts.ocr_options = RapidOcrOptions(lang=[settings.ocr_lang], force_full_page_ocr=True)
            _converter = DocumentConverter(
                allowed_formats=[InputFormat.IMAGE],
                format_options={InputFormat.IMAGE: ImageFormatOption(pipeline_options=opts)},
            )
        return _converter


def _split_cell(text: str, l: float, t: float, r: float, b: float) -> list[dict[str, Any]]:
    """Split an OCR line/cell into word boxes proportionally to character offsets."""
    tokens = [(m.group(0), m.start(), m.end()) for m in re.finditer(r"\S+", text)]
    if not tokens:
        return []
    n = max(len(text), 1)
    width = r - l
    return [{"t": tok, "b": [round(l + width * s / n, 5), round(t, 5), round(l + width * e / n, 5), round(b, 5)]}
            for tok, s, e in tokens]


def _cells_from_page(page: Any) -> list[tuple[str, Any]]:
    """Return (text, BoundingRectangle|BoundingBox) cells across docling versions."""
    parsed = getattr(page, "parsed_page", None)
    for attr in ("word_cells", "textline_cells"):
        cells = getattr(parsed, attr, None) if parsed is not None else None
        if cells:
            return [(c.text, getattr(c, "rect", None) or getattr(c, "bbox", None)) for c in cells]
    cells = getattr(page, "cells", None)
    if cells:
        return [(c.text, getattr(c, "rect", None) or getattr(c, "bbox", None)) for c in cells]
    return []


def _to_top_left_box(geom: Any, page_w: float, page_h: float) -> tuple[float, float, float, float] | None:
    if geom is None:
        return None
    if hasattr(geom, "to_bounding_box"):
        geom = geom.to_bounding_box()
    if hasattr(geom, "to_top_left_origin"):
        geom = geom.to_top_left_origin(page_height=page_h)
    l, t, r, b = geom.l, geom.t, geom.r, geom.b
    if t > b:
        t, b = b, t
    return l / page_w, t / page_h, r / page_w, b / page_h


def ocr_words(png: bytes, page_no: int) -> dict[str, Any]:
    """OCR one rendered page with Docling + RapidOCR (offline)."""
    converter = _docling_converter()
    with tempfile.TemporaryDirectory(prefix="conforma_ocr_") as tmp:
        path = Path(tmp) / f"page_{page_no}.png"
        path.write_bytes(png)
        result = converter.convert(path, raises_on_error=True)
        words: list[dict[str, Any]] = []
        if result.pages:
            page = result.pages[0]
            size = page.size
            for text, geom in _cells_from_page(page):
                box = _to_top_left_box(geom, size.width, size.height)
                if text and text.strip() and box:
                    words.extend(_split_cell(text.strip(), *box))
        if not words:
            # Fallback to document-level provenance (item granularity).
            doc = result.document
            for item, _level in doc.iterate_items():
                text = getattr(item, "text", None)
                for prov in getattr(item, "prov", []) or []:
                    pg = doc.pages.get(prov.page_no)
                    if not text or pg is None:
                        continue
                    box = _to_top_left_box(prov.bbox, pg.size.width, pg.size.height)
                    if box:
                        words.extend(_split_cell(text, *box))
    words.sort(key=lambda w: (round((w["b"][1] + w["b"][3]) / 2, 2), w["b"][0]))
    return {"page": page_no, "source": "ocr", "chars": sum(len(w["t"]) for w in words), "words": words}


# ---------------------------------------------------------------------------
# Orchestration
# ---------------------------------------------------------------------------
def run_preflight(data: bytes, content_type: str, *, existing: dict[str, Any] | None = None) -> PreflightResult:
    s = get_settings()
    report: dict[str, Any] = dict(existing or {})
    is_pdf = content_type == "application/pdf"
    doc = None
    if is_pdf:
        pages, doc = render_pdf(data, s.render_dpi, s.render_max_side)
        report["pdf_metadata"] = inspect_pdf_metadata(data)
        native = native_words(doc)
    else:
        page, img_meta = render_image(data, s.render_max_side)
        pages = [page]
        tools = _match_tools(img_meta.get("exif_software"))
        report["pdf_metadata"] = {"producer": None, "creator": img_meta.get("exif_software"),
                                  "suspicious_tools": tools,
                                  "warnings": [f"Image edited with {t}" for t in tools]}
        native = [{"page": 1, "source": "none", "chars": 0, "words": []}]
    report["page_count"] = len(pages)
    report["tamper_suspected"] = bool(report["pdf_metadata"].get("suspicious_tools"))

    # Which pages need OCR (scanned / photo)?
    scanned = [p.page for p in pages if native[p.page - 1]["chars"] < s.native_text_min_chars]

    # Blur gate: only meaningful for raster content (vector PDFs are sharp by construction).
    scores = {p.page: round(blur_score(p.png), 2) for p in pages}
    checked = {pg: scores[pg] for pg in scanned}
    min_checked = min(checked.values()) if checked else None
    report["blur"] = {"scores": scores, "checked_pages": scanned, "min_score": min_checked,
                      "threshold": s.blur_threshold,
                      "is_blurry": bool(min_checked is not None and min_checked < s.blur_threshold)}
    if report["blur"]["is_blurry"]:
        report["rejected"] = True
        report["reject_reason"] = (f"Image too blurry for reliable extraction (sharpness {min_checked:.1f} < "
                                   f"{s.blur_threshold:.0f}). Please rescan at higher quality.")
        if doc is not None:
            doc.close()
        return PreflightResult(pages=pages, words=[], report=report)

    words: list[dict[str, Any]] = []
    ocr_errors = []
    for p in pages:
        if p.page in scanned:
            try:
                words.append(ocr_words(p.png, p.page))
            except Exception as exc:  # noqa: BLE001 - OCR failure must not kill the run
                log.warning("ocr_failed page=%s error=%s", p.page, type(exc).__name__)
                ocr_errors.append(p.page)
                words.append({"page": p.page, "source": "ocr_failed", "chars": 0, "words": []})
        else:
            words.append(native[p.page - 1])
    if doc is not None:
        doc.close()
    sources = {w["source"] for w in words}
    report["text_layer"] = {
        "source": "native" if sources == {"native"} else "ocr" if sources <= {"ocr", "ocr_failed"} else "mixed",
        "pages": [{"page": w["page"], "source": w["source"], "chars": w["chars"], "words": len(w["words"])}
                  for w in words],
        "ocr_failed_pages": ocr_errors,
    }
    report["rejected"] = False
    report["reject_reason"] = None
    return PreflightResult(pages=pages, words=words, report=report)
