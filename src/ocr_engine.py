import os
import shutil
from pathlib import Path

import numpy as np
import pytesseract
from PIL import Image, ImageOps


def _locate() -> str | None:
    found = shutil.which("tesseract")
    if found:
        return found
    for base in (os.getenv("TESSERACT_CMD"), r"C:\Program Files\Tesseract-OCR\tesseract.exe",
                 r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe"):
        if base and Path(base).exists():
            return base
    return None


def available() -> bool:
    path = _locate()
    if path:
        pytesseract.pytesseract.tesseract_cmd = path
    return path is not None


def skew_angle(image) -> float:
    """Rotation that makes text rows sharpest (projection profile), within ±4°."""
    small = ImageOps.invert(image.convert("L"))
    small.thumbnail((900, 900))
    ink = small.point(lambda p: 255 if p > 90 else 0)

    def score(angle):
        profile = np.asarray(ink.rotate(angle, resample=Image.NEAREST), dtype=np.float32).sum(axis=1)
        return float(np.sum(np.diff(profile) ** 2))

    best = max(np.arange(-4, 4.01, 0.25), key=score)
    return float(best) if score(best) > score(0) * 1.02 else 0.0


def remove_ruling(grey):
    """Erase long straight strokes (table borders), which Tesseract reads as stray characters."""
    pixels = np.array(grey)
    dark = pixels < 225

    def runs(mask, length):          # pixels belonging to a horizontal run of at least `length`
        total = np.cumsum(np.pad(mask.astype(np.int32), ((0, 0), (1, 0))), axis=1)
        full = (total[:, length:] - total[:, :-length]) == length
        marks = np.zeros((mask.shape[0], mask.shape[1] + 1), dtype=np.int32)
        marks[:, :full.shape[1]] += full
        marks[:, length:] -= full
        return np.cumsum(marks, axis=1)[:, :-1] > 0

    ruling = runs(dark, 150) | runs(dark.T, 110).T
    grown = ruling.copy()            # take the soft edge of each line with it
    for axis in (0, 1):
        for step in (-2, -1, 1, 2):
            grown |= np.roll(ruling, step, axis=axis)
    pixels[grown] = 255
    return Image.fromarray(pixels)


def ocr(image) -> tuple[str, float, float]:
    """Return (text in reading order, mean word confidence 0-100, correction angle)."""
    grey = ImageOps.autocontrast(image.convert("L"))
    angle = skew_angle(grey)
    if angle:
        grey = grey.rotate(angle, resample=Image.BICUBIC, fillcolor=255)
    grey = remove_ruling(grey)
    options = "--psm 6"      # one uniform block: keeps table rows on one line
    text = pytesseract.image_to_string(grey, config=options)
    data = pytesseract.image_to_data(grey, config=options, output_type=pytesseract.Output.DICT)
    scores = [float(c) for c, word in zip(data["conf"], data["text"]) if word.strip() and float(c) >= 0]
    return text, (sum(scores) / len(scores) if scores else 0.0), angle
