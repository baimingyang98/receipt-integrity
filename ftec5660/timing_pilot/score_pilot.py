"""Score paired elapsed times and adjudication accuracy from completed pilot records."""
import argparse
from collections import Counter, defaultdict
import csv
import json
import math
from pathlib import Path
from statistics import median


def rows(path):
    with path.open(encoding="utf-8-sig", newline="") as file:
        return list(csv.DictReader(file))


def index(items, fields):
    result = {}
    for row in items:
        key = tuple(row[field].strip() for field in fields)
        if not all(key) or key in result:
            raise ValueError(f"Empty or duplicate row key {key}")
        result[key] = row
    return result


def seconds(raw):
    value = float(raw)
    if not math.isfinite(value) or value <= 0:
        raise ValueError("Every elapsed_s must be a finite positive number.")
    return value


def score(gold, runs, decisions):
    answers = defaultdict(dict)
    for (batch, claim), row in index(gold, ("batch", "claim_id")).items():
        answers[batch][claim] = row["expected"].strip().lower()
    keys = ("participant", "condition", "batch")
    logged = index(runs, keys)
    response = index(decisions, keys + ("claim_id",))
    if not logged:
        return {"status": "Awaiting human trial data.", "complete_pairs": 0, "human_times": None}
    if any(key[:3] not in logged or key[3] not in answers.get(key[2], {}) for key in response):
        raise ValueError("Decision row has no applicable run or claim.")
    results = defaultdict(dict)
    by_arm = defaultdict(Counter)
    for (pid, mode, batch), run in logged.items():
        if mode not in ("manual", "assisted") or batch not in answers or mode in results[pid]:
            raise ValueError("Use one manual and one assisted run per participant, with known batches.")
        counts = Counter()
        for claim, expected in answers[batch].items():
            actual = response.get((pid, mode, batch, claim), {}).get("decision", "").strip().lower()
            counts["claims"] += 1
            counts["needed_hold"] += expected == "hold"
            counts["needed_pass"] += expected == "pass"
            counts["final_passes"] += actual == "pass"
            counts["missed_hold"] += expected == "hold" and actual == "pass"
            counts["false_hold"] += expected == "pass" and actual == "hold"
            counts["unanswered"] += actual not in ("pass", "hold")
            counts["correct"] += actual == expected
        completed = run["complete"].strip().lower() == "yes" and counts["unanswered"] == 0
        elapsed = seconds(run["elapsed_s"])
        optional = {key: seconds(run[key]) if run.get(key, "").strip() else None
                    for key in ("active_s", "machine_s")}
        if optional["active_s"] is not None and optional["active_s"] > elapsed:
            raise ValueError("Active time cannot exceed elapsed time.")
        period = int(run["period"])
        if period not in (1, 2):
            raise ValueError("Use period 1 or 2.")
        results[pid][mode] = {"batch": batch, "period": period, "elapsed_s": elapsed, "complete": completed,
                              **optional, **counts}
        by_arm[mode].update(counts)
        by_arm[mode]["runs"] += 1
        by_arm[mode]["complete_runs"] += completed
    paired = []
    for pid, arm in sorted(results.items()):
        if len(arm) != 2:
            continue
        manual, assisted = arm["manual"], arm["assisted"]
        if manual["batch"] == assisted["batch"] or manual["period"] == assisted["period"]:
            raise ValueError("Paired runs need different batches and periods.")
        if not manual["complete"] or not assisted["complete"]:
            continue
        paired.append({
            "participant": pid,
            "manual_s": manual["elapsed_s"], "assisted_s": assisted["elapsed_s"],
            "seconds_saved": manual["elapsed_s"] - assisted["elapsed_s"],
            "percent_saved": round(100*(1 - assisted["elapsed_s"]/manual["elapsed_s"]), 2),
            "correct_change": assisted["correct"] - manual["correct"],
            "missed_hold_change": assisted["missed_hold"] - manual["missed_hold"],
        })
    active_saved = [
        results[row["participant"]]["manual"]["active_s"] - results[row["participant"]]["assisted"]["active_s"]
        for row in paired
        if all(results[row["participant"]][mode]["active_s"] is not None for mode in ("manual", "assisted"))
    ]
    return {
        "complete_pairs": len(paired),
        "pairs_with_active_time": len(active_saved),
        "median_paired_active_seconds_saved": median(active_saved) if active_saved else None,
        "median_paired_seconds_saved": median(x["seconds_saved"] for x in paired) if paired else None,
        "median_paired_percent_saved": median(x["percent_saved"] for x in paired) if paired else None,
        "all_runs_quality": by_arm, "paired_results": paired, "run_details": results,
    }


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--gold", type=Path, required=True)
    p.add_argument("--runs", type=Path, required=True)
    p.add_argument("--decisions", type=Path, required=True)
    a = p.parse_args()
    print(json.dumps(score(rows(a.gold), rows(a.runs), rows(a.decisions)), indent=2))
