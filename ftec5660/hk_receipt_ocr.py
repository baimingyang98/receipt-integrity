"""Local bilingual OCR with evidence-gated parsing for Hong Kong receipts."""
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from hashlib import sha256
from io import BytesIO, StringIO
from pathlib import Path
import csv
import os
import re
import subprocess
import unicodedata

from PIL import Image, ImageFilter, ImageOps

from inputs import Document, input_document


FIELDS = ("merchant", "date", "number", "total")
LANGUAGE = "eng+chi_tra"
MONEY_RE = re.compile(r"(?<![\d.,])(?P<sign>[-−]?)\s*(?:HK\s*\$|HKD|\$)?\s*"
                      r"(?P<value>[0-9]+(?:,\s*[0-9]{3})*\s*[.,]\s*[0-9]{2})(?![\d.,])", re.I)
DATE_RE = re.compile(r"(?<!\d)(\d{2,4})\s*[-/.年]\s*(\d{1,2})\s*[-/.月]\s*(\d{1,4})(?!\d)")
ID_RE = re.compile(r"(?:(?:RECEIPT|TICKET|INVOICE|BILL)\s*(?:NO\.?|NUMBER|#|:)|"
                   r"(?:收[據据]|單[據据])\s*(?:編[號号]|號碼|[號号]|#|:))\s*[:#.]?\s*"
                   r"(?P<value>[A-Z0-9][A-Z0-9-]{2,24})(?![A-Z0-9-])", re.I)
DATE_CUE = re.compile(r"\b(?:DATE|TICKET|RECEIPT|TRANSACTION|PURCHASE)\b|日期|交易", re.I)
ALT_DATE = re.compile(r"TOP[ -]?UP|ADD\s*VALUE|LAST\s*ADD|LAST\s*TRANSACTION|"
                      r"EXPIR|VALID|PROMOTION|POINTS|上一次|增值|有效|到期|優惠", re.I)
BAD_TOTAL_CUE = re.compile(r"SUB\s*TOTAL|BALANCE|REMAINING|CHANGE|DISCOUNT|SAVING|TAX|QUANTITY|"
                           r"CARD\s*(?:NO\b|NUM)|ITEMS?|小計|結餘|餘額|找續|找零|折扣|優惠|"
                           r"上一次|增值|稅|卡號", re.I)
CUES = (
    (4, re.compile(r"\b(?:GRAND\s*TOTAL|AMOUNT\s*(?:DUE|PAID|DEDUCTED|CHARGED)|"
                   r"TOTAL\s*(?:DUE|AMOUNT|PAID)|NET\s*PAYABLE|(?:PURCHASE|SALES)\s*TOTAL)\b|"
                   r"總額|應付|實付|實收|實扣|消費金額|付款金額|扣除金額|交易金額", re.I)),
    (3, re.compile(r"^\s*(?:TOTAL|總計|合計)(?=\s|:|\$|\d|$)", re.I)),
    (2, re.compile(r"^\s*(?:OCTOPUS|八達通)(?=\s|:|\$|\d|$)", re.I)),
)
MERCHANT_LABEL = re.compile(r"^\s*(?:MERCHANT|STORE\s+NAME|BUSINESS\s+NAME|商戶(?:名稱)?|商店名稱)\s*[:：]\s*(.+)", re.I)
BUSINESS_SUFFIX = re.compile(r"(?:\b(?:LIMITED|LTD|CO\.|COMPANY|CAFE|CAFÉ|RESTAURANT)\b|有限公司|茶餐廳|食堂|超級市場)(?=\s|$|[.，,])", re.I)
BRANDS = {
    "PARKnSHOP": (r"PARK\s*(?:N|'N'|&|AND)\s*SHOP|百佳(?:超級市場)?|\bPNS\.(?:HK|COM)\b|\bPNS\s+WEBSITE\b",),
    "Wellcome": (r"\bWELLCOME\b|惠康(?:超級市場)?",),
    "7-Eleven": (r"\b7\s*[-—]?\s*ELEVEN\b",),
    "Circle K": (r"\bCIRCLE\s+K\b|OK便利店",),
    "Mannings": (r"\bMANNINGS\b|萬寧",),
    "Watsons": (r"\bWATSONS\b|屈臣氏",),
    "McDonald's": (r"\bMC\s*DONALD(?:'S|S)?\b|麥當勞",),
    "KFC": (r"\bKFC\b|肯德基",),
    "Starbucks": (r"\bSTARBUCKS\b|星巴克",),
}
BRAND_CUES = {name: re.compile("|".join(exprs), re.I) for name, exprs in BRANDS.items()}


@dataclass(frozen=True)
class OCRLine:
    text: str
    left: int = 0
    top: int = 0
    width: int = 0
    height: int = 0


