"""Targeted Tesseract re-reads for receipt date and number.

This exploratory reader uses a fixed lower-page crop. It leaves uncertain fields
blank and retains the original OCR text as evidence for local review.
"""
from dataclasses import asdict
from datetime import date
from io import BytesIO
import os
from pathlib import Path
import re
import subprocess
from time import perf_counter

from PIL import Image, ImageFilter, ImageOps

from hk_receipt_ocr import (
    ALT_DATE, FieldEvidence, _normalize_line, _tesseract_lines,
    parse_hk_lines, scan_hk_pass,
)

ZONES = (
    ("lower-bilingual", 0.46, "eng+chi_tra", 6),
    ("footer-bilingual", 0.70, "eng+chi_tra", 6),
    ("footer-english", 0.70, "eng", 11),
)
FOOTER_PAIR = re.compile(
    r"(?<![\d/.,])(?P<number>\d{4,6})(?!\d)\s+"
    r"(?P<day>\d{2})\s*[-/]\s*(?P<month>\d{2})\s*[-/]\s*"
    r"(?P<year>\d{4}|\d{2})\s+"
    r"(?:[01]?\d|2[0-3]):[0-5]\d(?::[0-5]\d)?(?!\d)"
)
NON_RECEIPT = re.compile(r"(?:CARD|TERMINAL|REGISTER|DEVICE|AUTH)\s*(?:NO\.?|#|:)|"
                         r"(?:卡號|授權碼|終端號|機號)", re.I)


def _crop_bytes(path, start):
    with Image.open(path) as original:
        image = ImageOps.grayscale(ImageOps.exif_transpose(original))
    width, height = image.size
    image = image.crop((0, int(start * height), width, height))
    if width < 1600:
        image = image.resize((1600, round(image.height * 1600 / width)), Image.Resampling.LANCZOS)
    image = ImageOps.autocontrast(image, cutoff=2)
    image = image.filter(ImageFilter.UnsharpMask(radius=1, percent=150, threshold=3))
    out = BytesIO()
    image.save(out, format="PNG")
    return out.getvalue()


def _read_crop(path, fraction, language, mode, tessdata_dir, timeout):
    cmd = ["tesseract", "stdin", "stdout", "-l", language, "--psm", str(mode),
           "-c", "tessedit_create_tsv=1", "-c", "tessedit_create_txt=0"]
    if tessdata_dir is not None:
        cmd.extend(["--tessdata-dir", str(tessdata_dir)])
    result = subprocess.run(cmd, input=_crop_bytes(path, fraction), capture_output=True,
                            timeout=timeout, env=dict(os.environ, OMP_THREAD_LIMIT="1"), check=True)
    return _tesseract_lines(result.stdout.decode("utf-8"), regroup=mode == 11)


def _date_of_pair(match):
    day, month, year = match["day"], match["month"], match["year"]
    try:
        parsed = date(int(year) + (2000 if len(year) == 2 else 0), int(month), int(day))
    except ValueError:
        return None
    return parsed.isoformat() if 2000 <= parsed.year <= 2099 else None


def footer_evidence(lines, source, known_date=None):
    candidates = {field: list(values) for field, values in parse_hk_lines(lines, source).items()}
    if isinstance(lines, str):
        raw_lines = lines.splitlines()
    else:
        raw_lines = [line.text for line in lines]
    for raw in raw_lines:
        line = _normalize_line(raw)
        if ALT_DATE.search(line) or NON_RECEIPT.search(line):
            continue
        match = FOOTER_PAIR.search(line)
        if not match or not (sale_date := _date_of_pair(match)):
            continue
        same_sale = known_date is not None and sale_date == known_date
        label_mark = bool(re.search(r"[#:]\s*$", line[:match.start()]))
        if same_sale or (not known_date and label_mark):
            cue = "same-date footer row" if same_sale else "marked footer row with date and timestamp"
            candidates["number"].append(FieldEvidence(match["number"], raw, cue, 3, source))
            candidates["date"].append(FieldEvidence(sale_date, raw, cue, 3, source))
    return candidates


def _best(candidates, *, minimum_rank=3):
    candidates = [item for item in candidates if item.rank >= minimum_rank]
    if not candidates:
        return None
    top = max(item.rank for item in candidates)
    leading = {item.value for item in candidates if item.rank == top}
    return next(iter(leading)) if len(leading) == 1 else None


def scan_zone_ocr(path, *, tessdata_dir=None, previous=None, timeout=18):
    """Return fields, seconds, attempted reads, evidence, and unresolved issues.

    Providing an existing HKScan skips the initial OCR and measures extra runtime.
    The output fields are ISO date, the observed decimal total, and the printed
    receipt number. Each value is either a string or None. Evidence includes raw
    lines and should remain local when the source contains private information.
    """
    start = perf_counter()
    path = Path(path)
    initial = previous or scan_hk_pass(path, tessdata_dir=tessdata_dir, timeout=timeout)
    fields = {"date": initial.document.date or None, "total": initial.document.total,
              "receipt_number": initial.document.number or None}
    observations = {k: list(initial.evidence.get(cue, ())) for k, cue in
                    (("date", "date"), ("total", "total"), ("receipt_number", "number"))}
    attempts = list(initial.attempts)
    missing = {field: cue for field, cue in (("date", "date"), ("receipt_number", "number"))
               if fields[field] is None}
    for name, fraction, language, mode in ZONES:
        if all(_best(observations[field], minimum_rank=4) for field in missing):
            break
        crop = _read_crop(path, fraction, language, mode, tessdata_dir, timeout)
        attempts.append(name)
        patch = footer_evidence(crop, name, fields["date"])
        for field, cue in missing.items():
            observations[field].extend(patch[cue])
    for field in missing:
        fields[field] = _best(observations[field])
    return {"fields": fields, "seconds": perf_counter() - start, "attempts": attempts,
            "evidence": {k: [asdict(item) for item in v] for k, v in observations.items()},
            "issues": [f"{key}:unresolved" for key, value in fields.items() if value is None]}
