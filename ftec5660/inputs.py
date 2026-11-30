"""Strict claim and receipt input contracts."""
import csv
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
import json
from pathlib import Path
import re
import unicodedata


def norm(value):
    return " ".join(unicodedata.normalize("NFKC", value or "").casefold().split())


def string(value):
    return "" if value is None else str(value).strip()


def day(value):
    if isinstance(value, (date, datetime)):
        return value.strftime("%Y-%m-%d")
    return date.fromisoformat(string(value)).isoformat()


def amount(value):
    try:
        val = Decimal(string(value).upper().removeprefix("HK$").removeprefix("$").replace(",", ""))
        if val.is_finite() and 0 <= val < 10**8 and val == val.quantize(Decimal("0.01")):
            return format(val, ".2f")
    except InvalidOperation:
        pass
    raise ValueError(f"Invalid HKD amount: {value!r}")


@dataclass(frozen=True)
class Claim:
    id: str
    category: str
    date: str
    amount: str
    ref: str
    merchant: str


@dataclass(frozen=True)
class Document:
    ref: str
    merchant: str
    date: str
    number: str
    reading: dict
    source: str
    fingerprint: str = ""
    extraction: str = ""

    @property
    def key(self):
        if self.merchant and self.date and self.number:
            return (norm(self.merchant), self.date, norm(self.number))
        return None

    @property
    def total(self):
        return self.reading.get("total")

    @property
    def match_key(self):
        if self.merchant and self.date and self.total:
            return (norm(self.merchant), self.date, self.total)
        return None


def input_document(ref, data, source="", fingerprint="", extraction=""):
    reading = data.get("reading", {})
    total = reading.get("total")
    reading = dict(reading, total=amount(total) if total is not None else None)
    return Document(string(ref), string(data.get("merchant")),
                    day(data["date"]) if data.get("date") else "",
                    string(data.get("number")), reading, source, fingerprint, extraction)


def _sheet_rows(file):
    if file.suffix.lower() == ".csv":
        with file.open(encoding="utf-8-sig", newline="") as f:
            yield from csv.reader(f)
    elif file.suffix.lower() == ".xlsx":
        try:
            from openpyxl import load_workbook
        except ImportError as exc:
            raise ValueError("XLSX support needs openpyxl. CSV is supported with no package.") from exc
        workbook = load_workbook(file, read_only=True, data_only=True)
        try:
            yield from workbook.active.values
        finally:
            workbook.close()
    else:
        raise ValueError("Claim input must be .csv or .xlsx")


def read_claims(file):
    rows = _sheet_rows(Path(file))
    headers = [norm(string(col)) for col in next(rows, ())]
    required = {"claim_id", "category", "date", "amount"}
    if not required.issubset(headers) or len(set(headers) - {""}) != sum(bool(x) for x in headers):
        raise ValueError("Claim sheet needs distinct claim_id, category, date and amount columns.")
    claims = []
    seen = set()
    for index, row in enumerate(rows, 2):
        if not any(string(cell) for cell in row):
            continue
        data = dict(zip(headers, row))
        ident = string(data.get("claim_id"))
        category = string(data.get("category"))
        try:
            if not ident or not category or ident in seen:
                raise ValueError("claim_id must be unique and category is required")
            claim = Claim(ident, category, day(data.get("date")), amount(data.get("amount")),
                          string(data.get("receipt_ref")), string(data.get("merchant")))
        except (TypeError, ValueError) as exc:
            raise ValueError(f"Claim row {index}: {exc}") from exc
        seen.add(ident)
        claims.append(claim)
    if not claims:
        raise ValueError("Claim sheet contains no claim rows.")
    return claims


def read_policy(file):
    data = json.loads(Path(file).read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not data:
        raise ValueError("Policy must map category names to HKD caps.")
    caps = {norm(key): amount(val) for key, val in data.items()}
    if "" in caps or len(caps) != len(data):
        raise ValueError("Policy category names are empty or duplicated.")
    return caps


def read_json_receipts(file):
    path = Path(file)
    data = json.loads(path.read_text(encoding="utf-8"))
    return [input_document(row["ref"], row, source=path.name, extraction="supplied transcript")
            for row in data]


def check_month(value):
    if not re.fullmatch(r"\d{4}-(?:0[1-9]|1[012])", value):
        raise ValueError("Use YYYY-MM for the batch month.")
    return value
