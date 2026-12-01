"""Paired HK receipt field experiments with optional hosted vision."""
from collections import Counter
import csv
from dataclasses import dataclass, field
import json
from math import comb, sqrt
from pathlib import Path, PurePosixPath
import re
from shutil import copyfile
from statistics import median
from time import perf_counter
import unicodedata
from zipfile import ZipFile

from PIL import Image, ImageDraw, ImageFont, ImageOps

from deepseek_vision import MODEL, VisionError, read_vision_images
from hk_intake import intake_from_zone_read, ocr_variants, route_paid_total, save_bounded_view
from hk_routing import CORE, has_snippet, normal
from hk_zone_ocr import scan_zone_ocr


STATUSES = ("visible", "cropped", "not_printed", "unreadable", "unscored")
SPLITS = ("development", "test")
PHOTO_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp"}
COLUMNS = ["photo", "receipt_group", "split", "merchant_group"] + [
    f"{key}_{suffix}" for key in CORE for suffix in ("status", "value")
]
BAD_ID = re.compile(r"terminal|\bTID\b|approval|auth(?:orization)?|trace|card|reference|"
                    r"終端|終端機|批准|授權|卡號|參考", re.I)
BAD_DATE = re.compile(r"top[ -]?up|last\s*(?:trans|add)|expiry|valid|增值|上一次|有效|到期", re.I)
BAD_TOTAL = re.compile(r"sub\s*total|balance|change|discount|saving|tender(?:ed)?|"
                       r"小計|結餘|找續|找零|折扣|增值", re.I)
POSITIVE_CUES = {
    "date": re.compile(r"date|purchase|receipt|transaction|日期|交易|收據|單據", re.I),
    "total": re.compile(r"total|amount.*(?:paid|due|deducted)|實付|實扣|合計|總計|總額|應付|扣除金額", re.I),
    "receipt_number": re.compile(r"\b(?:merchant\s+)?(?:receipt|ticket|bill)(?:\s*(?:no\.?|number|#|:)|\s+[A-Z]*\d)|"
                                 r"收[據据](?:編[號号]|[號号]|號碼)|單[據据]?(?:編[號号]|[號号]|號碼)", re.I),
}
NEGATIVE_CUES = {"date": BAD_DATE, "total": BAD_TOTAL, "receipt_number": BAD_ID}


@dataclass(frozen=True)
class Trial:
    photo: str
    receipt_group: str
    split: str
    merchant_group: str
    status: dict
    value: dict


@dataclass
class Prediction:
    values: dict
    evidence: dict = field(default_factory=dict)
    elapsed_seconds: float = 0.0
    requested: bool = False
    error: str | None = None
    usage: dict = field(default_factory=dict)
    image_parts: int = 0
    request_bytes: int = 0
    model: str | None = None
    fingerprint: str | None = None
    request_seconds: float | None = None
    provisional: bool = False

    @property
    def complete(self):
        return all(self.values.get(key) is not None for key in CORE)


def _private_name(value):
    path = PurePosixPath(value)
    return bool(value and path.as_posix() == value and not path.is_absolute()
                and ".." not in path.parts and "\\" not in value and ":" not in value)


def unpack_dataset(archive, destination):
    """Load a user-supplied manifest and flat photos without extracting arbitrary paths."""
    destination = Path(destination)
    destination.mkdir(parents=True, exist_ok=True)
    with ZipFile(archive) as bundle:
        members = [entry for entry in bundle.infolist() if not entry.is_dir()]
        if len(members) > 500 or sum(entry.file_size for entry in members) > 400 * 1024**2:
            raise ValueError("The ZIP is too large. Use a smaller batch.")
        seen = set()
        for entry in members:
            name = entry.filename
            if not _private_name(name) or name in seen:
                raise ValueError("Expected unique relative paths in the ZIP.")
            seen.add(name)
            if name != "manifest.csv" and not (
                len(PurePosixPath(name).parts) == 2 and name.startswith("images/")
                and PurePosixPath(name).suffix.lower() in PHOTO_EXTENSIONS
            ):
                raise ValueError("Use manifest.csv and images/<photo> at the ZIP root.")
            target = destination / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(bundle.read(entry))
    return destination


