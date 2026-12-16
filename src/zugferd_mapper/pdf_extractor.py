from __future__ import annotations

import io
import re
from pathlib import Path
from typing import Literal

import pdfplumber
import pypdfium2 as pdfium
import pytesseract
from PIL import Image
from pydantic import BaseModel

from zugferd_mapper.system_tools import LOCAL_TESSDATA_DIR, bootstrap_external_tools


class ZoneExtractionResult(BaseModel):
    text: str
    method: Literal["pdf_text", "pdf_ocr"]
    page_index: int
    total_pages: int
    bbox: tuple[float, float, float, float] | None = None


def resolve_page_index(page_spec: Literal["first", "last"] | int | str, total_pages: int) -> int:
    if total_pages <= 0:
        raise ValueError("PDF has zero pages")
    if page_spec == "first":
        return 0
    if page_spec == "last":
        return total_pages - 1
    idx = int(page_spec)
    if idx < 0:
        resolved = total_pages + idx
    elif idx >= 1:
        resolved = idx - 1
    else:
        resolved = 0
    return max(0, min(total_pages - 1, resolved))


def _clamp_bbox(bbox: tuple[float, float, float, float]) -> tuple[float, float, float, float]:
    x0, y0, x1, y1 = bbox
    nx0, nx1 = sorted((max(0.0, min(1.0, float(x0))), max(0.0, min(1.0, float(x1)))))
    ny0, ny1 = sorted((max(0.0, min(1.0, float(y0))), max(0.0, min(1.0, float(y1)))))
    if nx1 - nx0 < 0.005:
        nx1 = min(1.0, nx0 + 0.01)
    if ny1 - ny0 < 0.005:
        ny1 = min(1.0, ny0 + 0.01)
    return (nx0, ny0, nx1, ny1)


def _needs_ocr_fallback(text: str) -> bool:
    stripped = text.strip()
    if not stripped:
        return True
    if "(cid:" in stripped:
        return True
    bad_chars = sum(1 for ch in stripped if ch == "\ufffd" or (ord(ch) < 32 and ch not in "\n\r\t"))
    if len(stripped) > 0 and (bad_chars / len(stripped)) > 0.08:
        return True
    # Check if there is at least one alphanumeric character
    if not re.search(r"[A-Za-z0-9ÄÖÜäöüß]", stripped):
        return True
    return False


