"""Local OCR for the example layout. Missing values stay missing."""
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import os
from pathlib import Path
import re
import shutil
import subprocess

from inputs import Document, day, input_document


IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".webp"}
MONEY = re.compile(r"(?:HK\$|\$)?\s*(\d[\d,]*\.\d{2})\b", re.I)
ITEM_LABEL = re.compile(r"^\s*ITEM\s+([0-9@]+)\s*:\s*(.+?)\s*$", re.I)
LABEL = re.compile(r"^\s*([A-Z][A-Z\s\d]+?)\s*:\s*(.+?)\s*$", re.I)


def read_text(text, repair_labels=True):
    fields = {}
    reading = {"items": []}
    slots = []
    for line in text.splitlines():
        item = ITEM_LABEL.match(line) if repair_labels else None
        if item:
            position, printed = item.groups()
            figure = MONEY.fullmatch(printed)
            slots.append((int(position.replace("@", "0")), figure[1] if figure else None))
            continue
        parsed = LABEL.match(line)
        if not parsed:
            continue
        label, value = parsed.groups()
        label = " ".join(label.upper().split())
        if label in {"MERCHANT", "RECEIPT NO"}:
            fields["merchant" if label == "MERCHANT" else "number"] = value
        elif label == "DATE":
            try:
                fields["date"] = day(value)
            except ValueError:
                pass
        else:
            figure = MONEY.fullmatch(value)
            if not figure:
                continue
            figure = figure[1]
            if label.startswith("ITEM "):
                reading["items"].append(figure)
            elif label in {"SUBTOTAL", "SERVICE", "TAX", "TOTAL"}:
                reading[label.lower()] = figure
    if slots:
        indices = [n for n, _ in slots]
        if indices == list(range(1, len(slots) + 1)) and all(v is not None for _, v in slots):
            reading["items"] = [v for _, v in slots]
        else:
            reading["item_coverage_incomplete"] = True
    # Absence of the printed service/tax line is known only for this documented layout.
    fields["reading"] = reading
    return fields


def scan(file, lang="eng", repair_labels=True):
    file = Path(file)
    fingerprint = sha256(file.read_bytes()).hexdigest()
    env = dict(os.environ, OMP_THREAD_LIMIT="1")
    last = None
    for mode in ("6", "11"):
        try:
            proc = subprocess.run(["tesseract", str(file), "stdout", "-l", lang, "--psm", mode],
                                  capture_output=True, text=True, timeout=12, env=env)
        except subprocess.TimeoutExpired:
            continue
        if proc.returncode != 0:
            continue
        last = input_document(file.stem, read_text(proc.stdout, repair_labels), file.name, fingerprint, f"OCR psm {mode}")
        if last.key and last.total:
            return last
    if last:
        return last
    return Document(file.stem, "", "", "", {}, file.name, fingerprint, "OCR unavailable")


def read_images(directory, lang="eng", workers=4, repair_labels=True):
    if not shutil.which("tesseract"):
        raise ValueError("Tesseract is required to read image inputs.")
    listing = subprocess.run(["tesseract", "--list-langs"], text=True, capture_output=True, check=True)
    installed = set(listing.stdout.splitlines()[1:])
    if not set(lang.split("+")).issubset(installed):
        raise ValueError(f"OCR language unavailable: {lang}")
    files = sorted(file for file in Path(directory).iterdir() if file.suffix.lower() in IMAGE_EXTENSIONS)
    if not files:
        raise ValueError("The receipt folder needs at least one supported image.")
    with ThreadPoolExecutor(max_workers=workers) as pool:
        return list(pool.map(lambda file: scan(file, lang, repair_labels), files))