@dataclass(frozen=True)
class FieldEvidence:
    value: str
    text: str
    cue: str
    rank: int
    source: str


@dataclass(frozen=True)
class HKScan:
    document: Document
    evidence: dict[str, tuple[FieldEvidence, ...]]
    ocr_lines: tuple[OCRLine, ...]
    attempts: tuple[str, ...]
    issues: tuple[str, ...]


def _normalize_line(value):
    value = unicodedata.normalize("NFKC", value)
    value = re.sub(r"(?<=[\u3400-\u9fff])\s+(?=[\u3400-\u9fff])", "", value)
    return " ".join(value.split())


def _amounts(line):
    return [(m, re.sub(r"\s+", "", m["value"]).replace(",", "") if "." in m["value"]
             else re.sub(r"\s+", "", m["value"]).replace(",", "."))
            for m in MONEY_RE.finditer(line) if not m["sign"]]


def _date_text(match):
    a, b, c = match.groups()
    first, second, third = map(int, (a, b, c))
    if len(a) == 4:
        values = (first, second, third)
    elif len(c) == 4 or len(c) == 2:
        values = (third if len(c) == 4 else 2000 + third, second, first)
    else:
        return None
    try:
        result = date(*values)
    except ValueError:
        return None
    return result.isoformat() if 2000 <= result.year <= 2099 else None


def parse_hk_lines(ocr_lines, source):
    """Return ranked, printed observations. Missing and conflicting fields are left blank."""
    if isinstance(ocr_lines, str):
        ocr_lines = tuple(OCRLine(line) for line in ocr_lines.splitlines())
    lines = [(line.text, _normalize_line(line.text)) for line in ocr_lines if line.text.strip()]
    evidence = defaultdict(list)
    for index, (raw, line) in enumerate(lines):
        match = MERCHANT_LABEL.search(line)
        if match and re.search(r"[A-Z\u3400-\u9fff]", match[1], re.I):
            evidence["merchant"].append(FieldEvidence(match[1], raw, "merchant label", 5, source))
        elif index < 8 and len(line) < 90 and BUSINESS_SUFFIX.search(line):
            evidence["merchant"].append(FieldEvidence(line, raw, "business name in header", 3, source))
        for name, pattern in BRAND_CUES.items():
            if brand := pattern.search(line):
                rank = 4 if index < 8 and "WEBSITE" not in line.upper() else 2
                evidence["merchant"].append(FieldEvidence(name, raw, brand[0], rank, source))
        if not ALT_DATE.search(line):
            for match in DATE_RE.finditer(line):
                value = _date_text(match)
                cue = DATE_CUE.search(line)
                timestamp = re.search(r"\d{1,2}:\d{2}", line[match.end():])
                if value and (cue or timestamp):
                    evidence["date"].append(FieldEvidence(value, raw, cue[0] if cue else "date with time",
                                                           4 if cue else 2, source))
        if match := ID_RE.search(line):
            if any(c.isdigit() for c in match["value"]):
                evidence["number"].append(FieldEvidence(match["value"].upper(), raw,
                                                         match[0][:match.start("value") - match.start()], 4, source))
        if BAD_TOTAL_CUE.search(line):
            continue
        for rank, pattern in CUES:
            match = pattern.search(line)
            if not match:
                continue
            candidates = [(m, value) for m, value in _amounts(line) if m.start() >= match.end()]
            if len(candidates) == 1:
                evidence["total"].append(FieldEvidence(candidates[0][1], raw, match[0], rank, source))
            elif not candidates and index + 1 < len(lines):
                follow, normalized = lines[index + 1]
                candidate = MONEY_RE.fullmatch(normalized)
                if candidate and not candidate["sign"] and (rank >= 3 or re.search(r"\$|HKD", normalized, re.I)):
                    values = _amounts(normalized)
                    if values:
                        evidence["total"].append(FieldEvidence(values[0][1], f"{raw} | {follow}", match[0], rank - 1, source))
            break
    return {field: tuple(evidence[field]) for field in FIELDS}


def _observed_field(values):
    if not values:
        return None, "missing"
    priority = max(v.rank for v in values)
    leading = {v.value for v in values if v.rank == priority}
    if len(leading) == 1:
        return leading.pop(), ""
    return None, "conflict"