def read_manifest(root, split):
    if split not in SPLITS:
        raise ValueError(f"Choose a split from {SPLITS}.")
    root = Path(root)
    with (root / "manifest.csv").open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        if not set(COLUMNS).issubset(reader.fieldnames or []):
            raise ValueError("The manifest needs the columns in receipt_manifest_template.csv.")
        rows, seen_photos, group_split, test_groups = [], set(), {}, set()
        for index, row in enumerate(reader, start=2):
            try:
                photo, group, subset, merchant = [str(row[key] or "").strip() for key in COLUMNS[:4]]
                if (not _private_name(photo) or PurePosixPath(photo).name != photo
                        or PurePosixPath(photo).suffix.lower() not in PHOTO_EXTENSIONS
                        or not (root / "images" / photo).is_file() or photo in seen_photos):
                    raise ValueError("Use a unique image filename that exists in images/.")
                if not group or subset not in SPLITS:
                    raise ValueError("Supply a receipt group and development or test split.")
                if group in group_split and group_split[group] != subset:
                    raise ValueError("Keep all versions of a receipt in the same split.")
                if subset == "test" and group in test_groups:
                    raise ValueError("Use one image per physical receipt in the test split.")
                status, values = {}, {}
                for key in CORE:
                    state = (row[f"{key}_status"] or "").strip()
                    raw = (row[f"{key}_value"] or "").strip()
                    value = normal(key, raw) if raw else None
                    if state not in STATUSES or (state == "visible" and value is None) or (state != "visible" and raw):
                        raise ValueError(f"Invalid status/value for {key}. Visible fields need valid labels.")
                    if key == "date" and state == "visible" and raw != value:
                        raise ValueError("Write visible dates as YYYY-MM-DD.")
                    status[key], values[key] = state, value
            except (KeyError, ValueError) as exc:
                raise ValueError(f"Manifest row {index}. {exc}") from None
            seen_photos.add(photo)
            group_split[group] = subset
            if subset == "test":
                test_groups.add(group)
            if subset == split:
                rows.append(Trial(photo, group, subset, merchant, status, values))
    if not rows:
        raise ValueError(f"No receipts selected in the {split} split.")
    return rows


def write_manifest_template(path):
    with Path(path).open("w", newline="", encoding="utf-8-sig") as stream:
        csv.writer(stream, lineterminator="\n").writerow(COLUMNS)


def make_demo(root):
    """Generate illustrative slips with known visible and missing fields."""
    root = Path(root)
    (root / "images").mkdir(parents=True, exist_ok=True)
    try:
        font = ImageFont.truetype("DejaVuSansMono.ttf", 27)
        small = ImageFont.truetype("DejaVuSansMono.ttf", 20)
    except OSError:
        font, small = ImageFont.load_default(size=27), ImageFont.load_default(size=20)
    with (root / "manifest.csv").open("w", newline="", encoding="utf-8-sig") as stream:
        writer = csv.DictWriter(stream, fieldnames=COLUMNS, lineterminator="\n")
        writer.writeheader()
        for n in range(1, 7):
            image = Image.new("RGB", (800, 1420), "#f5f3ec")
            draw = ImageDraw.Draw(image)
            y = 80
            paid, day, number = f"{31+n}.50", f"2026-11-{10+n}", f"000{n}47"
            states = {"total": "visible", "date": "visible", "receipt_number": "visible"}
            lines = [
                (y, "SYNTHETIC EXPERIMENT RECEIPT", font),
                (y+65, "MERCHANT: EXAMPLE CAFE LTD", font),
                (y+170, "ITEM 01: 22.00", font),
                (y+230, "ITEM 02: 11.55", font),
                (y+305, "SUBTOTAL: 33.55", font),
                (y+390, f"AMOUNT PAID: HK${paid}", font),
                (y+505, "OCTOPUS LAST TOP-UP 23/10/26 19:10", small),
                (y+560, "CARD TERMINAL NO: 887501", small),
                (y+610, "BANK REFERENCE: 6712001", small),
            ]
            if n not in {4, 6}:
                lines.append((y+755, f"TRANSACTION DATE: {day} 16:40", font))
            else:
                states["date"] = "cropped" if n == 4 else "not_printed"
            if n not in {4, 5}:
                lines.append((y+820, f"RECEIPT NO: {number}", font))
            else:
                states["receipt_number"] = "cropped" if n == 4 else "not_printed"
            for position, text, style in lines:
                draw.text((65, position), text, font=style, fill="#191b1d")
            if n == 4:
                image = image.crop((0, 0, 800, 760))
            name = f"example-{n}.jpg"
            image.save(root / "images" / name, "JPEG", quality=92)
            row = {"photo": name, "receipt_group": f"receipt-{n}", "split": "test",
                   "merchant_group": "synthetic-example"}
            gold = {"total": paid, "date": day, "receipt_number": number}
            for key in CORE:
                row[f"{key}_status"] = states[key]
                row[f"{key}_value"] = gold[key] if states[key] == "visible" else ""
            writer.writerow(row)
    return root


