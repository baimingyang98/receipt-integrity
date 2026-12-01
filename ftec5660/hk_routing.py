"""Route unresolved receipt facts to a specialist. Keep proposed fields reviewable."""
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
import re
from time import perf_counter


CORE = ("date", "total", "receipt_number")
MONEY_TOKEN = re.compile(r"(?<![\d.])\d[\d,]*\.\d{2}(?!\d)")
DATE_TOKEN = re.compile(r"(?<!\d)(?:\d{4}[-/.]\d{1,2}[-/.]\d{1,2}|\d{1,2}[-/.]\d{1,2}[-/.]\d{2,4}|\d{4}\s*年\s*\d{1,2}\s*月\s*\d{1,2}\s*日)(?!\d)")
ID_TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9/-]*")


def normal(field_name, raw):
    if raw is None or isinstance(raw, bool):
        return None
    raw = str(raw).strip()
    if not raw or raw.lower() in {"null", "none", "unknown", "n/a"}:
        return None
    if field_name == "total":
        try:
            parsed = Decimal(raw.replace("HK$", "").replace("$", "").replace(",", "").strip())
            if parsed.is_finite() and 0 < parsed < 1_000_000 and parsed == parsed.quantize(Decimal("0.01")):
                return f"{parsed:.2f}"
        except InvalidOperation:
            return None
        return None
    if field_name == "date":
        cleaned = re.sub(r"\s|日", "", raw.replace("年", "-").replace("月", "-"))
        cleaned = cleaned.replace("/", "-").replace(".", "-")
        for format_string in ("%Y-%m-%d", "%d-%m-%Y", "%d-%m-%y"):
            try:
                value = datetime.strptime(cleaned, format_string).date()
            except ValueError:
                continue
            if date(2000, 1, 1) <= value <= date(2100, 1, 1):
                return value.isoformat()
        return None
    if not re.fullmatch(r"[A-Za-z0-9\s/_-]{2,38}", raw) or not any(c.isdigit() for c in raw):
        return None
    return re.sub(r"[\s/_-]", "", raw).upper()


def has_snippet(field_name, value, snippet):
    if not isinstance(snippet, str) or not snippet.strip() or len(snippet) > 160:
        return False
    token_pattern = {"date": DATE_TOKEN, "total": MONEY_TOKEN, "receipt_number": ID_TOKEN}[field_name]
    return value in {normal(field_name, token) for token in token_pattern.findall(snippet)}


@dataclass
class Intake:
    fields: dict
    source: dict = field(default_factory=dict)
    snippets: dict = field(default_factory=dict)
    requested: tuple = ()
    model_error: str | None = None
    model_proposals: tuple = ()
    elapsed_seconds: float = 0.0
    provider_metadata: dict = field(default_factory=dict)

    @property
    def missing(self):
        return tuple(name for name in CORE if not self.fields.get(name))

    @property
    def requires_verification(self):
        return bool(self.missing or self.model_proposals)


def from_document(document, source="ocr", snippets=None):
    raw = {"date": document.date, "total": document.total, "receipt_number": document.number}
    values = {name: normal(name, raw.get(name)) for name in CORE}
    return Intake(values, {name: source for name, value in values.items() if value},
                  snippets or {})


def route(path, intake, provider, *, fields=CORE, require_snippet=True):
    """Only read missing target fields. Provider proposals always require review."""
    started = perf_counter()
    missing = tuple(name for name in intake.missing if name in fields)
    if not missing:
        return intake
    result = Intake(dict(intake.fields), dict(intake.source), dict(intake.snippets), missing)
    try:
        reading = provider(Path(path), missing)
        if not isinstance(reading, dict):
            raise ValueError("Expected a receipt object.")
    except (RuntimeError, ValueError, OSError) as exc:
        result.model_error = type(exc).__name__
        result.elapsed_seconds = perf_counter() - started
        return result

    result.provider_metadata = {key: reading[key] for key in (
        "usage", "served_model", "system_fingerprint", "image_parts", "request_bytes"
    ) if key in reading}
    snippets = reading.get("evidence")
    snippets = snippets if isinstance(snippets, dict) else {}
    additions = []
    for name in missing:
        value = normal(name, reading.get(name))
        snippet = snippets.get(name)
        if value and (not require_snippet or has_snippet(name, value, snippet)):
            result.fields[name] = value
            result.source[name] = "model_proposed"
            result.snippets[name] = snippet if isinstance(snippet, str) else None
            additions.append(name)
    result.model_proposals = tuple(additions)
    result.elapsed_seconds = perf_counter() - started
    return result
