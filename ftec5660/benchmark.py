"""Reproduce the pre-specified course evaluation from synthetic claims and images."""
import argparse
from collections import Counter
import csv
from datetime import date, timedelta
from decimal import Decimal
import json
from math import sqrt
from pathlib import Path
import random
from time import perf_counter

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont, __version__ as pillow_version

from audit import review
from image_reader import read_images
from inputs import Claim, read_claims, read_json_receipts, read_policy
from project import connect, record, run


CAPS = {"meals": "150.00", "travel": "250.00", "supplies": "400.00"}
DATE = date(2026, 11, 1)
DIGITS = Decimal("0.01")
SEED = 5660
STRATA = [
    ("clean", 120), ("single_edit", 40), ("historical_duplicate", 20),
    ("batch_duplicate", 20), ("policy_limit", 20), ("claim_mismatch", 10),
    ("missing_receipt", 10), ("coordinated_edit", 8),
]


def bill(value):
    return str(Decimal(value).quantize(DIGITS))


def fixtures(seed=SEED):
    rng = random.Random(seed)
    records, original, history = [], {}, []
    idx = 0
    previous = None
    edit_fields = ["item", "total", "subtotal", "service"]
    for kind, size in STRATA:
        for n in range(size):
            idx += 1
            receipt_ref = f"R{idx:04d}"
            merchant = f"TEST SHOP {rng.randrange(20, 80)}"
            printed_date = (DATE + timedelta(rng.randrange(21))).isoformat()
            base = Decimal(rng.randrange(2500, 10201)) / 100
            items = [base, Decimal(rng.randrange(1050, 2901)) / 100]
            service = Decimal("8.00")
            category = "travel"
            field = ""
            if kind == "clean" and n < 12:
                # Matched metadata across 12 distinct, valid receipts.
                merchant, printed_date = "TEST MARKET", "2026-11-12"
                items, service = [Decimal("28.75"), Decimal("16.50")], Decimal("4.00")
            if kind == "policy_limit":
                category, service = "meals", Decimal(160 + n)
            if kind == "historical_duplicate":
                printed_date = "2026-10-18"
            subtotal = sum(items)
            total = subtotal + service
            receipt = {
                "ref": receipt_ref, "merchant": merchant, "date": printed_date,
                "number": f"RS-{9000 + idx}", "reading": {
                    "items": [bill(x) for x in items], "subtotal": bill(subtotal),
                    "service": bill(service), "total": bill(total),
                },
            }
            if kind == "batch_duplicate":
                if n % 2:
                    receipt = dict(previous, ref=receipt_ref)
                else:
                    previous = receipt
            if kind == "historical_duplicate":
                history.append(dict(receipt, ref=f"OCT{n+1:02d}"))
            if kind == "single_edit":
                field = edit_fields[n // 10]
                change = Decimal(rng.randrange(5, 25))
                if field == "item":
                    receipt["reading"]["items"][0] = bill(items[0] + change)
                else:
                    receipt["reading"][field] = bill(Decimal(receipt["reading"][field]) + change)
            if kind == "coordinated_edit":
                adjustment = Decimal("11.00")
                receipt["reading"].update(items=[bill(items[0] + adjustment), bill(items[1])],
                                          subtotal=bill(subtotal + adjustment), total=bill(total + adjustment))
            claimed = receipt["reading"]["total"]
            claim_date = receipt["date"]
            if kind == "claim_mismatch":
                if n < 5:
                    claimed = bill(Decimal(claimed) + 4)
                else:
                    claim_date = (date.fromisoformat(claim_date) + timedelta(days=2)).isoformat()
            claim = Claim(f"NOV{idx:04d}", category, claim_date, claimed, receipt_ref, receipt["merchant"])
            if kind != "missing_receipt":
                original[receipt_ref] = receipt
            records.append((claim, kind, field))
    rng.shuffle(records)
    return records, original, history


def receipt_card(doc, font_path):
    canvas = Image.new("RGB", (750, 485), "#f9f8f4")
    draw = ImageDraw.Draw(canvas)
    font = ImageFont.truetype(font_path, size=31)
    reading = doc["reading"]
    lines = [
        "SYNTHETIC RESEARCH SAMPLE",
        f"MERCHANT: {doc['merchant']}",
        f"DATE: {doc['date']}",
        f"RECEIPT NO: {doc['number']}",
        *[f"ITEM {i:02d}: {value}" for i, value in enumerate(reading["items"], 1)],
        f"SUBTOTAL: {reading['subtotal']}",
        f"SERVICE: {reading['service']}",
        f"TOTAL: {reading['total']}",
    ]
    for i, line in enumerate(lines):
        draw.text((34, 26 + i * 47), line, font=font, fill="#18222e")
    return canvas


def save_claims(file, claims):
    headers = ["claim_id", "category", "date", "amount", "receipt_ref", "merchant"]
    with file.open("w", encoding="utf-8", newline="") as out:
        writer = csv.writer(out, lineterminator="\n")
        writer.writerow(headers)
        for c in claims:
            writer.writerow((c.id, c.category, c.date, c.amount, c.ref, c.merchant))


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def fraction(k, n):
    if not n:
        return {"count": k, "n": n}
    p, z = k/n, 1.959963984540054
    center = (p + z*z/(2*n))/(1+z*z/n)
    half = z * sqrt((p*(1-p)+z*z/(4*n))/n)/(1+z*z/n)
    return {"count": k, "n": n, "pct": round(100*p, 1),
            "wilson95_pct": [round(100*max(0,center-half),1), round(100*min(1,center+half),1)]}


def summary(records, report):
    rows = {r["claim"]["id"]: r for r in report["claims"]}
    group = {}
    for claim, tag, _ in records:
        group.setdefault(tag, []).append(rows[claim.id])
    any_issue = lambda r: bool(r["issues"])
    rule = lambda r: any(issue["code"] == "arithmetic_mismatch" for issue in r["issues"])
    main = [r for tag, members in group.items() if tag != "coordinated_edit" for r in members]
    fields = {field: [rows[c.id] for c, tag, name in records if tag=="single_edit" and name==field]
              for field in ("item", "total", "subtotal", "service")}
    return {
        "flag_rate": {tag: fraction(sum(map(any_issue, r)),len(r)) for tag,r in group.items()},
        "arithmetic_specific_single_edit": fraction(sum(map(rule,group["single_edit"])), len(group["single_edit"])),
        "arithmetic_by_edited_field": {k: fraction(sum(map(rule,r)),len(r)) for k,r in fields.items()},
        "match_claims_routed_to_review": fraction(sum(map(any_issue,main)),len(main)),
        "clean_issue_reasons": dict(Counter(i["code"] for r in group["clean"] for i in r["issues"])),
        "unlinked_receipts": len(report["unlinked_receipts"]),
    }


def major_fields(doc):
    reading = doc.reading
    return (doc.merchant, doc.date, doc.number, doc.total, reading.get("items"), reading.get("subtotal"), reading.get("service"))


def run_benchmark(out, font, workers, seed, repair_labels):
    out.mkdir(parents=True, exist_ok=True)
    images = out / "images"
    stress_images = out / "stress_images"
    images.mkdir(exist_ok=True)
    stress_images.mkdir(exist_ok=True)
    records, docs, old = fixtures(seed)
    stress_ids = [c.id for tag in ("clean", "single_edit")
                  for c in [c for c,k,_ in records if k==tag][:12]]
    stress_refs = {c.ref for c,k,f in records if c.id in stress_ids}
    for ref, document in docs.items():
        image = receipt_card(document, font)
        image.save(images / f"{ref}.png")
        if ref in stress_refs:
            faded = ImageEnhance.Contrast(image).enhance(0.48)
            faded.resize((300,194), Image.Resampling.LANCZOS).filter(ImageFilter.GaussianBlur(1.0)).save(
                stress_images / f"{ref}.png")
    write_json(out / "policy.json", CAPS)
    save_claims(out / "claims.csv", [c for c, _, _ in records])
    write_json(out / "receipts.json", list(docs.values()))
    write_json(out / "historical_receipts.json", old)
    write_json(out / "labels.json", [{"claim":c.id,"kind":k,"field":f} for c,k,f in records])

    # Seed the paid register through the real clerk-facing entry point.
    caps = read_policy(out / "policy.json")
    old_docs = read_json_receipts(out / "historical_receipts.json")
    old_claims = [Claim(f"PAID-{i+1:04d}", "travel", d.date, d.total, d.ref, d.merchant)
                  for i,d in enumerate(old_docs)]
    db = connect(":memory:")
    oct_run = run(db,"2026-10",old_claims,old_docs,caps)
    for claim in old_claims:
        record(db, oct_run["run_id"], claim.id, "Fixture clerk", "reimbursed", "Synthetic prior paid entry.")
    history = {tuple(json.loads(k)): f"{claim} ({month})" for k,claim,month in
               db.execute("SELECT receipt_key, claim_id, month FROM paid")}
    claims = read_claims(out / "claims.csv")
    references = read_json_receipts(out / "receipts.json")

    t = perf_counter()
    extracted = read_images(images, workers=workers, repair_labels=repair_labels)
    ocr_seconds = perf_counter() - t
    results = {}
    reports = {}
    for source, documents in [("transcript", references), ("ocr", extracted)]:
        for method in ("baseline", "full"):
            t = perf_counter()
            report = review(claims, documents, caps, history, full=method=="full")
            results[f"{source}_{method}"] = summary(records,report)
            results[f"{source}_{method}"]["rules_seconds"] = round(perf_counter()-t,3)
            reports[f"{source}_{method}"] = report
    current = {d.ref: d for d in extracted}
    stress = {d.ref: d for d in read_images(stress_images, workers=workers, repair_labels=repair_labels)}
    exact = lambda d, r: major_fields(d[r.ref]) == major_fields(r)
    results["ocr_input"] = {
        "seed": seed, "repair_labels": repair_labels, "elapsed_seconds": round(ocr_seconds,3), "workers":workers, "pillow":pillow_version,
        "exact_core_field_sets": fraction(sum(exact(current,r) for r in references),len(references)),
        "used_fallback_psm": sum(d.extraction == "OCR psm 11" for d in extracted),
        "stress": {},
    }
    for name, pool in [("original", current), ("degraded", stress)]:
        group = [(c,k,f) for c,k,f in records if c.id in stress_ids]
        compared = [r for r in references if r.ref in stress_refs]
        report = review([c for c,_,_ in group], [pool[r.ref] for r in compared], caps)
        indexed = {row["claim"]["id"]: row for row in report["claims"]}
        results["ocr_input"]["stress"][name] = {
            "exact_core_field_sets": fraction(sum(exact(pool,r) for r in compared),len(compared)),
            "clean_routed_for_review": fraction(sum(bool(indexed[c.id]["issues"]) for c,k,_ in group if k=="clean"),12),
            "edited_routed_for_review": fraction(sum(bool(indexed[c.id]["issues"]) for c,k,_ in group if k=="single_edit"),12),
            "edited_arithmetic_detection": fraction(sum(any(
                i["code"]=="arithmetic_mismatch" for i in indexed[c.id]["issues"]
            ) for c,k,_ in group if k=="single_edit"),12),
        }
    # The benchmark and the normal workflow must route the same cases with the same history.
    verified = run(db,"2026-11",claims,extracted,caps)
    assert verified["claims"] == reports["ocr_full"]["claims"]
    db.close()
    write_json(out / "results.json", results)
    with (out / "outcomes.csv").open("w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f, lineterminator="\n")
        writer.writerow(["input", "claim_id", "label", "edited_field", "status", "signals"])
        labels = {c.id:(kind,field) for c,kind,field in records}
        for mode, report in reports.items():
            for row in report["claims"]:
                ident = row["claim"]["id"]
                writer.writerow([mode, ident, *labels[ident], row["status"],
                                 "|".join(i["code"] for i in row["issues"])])
    print(json.dumps(results,indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--font", default="DejaVuSansMono.ttf")
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--seed", type=int, default=SEED)
    parser.add_argument("--legacy-item-labels", action="store_true")
    args = parser.parse_args()
    run_benchmark(args.out, args.font, args.workers, args.seed, not args.legacy_item_labels)