def make_archival_totals(root, source):
    """Use the seven pre-existing public photos and their published amount labels."""
    root, source = Path(root), Path(source)
    (root / "images").mkdir(parents=True, exist_ok=True)
    records = json.loads((source / "ground_truth.json").read_text(encoding="utf-8"))["receipts"]
    with (root / "manifest.csv").open("w", newline="", encoding="utf-8-sig") as stream:
        writer = csv.DictWriter(stream, fieldnames=COLUMNS, lineterminator="\n")
        writer.writeheader()
        for index, (filename, labels) in enumerate(sorted(records.items()), 1):
            if PurePosixPath(filename).name != filename or not _private_name(filename):
                raise ValueError("Unexpected archived input name.")
            copyfile(source / filename, root / "images" / filename)
            writer.writerow({"photo": filename, "receipt_group": f"archive-{index}", "split": "development",
                             "merchant_group": "archival", "total_status": "visible",
                             "total_value": labels["amount_paid_after_rounding"], "date_status": "unscored",
                             "receipt_number_status": "unscored"})
    return root


def make_labeled_archival(root, source, manifest):
    """Use the repository photos with the separately supplied private labels."""
    root, source = Path(root), Path(source)
    (root / "images").mkdir(parents=True, exist_ok=True)
    archived = json.loads((source / "ground_truth.json").read_text(encoding="utf-8"))["receipts"]
    for filename in archived:
        if PurePosixPath(filename).name != filename or not _private_name(filename):
            raise ValueError("Unexpected archived input name.")
        copyfile(source / filename, root / "images" / filename)
    copyfile(manifest, root / "manifest.csv")
    return root


def annotate_archival(root, labeler):
    """Let the user supply date and identifier labels without uploading a dataset."""
    root = Path(root)
    manifest = root / "manifest.csv"
    with manifest.open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    for row in rows:
        missing = ("date", "receipt_number")
        for key in missing:
            status, value = labeler(root / "images" / row["photo"], key)
            if status not in STATUSES or (status == "visible" and normal(key, value) is None):
                raise ValueError(f"Invalid annotation for {key}.")
            row[f"{key}_status"] = status
            row[f"{key}_value"] = normal(key, value) if status == "visible" else ""
    with manifest.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=COLUMNS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    return root