def _tesseract_lines(tsv, *, regroup):
    grouped = defaultdict(list)
    for row in csv.DictReader(StringIO(tsv), delimiter="\t", quoting=csv.QUOTE_NONE):
        if row.get("level") != "5" or not (row.get("text") or "").strip():
            continue
        key = tuple(row[col] for col in ("page_num", "block_num", "par_num", "line_num"))
        box = tuple(int(row[col]) for col in ("left", "top", "width", "height"))
        grouped[key].append(OCRLine(row["text"], *box))
    assembled = []
    for elements in grouped.values():
        left = min(item.left for item in elements)
        top = min(item.top for item in elements)
        right = max(item.left + item.width for item in elements)
        bottom = max(item.top + item.height for item in elements)
        assembled.append(OCRLine(" ".join(item.text for item in elements), left, top, right - left, bottom - top))
    if not regroup:
        return tuple(assembled)
    rows = []
    for line in sorted(assembled, key=lambda line: (line.top + line.height / 2, line.left)):
        if rows:
            last = rows[-1]
            first = last[0]
            distance = abs(first.top + first.height / 2 - line.top - line.height / 2)
            same_row = distance <= 0.4 * min(first.height, line.height)
            separated = all(item.left + item.width <= line.left or line.left + line.width <= item.left for item in last)
            if same_row and separated:
                last.append(line)
                continue
        rows.append([line])
    return tuple(OCRLine(" ".join(line.text for line in sorted(row, key=lambda line: line.left))) for row in rows)


def _enhanced_image(path):
    with Image.open(path) as image:
        gray = ImageOps.grayscale(ImageOps.exif_transpose(image))
        gray = ImageOps.autocontrast(gray, cutoff=2)
        if gray.width < 1500:
            new_width = min(1500, 2 * gray.width)
            gray = gray.resize((new_width, round(gray.height * new_width / gray.width)), Image.Resampling.LANCZOS)
        gray = gray.filter(ImageFilter.UnsharpMask(radius=1, percent=155, threshold=3))
        buffer = BytesIO()
        gray.save(buffer, format="PNG")
        return buffer.getvalue()


def _ocr(path, *, variant, tessdata_dir, timeout):
    if variant not in {"bilingual", "enhanced"}:
        raise ValueError(f"Unsupported local OCR pass: {variant}")
    enhanced = variant == "enhanced"
    args = ["tesseract", "stdin" if enhanced else str(path), "stdout", "-l", LANGUAGE,
            "--psm", "11" if enhanced else "6"]
    if tessdata_dir is not None:
        args += ["--tessdata-dir", str(tessdata_dir)]
    args += ["-c", "tessedit_create_tsv=1", "-c", "tessedit_create_txt=0"]
    opts = {"input": _enhanced_image(path)} if enhanced else {}
    result = subprocess.run(args, **opts, capture_output=True, timeout=timeout,
                            env=dict(os.environ, OMP_THREAD_LIMIT="1"))
    if result.returncode:
        raise RuntimeError("Tesseract requires installed eng and chi_tra language files")
    return _tesseract_lines(result.stdout.decode("utf-8"), regroup=enhanced)


def _as_scan(path, evidence, lines, attempts):
    fields = {}
    issues = []
    for field in FIELDS:
        value, issue = _observed_field(evidence[field])
        if issue:
            issues.append(f"{field}:{issue}")
        else:
            fields[field] = value
    # A paid total may be known even when the individual printed charges are unreadable.
    # Do not manufacture item coverage or treat missing charges as zero.
    fields["reading"] = {"items": [], "total": fields.pop("total", None)}
    fingerprint = sha256(path.read_bytes()).hexdigest()
    document = input_document(path.stem, fields, path.name, fingerprint,
                              "local bilingual OCR: " + ", ".join(attempts))
    return HKScan(document, evidence, lines, attempts, tuple(issues))


def scan_hk_pass(file, *, variant="bilingual", tessdata_dir=None, timeout=18):
    path = Path(file)
    lines = _ocr(path, variant=variant, tessdata_dir=tessdata_dir, timeout=timeout)
    return _as_scan(path, parse_hk_lines(lines, variant), lines, (variant,))


def scan_hk(file, *, tessdata_dir=None, timeout=18, use_second=True):
    """Retry missing or ambiguous fields once with another local OCR pass."""
    path = Path(file)
    first = scan_hk_pass(path, tessdata_dir=tessdata_dir, timeout=timeout)
    if not use_second or not first.issues:
        return first
    second = scan_hk_pass(path, variant="enhanced", tessdata_dir=tessdata_dir, timeout=timeout)
    return combine_scans(path, first, second)


def combine_scans(file, first, second):
    """Combine the evidence of two OCR reads of the same original file."""
    if first.document.fingerprint != second.document.fingerprint:
        raise ValueError("Can only combine reads of the same original image")
    printed = {field: first.evidence[field] + second.evidence[field] for field in FIELDS}
    return _as_scan(Path(file), printed, first.ocr_lines + second.ocr_lines,
                    first.attempts + second.attempts)
