"""Run the course OCR assistant live on a timed pilot batch."""
import argparse
import csv
from pathlib import Path
import sys
from time import perf_counter


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--course", type=Path, required=True, help="Path to the repository's ftec5660 folder")
    p.add_argument("--batch", type=Path, required=True, help="Participant's A or B input directory")
    p.add_argument("--out", type=Path, required=True, help="Write the HTML report here")
    args = p.parse_args()
    if args.out.resolve().is_relative_to(args.batch.resolve()):
        p.error("Keep the evidence report outside the participant inputs.")
    sys.path.insert(0, str(args.course.resolve()))
    from audit import review
    from image_reader import read_images
    from inputs import norm, read_claims, read_policy
    from project import render_html

    started = perf_counter()
    with (args.batch / "prior_paid_register.csv").open(encoding="utf-8", newline="") as file:
        history = {
            (norm(row["merchant"]), row["date"], norm(row["receipt_number"])): f"prior entry {i}"
            for i, row in enumerate(csv.DictReader(file), start=1)
        }
    report = review(
        read_claims(args.batch / "claims.csv"),
        read_images(args.batch / "receipts"),
        read_policy(args.batch / "policy.json"),
        history,
        full=True,
    )
    report.update(month="2026-11", run_id=f"pilot-{args.batch.name}")
    args.out.write_text(render_html(report), encoding="utf-8")
    print(f"{perf_counter()-started:.3f} machine seconds; report {args.out}")


if __name__ == "__main__":
    main()
