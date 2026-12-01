"""Hong Kong receipt intake for the existing batch review CLI."""
from dataclasses import replace
from functools import partial
from hashlib import sha256
import os
from pathlib import Path
from subprocess import SubprocessError
from tempfile import TemporaryDirectory
from time import perf_counter

from PIL import Image, ImageOps

from deepseek_vision import read_vision
from hk_local_vlm import read_local
from hk_receipt_ocr import combine_scans, scan_hk_pass
from hk_routing import CORE, Intake, from_document, normal, route
from hk_zone_ocr import scan_zone_ocr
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


def zone_intake(image, tessdata_dir=None):
    first_scan = scan_hk_pass(image, tessdata_dir=tessdata_dir)
    read = scan_zone_ocr(image, tessdata_dir=tessdata_dir, previous=first_scan)
    return intake_from_zone_read(read), first_scan.document


def intake_from_zone_read(read):
    values = {key: normal(key, read["fields"].get(key)) for key in CORE}
    return Intake(values, {key: "bilingual OCR with footer re-read" for key in CORE if values[key]})


def save_bounded_view(image, path):
    image.thumbnail((2400, 2400), Image.Resampling.LANCZOS)
    image.save(path, "JPEG", quality=94)


def route_paid_total(image, intake, provider):
    """Request the final paid amount once if OCR has no usable total."""
    if intake.fields.get("total") is not None:
        return intake
    with TemporaryDirectory(prefix="receipt-full-") as workspace:
        normalized_image = Path(workspace) / "full.jpg"
        try:
            with Image.open(image) as original:
                save_bounded_view(ImageOps.exif_transpose(original).convert("RGB"), normalized_image)
        except OSError as exc:
            return replace(intake, model_error=type(exc).__name__)
        # A model value may be shown to the clerk even when a printed snippet is absent.
        # The audit always marks it as a proposal requiring human verification.
        return route(normalized_image, intake, provider, fields=("total",), require_snippet=False)


def read_hk_directory(directory, *, tessdata_dir=None, provider=None, strategy="missing-fields"):
    files = sorted(p for p in Path(directory).iterdir() if p.is_file() and p.suffix.lower() in IMAGE_EXTENSIONS)
    if not files:
        raise ValueError("The receipt folder needs at least one supported image.")
    documents = []
    for image in files:
        try:
            if strategy == "amount-fallback":
                intake, parsed = zone_intake(image, tessdata_dir)
            else:
                _, intake, parsed = ocr_variants(image, tessdata_dir)
        except (OSError, RuntimeError, SubprocessError) as exc:
            # Preserve a receipt reference when OCR fails. A configured vision pass can
            # still propose fields, and the existing review rules will show missing evidence.
            parsed = Document(image.stem, "", "", "", {}, image.name,
                              sha256(image.read_bytes()).hexdigest(), f"HK OCR failed ({type(exc).__name__})")
            intake = from_document(parsed)
        if provider is not None:
            if strategy == "amount-fallback":
                intake = route_paid_total(image, intake, provider)
            else:
                intake = route(image, intake, provider)
        proposals = {field: {"value": intake.fields[field], "snippet": intake.snippets[field]}
                     for field in intake.model_proposals}
        reading = dict(parsed.reading, total=intake.fields.get("total"))
        if proposals:
            reading["model_proposals"] = proposals
        if intake.model_error:
            reading["model_error"] = intake.model_error
        if strategy == "amount-fallback":
            reading["vision_requested_fields"] = list(intake.requested)
        documents.append(replace(parsed,
                                 date=intake.fields.get("date") or "",
                                 number=intake.fields.get("receipt_number") or "",
                                 reading=reading))
    return documents
