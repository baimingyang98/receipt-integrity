"""Prepare two matched synthetic expense-review batches using the existing benchmark generator."""
import argparse
from collections import Counter
import csv
from dataclasses import replace
import random
from pathlib import Path
import sys
from time import perf_counter


def save_rows(path, fields, rows):
    with path.open("w", encoding="utf-8", newline="") as file:
        writer = csv.writer(file, lineterminator="\n")
        writer.writerow(fields)
        writer.writerows(rows)


def build_batch(name, seed, output, font, prepare_preview):
    from audit import review
    from benchmark import CAPS, fixtures, receipt_card, save_claims, write_json
    from image_reader import read_images
    from inputs import input_document
    from project import render_html

    records, documents, historical = fixtures(seed)
    selected = []
    for tag, match_field, count in [
        ("clean", "", 9), ("single_edit", "item", 1), ("single_edit", "total", 1),
        ("historical_duplicate", "", 1), ("policy_limit", "", 1), ("missing_receipt", "", 1)
    ]:
        selected.extend(row for row in [x for x in records if x[1:] == (tag, match_field)][:count])
    mismatches = [x for x in records if x[1] == "claim_mismatch"]
    for mismatch_kind in ("date", "amount"):
        field = "date" if mismatch_kind == "date" else "total"
        compare = lambda claim: claim.date if mismatch_kind == "date" else claim.amount
        selected.append(next(row for row in mismatches if compare(row[0]) !=
                             (documents[row[0].ref][field] if field == "date" else
                              documents[row[0].ref]["reading"][field])))
    duplicates = [x for x in records if x[1] == "batch_duplicate"]
    number = documents[duplicates[0][0].ref]["number"]
    selected.extend(row for row in duplicates if documents[row[0].ref]["number"] == number)
    if len(selected) != 18:
        raise ValueError("Expected 18 matched claims per batch.")
    random.Random(seed).shuffle(selected)

    batch = output / "participants" / name
    images = batch / "receipts"
    images.mkdir(parents=True)
    claims = []
    gold = []
    for i, (claim, tag, _) in enumerate(selected, start=1):
        ident = f"{name}-{i:03d}"
        ref = f"{name}{i:03d}"
        claims.append(replace(claim, id=ident, ref=ref))
        gold.append([name, ident, "pass" if tag == "clean" else "hold", tag])
        if claim.ref in documents:
            document = documents[claim.ref]
            display = dict(document, number=f"{name}-{document['number']}")
            receipt_card(display, font).save(images / f"{ref}.png")
    save_claims(batch / "claims.csv", claims)
    write_json(batch / "policy.json", CAPS)
    (batch / "limits.txt").write_text(
        "Maximum HKD per claim: meals 150.00, travel 250.00, supplies 400.00.\n", encoding="utf-8")
    paid_prior = [dict(row, number=f"{name}-{row['number']}") for row in historical]
    save_rows(batch / "prior_paid_register.csv", ["merchant", "date", "receipt_number", "paid_amount_hkd"],
              [(x["merchant"], x["date"], x["number"], x["reading"]["total"]) for x in paid_prior])
    save_rows(batch / "decisions.csv", ["claim_id", "decision", "reason"],
              [(row.id, "", "") for row in claims])

    if prepare_preview:
        # Optional quality check. Keep outside folders used by the manual condition.
        preview = output / "organizer" / "preview"
        preview.mkdir(exist_ok=True)
        started = perf_counter()
        past = {input_document(x["ref"], x).key: x["ref"] for x in paid_prior}
        receipts = read_images(images)
        report = review(claims, receipts, CAPS, past, full=True)
        report.update({"month": "2026-11", "run_id": f"pilot-preview-{name}"})
        (preview / f"{name}.html").write_text(render_html(report), encoding="utf-8")
        (preview / f"{name}_machine_preview_seconds.txt").write_text(
            f"{perf_counter()-started:.3f}\n", encoding="utf-8")
    return gold


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--course", type=Path, required=True, help="Path to the repository's ftec5660 folder")
    p.add_argument("--out", type=Path, required=True, help="New folder for generated study material")
    p.add_argument("--font", default="DejaVuSansMono.ttf")
    p.add_argument("--preview", action="store_true", help="Run OCR to test the organizer's evidence preview")
    args = p.parse_args()
    out = args.out
    (out / "organizer").mkdir(parents=True)
    sys.path.insert(0, str(args.course.resolve()))
    gold = build_batch("A", 83311, out, args.font, args.preview)
    gold.extend(build_batch("B", 83312, out, args.font, args.preview))
    by_batch = [Counter(row[3] for row in gold if row[0] == batch) for batch in ("A", "B")]
    if by_batch[0] != by_batch[1]:
        raise ValueError("Study batches differ in issue frequencies.")
    save_rows(out / "organizer" / "gold.csv", ["batch", "claim_id", "expected", "issue"], gold)
    save_rows(out / "organizer" / "runs_template.csv",
              ["participant", "condition", "batch", "period", "elapsed_s", "active_s", "machine_s", "complete"], [])
    save_rows(out / "organizer" / "decisions_template.csv",
              ["participant", "condition", "batch", "claim_id", "decision", "reason"], [])
    print({batch: dict(issues) for batch, issues in zip(("A", "B"), by_batch)})


if __name__ == "__main__":
    main()