def save_views(image_path, out_dir):
    """Two fixed overlapping zones cover the whole original, before consulting labels."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    with Image.open(image_path) as handle:
        image = ImageOps.exif_transpose(handle).convert("RGB")
        width, height = image.size
        views = (
            ("full.jpg", image),
            ("upper.jpg", image.crop((0, 0, width, max(1, round(height * 0.60))))),
            ("lower.jpg", image.crop((0, round(height * 0.40), width, height))),
        )
        for name, view in views:
            save_bounded_view(view, out_dir / name)
    return ((out_dir / "full.jpg",), (out_dir / "upper.jpg", out_dir / "lower.jpg"))


def cloud_prediction(paths, read_vision=read_vision_images):
    start = perf_counter()
    try:
        response = read_vision(paths, CORE)
    except VisionError as exc:
        reason = str(exc)
        if ("DEEPSEEK_API_KEY" in reason) or any(f"HTTP {n}." in reason for n in (401, 402, 403)):
            raise RuntimeError("DeepSeek key, access or balance blocked the experiment. Correct it before rerunning.") from None
        return Prediction({key: None for key in CORE}, elapsed_seconds=perf_counter()-start,
                          requested=True, error=reason, image_parts=len(paths))
    return Prediction(
        {key: normal(key, response.get(key)) for key in CORE}, evidence=response["evidence"],
        elapsed_seconds=perf_counter()-start, requested=True, usage=response["usage"],
        image_parts=response.get("image_parts", len(paths)), request_bytes=response.get("request_bytes", 0),
        model=response.get("served_model"), fingerprint=response.get("system_fingerprint"),
    )


def evidence_status(key, value, snippet):
    """Return a diagnostic code without exposing the evidence snippet."""
    if value is None:
        return "no_model_value"
    if not isinstance(snippet, str) or not snippet.strip():
        return "missing_snippet"
    text = unicodedata.normalize("NFKC", snippet)
    signed = key == "total" and re.search(
        r"[-−]\s*(?:HK\$|\$)?\s*\d[\d,]*\.\d{2}|\(\s*(?:HK\$|\$)?\s*\d", text
    )
    if signed or NEGATIVE_CUES[key].search(text):
        return "excluded_context"
    if not POSITIVE_CUES[key].search(text):
        return "label_not_recognized"
    if not has_snippet(key, value, text):
        return "value_not_in_snippet"
    return "supported"


def compare_evidence(primary, full, zones):
    """Record the value, evidence and OCR checks separately."""
    checks = {}
    for key in CORE:
        a, b = full.values.get(key), zones.values.get(key)
        checks[key] = {
            "value_agreement": "same_value" if a and a == b else "different_values" if a and b else "missing_value",
            "full_evidence": evidence_status(key, a, full.evidence.get(key)),
            "zone_evidence": evidence_status(key, b, zones.evidence.get(key)),
            "ocr": "agrees" if a and a == primary.values.get(key) else
                   "different_value" if primary.values.get(key) else "missing_value",
        }
    return checks


def agreement(primary, full, zones, *, require_ocr, require_evidence=True, checks=None):
    """Apply only the requested checks. Acceptance never authorizes payment."""
    checks = compare_evidence(primary, full, zones) if checks is None else checks
    values = {}
    for key, status in checks.items():
        matches = status["value_agreement"] == "same_value"
        evidence_ok = status["full_evidence"] == status["zone_evidence"] == "supported"
        ocr_ok = status["ocr"] == "agrees"
        values[key] = full.values.get(key) if (
            matches and (evidence_ok or not require_evidence) and (ocr_ok or not require_ocr)
        ) else None
    return Prediction(values)


def exact_complete(trial, prediction):
    return all(trial.status[key] == "visible" and prediction.values.get(key) == trial.value[key] for key in CORE)


def wilson(successes, n):
    if not n:
        return None
    z = 1.959963984540054
    rate = successes/n
    center = (rate+z*z/(2*n))/(1+z*z/n)
    half = z*sqrt((rate*(1-rate)+z*z/(4*n))/n)/(1+z*z/n)
    return [round(max(0,center-half),4), round(min(1,center+half),4)]


def summarize(rows, predictions):
    field_results = {}
    for key in CORE:
        c = Counter({k: 0 for k in ("visible", "exact", "wrong", "missed", "cropped", "not_printed",
                                     "unreadable", "unscored", "false_fill_cropped", "false_fill_not_printed",
                                     "fill_unreadable")})
        for row, pred in zip(rows, predictions):
            gold, out = row.value[key], pred.values.get(key)
            state = row.status[key]
            c[state] += 1
            if state == "visible":
                c["exact" if out == gold else "wrong" if out else "missed"] += 1
            elif out and state != "unscored":
                c["fill_unreadable" if state == "unreadable" else f"false_fill_{state}"] += 1
        field_results[key] = dict(c, exact_wilson95=wilson(c["exact"],c["visible"]))
    correct = sum(exact_complete(row, pred) for row, pred in zip(rows, predictions))
    populated = sum(pred.complete for pred in predictions)
    known_bad = sum(pred.complete and any(
        state in {"cropped", "not_printed"} or (state == "visible" and pred.values[key] != row.value[key])
        for key, state in row.status.items()
    ) for row, pred in zip(rows, predictions))
    evaluated = correct + known_bad
    times = [pred.request_seconds if pred.request_seconds is not None else pred.elapsed_seconds
             for pred in predictions if pred.requested]
    usage = Counter()
    for pred in predictions:
        usage.update(pred.usage)
    return {
        "fields": field_results, "photos": len(rows),
        "eligible_complete": sum(all(row.status[key] == "visible" for key in CORE) for row in rows),
        "correct_complete": correct, "populated_complete": populated,
        "evaluated_populated_complete": evaluated,
        "indeterminate_populated_complete": populated - evaluated,
        "wrong_complete": known_bad,
        "wrong_among_populated_complete": known_bad / evaluated if evaluated else None,
        "model_proposal_receipts": sum(p.provisional for p in predictions),
        "model_requests": len(times), "request_errors": sum(bool(p.requested and p.error) for p in predictions),
        "pre_request_errors": sum(bool(not p.requested and p.error) for p in predictions),
        "median_request_seconds": round(median(times), 2) if times else None,
        "median_local_seconds": round(median(p.elapsed_seconds for p in predictions), 2) if predictions and not times else None,
        "machine_elapsed_seconds": round(sum(p.elapsed_seconds for p in predictions), 2),
        "requested_view_count": sum(p.image_parts for p in predictions),
        "request_bytes_observed": sum(p.request_bytes for p in predictions),
        "requests_with_usage": sum(bool(p.usage) for p in predictions),
        "usage": dict(usage),
        "served_models": sorted({p.model for p in predictions if p.model}),
        "system_fingerprints": sorted({p.fingerprint for p in predictions if p.fingerprint}),
    }


def paired(rows, a, b):
    """Use exact two-sided McNemar on paired correctness outcomes."""
    def compare(pairs):
        x = sum(left and not right for left, right in pairs)
        y = sum(not left and right for left, right in pairs)
        discordant = x+y
        p = min(1.0, 2*sum(comb(discordant,k) for k in range(min(x,y)+1)) / 2**discordant)
        return {"n":len(pairs), "a_only_correct":x, "b_only_correct":y, "p_two_sided":p if discordant else None}

    results = {}
    for key in CORE:
        results[key] = compare([(x.values.get(key)==row.value[key], y.values.get(key)==row.value[key])
                                for row,x,y in zip(rows,a,b) if row.status[key]=="visible"])
    results["all_three"] = compare([(exact_complete(row,x), exact_complete(row,y))
                                     for row,x,y in zip(rows,a,b) if all(row.status[k]=="visible" for k in CORE)])
    return results


def run(root, rows, output_dir, *, tessdata_dir=None, hosted=False, hybrid=False,
        max_requests=24, zone_ocr=None, progress=print, read_vision=read_vision_images):
    root, output_dir = Path(root), Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    comparison_requests = 2 * len(rows) if hosted else 0
    if comparison_requests > max_requests:
        raise ValueError(f"The full and cropped comparison needs {comparison_requests} requests.")
    if hybrid and zone_ocr is None:
        zone_ocr = scan_zone_ocr
    methods = {"ocr": []}
    if zone_ocr is not None:
        methods["ocr_zones"] = []
    if hosted:
        methods.update(deepseek_full=[], deepseek_zones=[], vision_values=[], vision_agreement=[],
                       ocr_vision_agreement=[])
    if hybrid:
        methods["hybrid_paid_total"] = []

    diagnostics = {key: {name: Counter() for name in ("value_agreement", "full_evidence",
                                                      "zone_evidence", "ocr")} for key in CORE}
    errors = Counter()
    zone_reads = []
    from tempfile import TemporaryDirectory
    images = [root / "images" / row.photo for row in rows]
    for index, image in enumerate(images, 1):
        start = perf_counter()
        _, adaptive, _ = ocr_variants(image, tessdata_dir)
        methods["ocr"].append(Prediction(adaptive.fields, elapsed_seconds=perf_counter()-start))
        if zone_ocr is not None:
            start = perf_counter()
            zone = intake_from_zone_read(zone_ocr(image, tessdata_dir=tessdata_dir))
            zone_reads.append(zone)
            methods["ocr_zones"].append(Prediction(zone.fields, elapsed_seconds=perf_counter()-start))
        progress(f"Local OCR {index}/{len(rows)}")

    missing_totals = sum(zone.fields.get("total") is None for zone in zone_reads)
    planned_requests = comparison_requests + (missing_totals if hybrid else 0)
    if planned_requests > max_requests:
        raise ValueError(f"OCR found {missing_totals} unresolved totals. The selected methods need "
                         f"{planned_requests} requests under a cap of {max_requests}. No calls were made.")
    if hybrid:
        progress(f"Hybrid preflight: {missing_totals}/{len(rows)} totals need a vision request.")

    def one_image_provider(path, fields):
        return read_vision((path,), fields)

    for index, image in enumerate(images):
        primary = methods["ocr"][index]
        if hybrid:
            zone = zone_reads[index]
            local_seconds = methods["ocr_zones"][index].elapsed_seconds
            started = perf_counter()
            routed = route_paid_total(image, zone, one_image_provider)
            metadata = routed.provider_metadata
            methods["hybrid_paid_total"].append(Prediction(
                routed.fields, evidence=routed.snippets,
                elapsed_seconds=local_seconds+perf_counter()-started, requested=bool(routed.requested),
                error=routed.model_error, usage=metadata.get("usage", {}),
                image_parts=metadata.get("image_parts", int(bool(routed.requested))),
                request_bytes=metadata.get("request_bytes", 0), model=metadata.get("served_model"),
                fingerprint=metadata.get("system_fingerprint"), request_seconds=routed.elapsed_seconds,
                provisional=bool(routed.model_proposals),
            ))
            if routed.model_error:
                errors[routed.model_error] += 1
        if hosted:
            with TemporaryDirectory(prefix="receipt-views-") as work:
                full, zones = save_views(image, work)
                pred_full = cloud_prediction(full, read_vision)
                pred_zones = cloud_prediction(zones, read_vision)
            methods["deepseek_full"].append(pred_full)
            methods["deepseek_zones"].append(pred_zones)
            checks = compare_evidence(primary, pred_full, pred_zones)
            for key, status in checks.items():
                for step, result in status.items():
                    diagnostics[key][step][result] += 1
            methods["vision_values"].append(agreement(
                primary, pred_full, pred_zones, require_ocr=False, require_evidence=False, checks=checks
            ))
            methods["vision_agreement"].append(agreement(
                primary, pred_full, pred_zones, require_ocr=False, checks=checks
            ))
            methods["ocr_vision_agreement"].append(agreement(
                primary, pred_full, pred_zones, require_ocr=True, checks=checks
            ))
            errors.update(p.error for p in (pred_full,pred_zones) if p.error)
        if hosted or hybrid:
            progress(f"Vision phase {index+1}/{len(rows)}")
    report = {
        "split": rows[0].split,
        "configured_hosted_model": MODEL if hosted or hybrid else None,
        "hybrid_preflight": (
            {"photos": len(rows), "total_missing_after_ocr": missing_totals,
             "total_available_after_ocr": len(rows)-missing_totals}
            if zone_ocr is not None else None
        ),
        "planned_model_requests": planned_requests,
        "methods": {label: summarize(rows, value) for label,value in methods.items()},
        "paired_full_vs_zones": paired(rows, methods["deepseek_full"], methods["deepseek_zones"]) if hosted else None,
        "redacted_provider_errors": dict(errors),
        "agreement_diagnostics": diagnostics if hosted else None,
    }
    (output_dir / "summary.json").write_text(json.dumps(report, indent=2)+"\n", encoding="utf-8")
    with (output_dir / "outcomes.csv").open("w", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(["row", "method", "field", "status", "outcome"])
        for label, predictions in methods.items():
            for i,(row, pred) in enumerate(zip(rows,predictions), 1):
                for key in CORE:
                    value, status = pred.values.get(key), row.status[key]
                    if status == "visible":
                        outcome = "exact" if value == row.value[key] else "wrong" if value else "missed"
                    else:
                        outcome = "unscored" if status == "unscored" else "filled" if value else "blank"
                    writer.writerow([i,label,key,status,outcome])
    return report
