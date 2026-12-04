"""
extraction.py — turn each knowledge document into plain text, the right way for its format.

    PDF with a text layer  -> PyMuPDF   (pypdf is NOT used: it corrupts Devanagari, see
                                          DATA_QUALITY.md K3: 0/12 vs 6/12 glossary hits)
    PDF without text layer -> Tesseract OCR on pages rendered at 300 DPI   (DATA_QUALITY.md K1)
    DOCX                   -> python-docx, walking paragraphs AND tables in document order so a
                              table stays under its heading                   (DATA_QUALITY.md K4)
    Markdown               -> UTF-8 text with the YAML front matter removed (metadata comes from
                              manifest.csv only)                              (DATA_QUALITY.md K5)

Headings are marked with "## " so the chunker can split on them.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from src import settings

# Tesseract language codes for the manifest's language codes.
TESSERACT_LANG = {"en": "eng", "hi": "hin", "mr": "mar", "te": "tel", "ta": "tam"}


@dataclass(frozen=True)
class ExtractedText:
    text: str
    method: str          # "pymupdf", "ocr", "python-docx" or "markdown"

    @property
    def chars(self) -> int:
        return len(self.text.strip())


# ---------------------------------------------------------------------------
# PDF
# ---------------------------------------------------------------------------

def extract_pdf_text(path: Path) -> str:
    import pymupdf

    with pymupdf.open(str(path)) as pdf:
        return "\n".join(page.get_text() for page in pdf)


def ocr_pdf(path: Path, language: str = "en", dpi: int = settings.OCR_DPI) -> str:
    """Render every page at `dpi` and OCR it with Tesseract.

    The scan has salt-and-pepper speckle. Converting to grayscale and applying a 3x3 median
    filter removes isolated dots before OCR; on KB-SCH-DRIP-2025 this turned garbled words
    ("cielo", "sepacanine") back into "circular", "Documents", etc. The key figures
    (45%, 35%, Rs 55,000) are read correctly with and without the filter.
    """
    import pymupdf
    import pytesseract
    from PIL import Image, ImageFilter

    cmd = settings.tesseract_cmd()
    if cmd:
        pytesseract.pytesseract.tesseract_cmd = cmd
    lang = TESSERACT_LANG.get(language, "eng")
    pages = []
    with pymupdf.open(str(path)) as pdf:
        for page in pdf:
            pix = page.get_pixmap(dpi=dpi)
            image = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
            image = image.convert("L").filter(ImageFilter.MedianFilter(3))
            pages.append(pytesseract.image_to_string(image, lang=lang))
    return "\n".join(pages)


# ---------------------------------------------------------------------------
# DOCX
# ---------------------------------------------------------------------------

def extract_docx_text(path: Path) -> str:
    """Paragraphs and tables in body order. Table rows become 'cell | cell | cell' lines."""
    import docx
    from docx.table import Table

    document = docx.Document(str(path))
    lines: list[str] = []
    for block in document.iter_inner_content():          # yields Paragraph and Table in order
        if isinstance(block, Table):
            for row in block.rows:
                lines.append(" | ".join(cell.text.strip() for cell in row.cells))
            continue
        content = block.text.strip()
        if not content:
            continue
        style = (block.style.name or "") if block.style is not None else ""
        lines.append(f"## {content}" if style.startswith(("Heading", "Title")) else content)
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Markdown
# ---------------------------------------------------------------------------

def extract_markdown_text(path: Path) -> str:
    raw = path.read_text(encoding="utf-8")
    return re.sub(r"\A---\n.*?\n---\n", "", raw, flags=re.S).strip()


# ---------------------------------------------------------------------------
# Dispatcher
# ---------------------------------------------------------------------------

def extract_document(path: Path, manifest_format: str, language: str = "en") -> ExtractedText:
    """Extract text using the method that suits the manifest format.

    A PDF is OCR'd when the manifest says scanned_pdf OR when it has no text layer at all,
    so a future scanned file is caught even if the manifest forgets to say so.
    """
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        if manifest_format != "scanned_pdf":
            text = extract_pdf_text(path)
            if text.strip():
                return ExtractedText(text, "pymupdf")
        return ExtractedText(ocr_pdf(path, language), "ocr")
    if suffix == ".docx":
        return ExtractedText(extract_docx_text(path), "python-docx")
    if suffix == ".md":
        return ExtractedText(extract_markdown_text(path), "markdown")
    raise ValueError(f"Unsupported document type: {path}")