class PdfPageExtractor:
    """Strictly offline first/last-page text + Tesseract OCR extractor with per-page caching."""

    def __init__(
        self,
        pdf_path: str | Path,
        *,
        default_ocr_mode: Literal["auto", "force_ocr", "text_only"] = "auto",
        ocr_lang: str = "deu+eng",
        dpi: int = 300,
    ):
        bootstrap_external_tools()
        self.pdf_path = Path(pdf_path)
        self.default_ocr_mode = default_ocr_mode
        self.ocr_lang = ocr_lang
        self.dpi = dpi
        self._rendered_pages: dict[tuple[int, int], Image.Image] = {}
        self._total_pages: int | None = None

    @property
    def total_pages(self) -> int:
        if self._total_pages is None:
            doc = pdfium.PdfDocument(str(self.pdf_path))
            try:
                self._total_pages = len(doc)
            finally:
                doc.close()
        return self._total_pages

    def _render_by_zero_index(self, page_idx: int, use_dpi: int) -> Image.Image:
        cache_key = (page_idx, use_dpi)
        if cache_key not in self._rendered_pages:
            doc = pdfium.PdfDocument(str(self.pdf_path))
            try:
                page = doc[page_idx]
                scale = use_dpi / 72.0
                bitmap = page.render(scale=scale)
                pil_image = bitmap.to_pil().convert("RGB")
                self._rendered_pages[cache_key] = pil_image
            finally:
                doc.close()
        return self._rendered_pages[cache_key]

    def render_page_image(self, page_spec: Literal["first", "last"] | int = "first", dpi: int | None = None) -> tuple[Image.Image, int]:
        use_dpi = dpi or self.dpi
        page_idx = resolve_page_index(page_spec, self.total_pages)
        return self._render_by_zero_index(page_idx, use_dpi), page_idx

    def render_page_png_bytes(
        self, page_spec: Literal["first", "last"] | int = "first", dpi: int = 150
    ) -> tuple[bytes, int, int, int, int]:
        """Render a single page to PNG bytes -> (png_bytes, width, height, page_index, total_pages)."""
        img, page_idx = self.render_page_image(page_spec, dpi=dpi)
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        return buf.getvalue(), img.width, img.height, page_idx, self.total_pages

    def extract_zone(
        self,
        *,
        page: Literal["first", "last"] | int = "first",
        bbox: tuple[float, float, float, float] | None = None,
        ocr_mode: Literal["inherit", "auto", "force_ocr", "text_only"] = "inherit",
    ) -> ZoneExtractionResult:
        mode = self.default_ocr_mode if ocr_mode == "inherit" else ocr_mode
        clamped = _clamp_bbox(bbox) if bbox is not None else None
        page_idx = resolve_page_index(page, self.total_pages)

        if mode != "force_ocr":
            text = self._extract_text_layer(page_idx, clamped)
            if mode == "text_only" or not _needs_ocr_fallback(text):
                return ZoneExtractionResult(
                    text=text.strip(),
                    method="pdf_text",
                    page_index=page_idx,
                    total_pages=self.total_pages,
                    bbox=clamped,
                )

        ocr_text = self._extract_tesseract_ocr(page_idx, clamped)
        return ZoneExtractionResult(
            text=ocr_text.strip(),
            method="pdf_ocr",
            page_index=page_idx,
            total_pages=self.total_pages,
            bbox=clamped,
        )

    def _extract_text_layer(
        self, page_idx: int, bbox: tuple[float, float, float, float] | None
    ) -> str:
        with pdfplumber.open(str(self.pdf_path)) as pdf:
            p = pdf.pages[page_idx]
            target = p
            if bbox is not None:
                px0, ptop, px1, pbot = [float(v) for v in p.bbox]
                pw, ph = px1 - px0, pbot - ptop
                crop_box = (
                    px0 + bbox[0] * pw,
                    ptop + bbox[1] * ph,
                    px0 + bbox[2] * pw,
                    ptop + bbox[3] * ph,
                )
                target = p.within_bbox(crop_box, strict=False)
            txt = target.extract_text(x_tolerance=2, y_tolerance=3) or ""
            return txt

    def _extract_tesseract_ocr(
        self, page_idx: int, bbox: tuple[float, float, float, float] | None
    ) -> str:
        img = self._render_by_zero_index(page_idx, self.dpi)
        target_img = img
        if bbox is not None:
            w, h = img.size
            px_box = (
                int(round(bbox[0] * w)),
                int(round(bbox[1] * h)),
                int(round(bbox[2] * w)),
                int(round(bbox[3] * h)),
            )
            target_img = img.crop(px_box)
        # PSM 6 works accurately on cropped invoice blocks / zones; PSM 3/4 on full pages
        psm = "6" if bbox is not None else "3"
        cfg = f"--oem 3 --psm {psm}"
        if (LOCAL_TESSDATA_DIR / "deu.traineddata").is_file():
            tess_posix = LOCAL_TESSDATA_DIR.resolve().as_posix()
            cfg = f'--tessdata-dir "{tess_posix}" {cfg}'
        return pytesseract.image_to_string(
            target_img,
            lang=self.ocr_lang,
            config=cfg,
        )


def apply_regex_capture(text: str, regex: str | None) -> str | None:
    if not text:
        return None
    if not regex:
        return text.strip() or None
    m = re.search(regex, text, flags=re.MULTILINE | re.IGNORECASE)
    if not m:
        return None
    if "value" in m.groupdict() and m.group("value") is not None:
        return m.group("value").strip() or None
    if m.groups():
        for g in m.groups():
            if g is not None and g.strip():
                return g.strip()
        return None
    return m.group(0).strip() or None
