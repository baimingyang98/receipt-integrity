"""Paired real-receipt field evaluation; published results contain only aggregates."""
import argparse
from collections import Counter
from dataclasses import asdict
import json
from pathlib import Path
from time import perf_counter

from hk_intake import choose_provider, ocr_variants
from hk_routing import CORE, from_document, normal, route
from image_reader import scan


def scan_variants(image, tessdata_dir, provider):
    start = perf_counter()
    template_document = scan(image)
    template = from_document(template_document, "original template OCR")
    template.elapsed_seconds = perf_counter() - start

    first, adaptive, _ = ocr_variants(image, tessdata_dir)

    predictions = {"template": template, "hk_first": first, "hk_adaptive": adaptive}
    if provider is not None:
        predictions["routed_vlm"] = route(image, adaptive, provider)
    return predictions


def count_field(rows, name):
    out = Counter(present=0, absent=0, exact=0, wrong=0, missing=0, false_fill=0, blank=0)
    for labels, report in rows:
        expected = normal(name, labels.get(name))
        predicted = report.fields.get(name)
        if expected:
            out["present"] += 1
            out["exact" if predicted == expected else "wrong" if predicted else "missing"] += 1
        else:
            out["absent"] += 1
            out["false_fill" if predicted else "blank"] += 1
    return dict(out)


def count_workflow(rows, *, model=False):
    all_printed = 0
    complete_correct = 0
    proposals = 0
    proposals_exact = 0
    rejected = 0
    reviewed = 0
    for labels, report in rows:
        eligible = all(normal(field, labels.get(field)) for field in CORE)
        if eligible:
            all_printed += 1
            complete_correct += all(
                report.fields.get(field) == normal(field, labels.get(field)) for field in CORE
            )
        proposals += len(report.model_proposals)
        proposals_exact += sum(
            report.fields.get(field) == normal(field, labels.get(field)) for field in report.model_proposals
        )
        rejected += len(report.requested) - len(report.model_proposals)
        reviewed += report.requires_verification
    return {
        "photos": len(rows),
        "fields": {name: count_field(rows, name) for name in CORE},
        "eligible_all_core": all_printed,
        "correct_all_core": complete_correct,
        "manual_review": reviewed,
        "model_calls": sum(bool(report.requested) for _, report in rows),
        "model_failures": sum(bool(report.model_error) for _, report in rows),
        "model_proposals": proposals,
        "model_proposals_correct": proposals_exact,
        "model_fields_unresolved": rejected,
        "elapsed_seconds": round(sum(report.elapsed_seconds for _, report in rows
                                     if not model or report.requested), 2),
    }


def run_evaluation(images, labels, tessdata_dir, provider):
    pairs = {}
    for name, values in sorted(labels.items()):
        if Path(name).name != name:
            raise ValueError("Expected a receipt filename in the annotation.")
        pairs[name] = scan_variants(images / name, tessdata_dir, provider)
        print(f"Processed {values['split']} photo", flush=True)
    arms = next(iter(pairs.values())).keys()
    return {
        group: {
            arm: count_workflow([(labels[name], p[arm]) for name, p in pairs.items()
                                 if group == "all" or labels[name]["split"] == group],
                                model=arm == "routed_vlm")
            for arm in arms
        }
        for group in ("development", "holdout", "all")
    }, pairs


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--images", type=Path, required=True)
    p.add_argument("--gold", type=Path, required=True, help="Local annotation JSON with a records mapping")
    p.add_argument("--tessdata-dir", type=Path, help="Directory containing eng and chi_tra")
    p.add_argument("--provider", choices=("none", "local", "deepseek"), default="none",
                   help="Select local llama.cpp or opt in to sending these images to the DeepSeek API")
    p.add_argument("--endpoint", default="http://127.0.0.1:8767")
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--private-out", type=Path, help="Optional field values/evidence. Keep this output private.")
    args = p.parse_args()
    provider = choose_provider(args.provider, args.endpoint)
    labels = json.loads(args.gold.read_text(encoding="utf-8"))["records"]
    if not labels:
        p.error("The annotations contain no receipts.")
    result, predictions = run_evaluation(args.images, labels, args.tessdata_dir, provider)
    result["metadata"] = {"provider": args.provider, "private_predictions_published": False,
                          "timing": "OCR arms show total path time. Routed VLM shows additional model time only."}
    args.out.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    if args.private_out:
        private = {name: {arm: asdict(read) for arm, read in vals.items()} for name, vals in predictions.items()}
        args.private_out.write_text(json.dumps(private, indent=2, ensure_ascii=False)+"\n", encoding="utf-8")


if __name__ == "__main__":
    main()
