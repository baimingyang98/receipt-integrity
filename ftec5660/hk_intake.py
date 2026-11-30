"""Hong Kong receipt intake for the existing batch review CLI."""
from dataclasses import replace
from functools import partial
from hashlib import sha256
import os
from pathlib import Path
from subprocess import SubprocessError
from time import perf_counter

from deepseek_vision import read_vision
from hk_local_vlm import read_local
from hk_receipt_ocr import combine_scans, scan_hk_pass
from hk_routing import from_document, route
from inputs import Document
from image_reader import IMAGE_EXTENSIONS


def choose_provider(name, endpoint="http://127.0.0.1:8767"):
    if name == "deepseek" and not os.environ.get("DEEPSEEK_API_KEY"):
        raise ValueError("Configure DEEPSEEK_API_KEY in the local environment for hosted vision.")
    return {
        "none": None,
        "local": partial(read_local, endpoint=endpoint),
        "deepseek": read_vision,
    }[name]


def ocr_variants(image, tessdata_dir=None):
    start = perf_counter()
    first_scan = scan_hk_pass(image, tessdata_dir=tessdata_dir)
    first = from_document(first_scan.document, "bilingual OCR")
    first.elapsed_seconds = perf_counter() - start
    if not first.missing:
        return first, first, first_scan.document
    try:
        second_scan = scan_hk_pass(image, variant="enhanced", tessdata_dir=tessdata_dir)
    except (OSError, RuntimeError, SubprocessError):
        preserved = replace(first, elapsed_seconds=perf_counter() - start)
        return first, preserved, first_scan.document
    adaptive_scan = combine_scans(image, first_scan, second_scan)
    adaptive = from_document(adaptive_scan.document, "adaptive OCR")
    adaptive.elapsed_seconds = perf_counter() - start
    return first, adaptive, adaptive_scan.document


def read_hk_directory(directory, *, tessdata_dir=None, provider=None):
    files = sorted(p for p in Path(directory).iterdir() if p.is_file() and p.suffix.lower() in IMAGE_EXTENSIONS)
    if not files:
        raise ValueError("The receipt folder needs at least one supported image.")
    documents = []
    for image in files:
        try:
            _, intake, parsed = ocr_variants(image, tessdata_dir)
        except (OSError, RuntimeError, SubprocessError) as exc:
            # Preserve a receipt reference when OCR fails. A configured vision pass can
            # still propose fields, and the existing review rules will show missing evidence.
            parsed = Document(image.stem, "", "", "", {}, image.name,
                              sha256(image.read_bytes()).hexdigest(), f"HK OCR failed ({type(exc).__name__})")
            intake = from_document(parsed)
        if provider is not None:
            intake = route(image, intake, provider)
        proposals = {field: {"value": intake.fields[field], "snippet": intake.snippets[field]}
                     for field in intake.model_proposals}
        reading = dict(parsed.reading, total=intake.fields.get("total"))
        if proposals:
            reading["model_proposals"] = proposals
        if intake.model_error:
            reading["model_error"] = intake.model_error
        documents.append(replace(parsed,
                                 date=intake.fields.get("date") or "",
                                 number=intake.fields.get("receipt_number") or "",
                                 reading=reading))
    return documents
