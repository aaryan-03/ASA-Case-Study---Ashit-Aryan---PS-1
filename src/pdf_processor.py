"""PDF to text with PyMuPDF. OCR runs only for pages that have no usable text layer."""
from dataclasses import dataclass, field

import pymupdf
from PIL import Image

from src import ocr_engine
from src.config import MAX_PAGES


@dataclass
class Document:
    text: str
    pages: int
    method: str                        # "text", "ocr", "mixed" or "none"
    ocr_confidence: float | None       # lowest page mean, 0-100
    page_texts: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


class UnreadableDocument(Exception):
    pass


def _lines(page) -> str:
    """Rebuild visual rows, so a table row stays on one line."""
    rows: list[list] = []
    for word in sorted(page.get_text("words"), key=lambda w: ((w[1] + w[3]) / 2, w[0])):
        centre = (word[1] + word[3]) / 2
        if rows and abs(centre - rows[-1][0]) <= (word[3] - word[1]) * 0.45:
            rows[-1][1].append(word)
        else:
            rows.append([centre, [word]])
    return "\n".join(" ".join(w[4] for w in sorted(row, key=lambda w: w[0])) for _, row in rows)


def render_page(path, index: int, dpi: int = 300) -> Image.Image:
    with pymupdf.open(path) as pdf:
        pix = pdf[index].get_pixmap(dpi=dpi, colorspace=pymupdf.csRGB, alpha=False)
    return Image.frombytes("RGB", (pix.width, pix.height), pix.samples)


def read(path) -> Document:
    try:
        with pymupdf.open(path) as pdf:
            if not pdf.is_pdf or pdf.needs_pass:
                raise UnreadableDocument("The file is not a PDF, or it is password protected.")
            if not 0 < pdf.page_count <= MAX_PAGES:
                raise UnreadableDocument(f"The PDF must have between 1 and {MAX_PAGES} pages.")
            native = [_lines(page) for page in pdf]
    except UnreadableDocument:
        raise
    except Exception as exc:
        raise UnreadableDocument(f"Not a readable PDF ({type(exc).__name__}).") from exc

    texts, confidences, notes, ocr_pages = [], [], [], 0
    for index, text in enumerate(native):
        if len(text.strip()) >= 40:
            texts.append(text)
            continue
        if not ocr_engine.available():
            texts.append(text)
            notes.append(f"Page {index + 1} is an image and Tesseract OCR is not installed.")
            continue
        ocr_text, confidence, angle = ocr_engine.ocr(render_page(path, index, dpi=200))
        texts.append(ocr_text)
        confidences.append(confidence)
        ocr_pages += 1
        if angle:
            notes.append(f"Page {index + 1} straightened by {abs(angle):.2f}°.")

    method = "text" if not ocr_pages else ("ocr" if ocr_pages == len(native) else "mixed")
    return Document("\n".join(texts), len(native), method,
                    min(confidences) if confidences else None, texts, notes)
