"""Run, inspect and record human dispositions for an expense batch."""
import argparse
from datetime import datetime, timezone
from html import escape
import json
from pathlib import Path
import sqlite3
import sys
from uuid import uuid4

from audit import review
from image_reader import read_images
from inputs import check_month, read_claims, read_json_receipts, read_policy


SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
  id TEXT PRIMARY KEY, month TEXT NOT NULL, created TEXT NOT NULL, report TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS dispositions (
  run_id TEXT NOT NULL REFERENCES runs(id), claim_id TEXT NOT NULL, created TEXT NOT NULL,
  reviewer TEXT NOT NULL, outcome TEXT NOT NULL, reason TEXT NOT NULL,
  PRIMARY KEY(run_id, claim_id)
);
CREATE TABLE IF NOT EXISTS paid (
  receipt_key TEXT PRIMARY KEY, fingerprint TEXT NOT NULL, month TEXT NOT NULL,
  claim_id TEXT NOT NULL, run_id TEXT NOT NULL REFERENCES runs(id)
);
CREATE UNIQUE INDEX IF NOT EXISTS paid_hash ON paid(fingerprint) WHERE fingerprint <> '';
"""


def connect(path):
    db = sqlite3.connect(path, timeout=20, isolation_level=None)
    db.execute("PRAGMA foreign_keys=ON")
    db.executescript(SCHEMA)
    return db


def json_text(data):
    return json.dumps(data, ensure_ascii=False, indent=2)


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def run(db, month, claims, receipts, caps, *, claim_source="", policy_source=""):
    month = check_month(month)
    db.execute("BEGIN IMMEDIATE")
    try:
        earlier = {}
        for key, fingerprint, period, claim_id in db.execute(
                "SELECT receipt_key, fingerprint, month, claim_id FROM paid WHERE month < ?", (month,)):
            reference = f"{claim_id} ({period})"
            earlier[tuple(json.loads(key))] = reference
            if fingerprint:
                earlier[fingerprint] = reference
        report = review(claims, receipts, caps, earlier)
        report.update(run_id=uuid4().hex[:16], month=month, created_utc=now(),
                      claim_source=claim_source, policy_source=policy_source, policy_caps_hkd=caps)
        db.execute("INSERT INTO runs VALUES (?, ?, ?, ?)",
                   (report["run_id"], month, report["created_utc"], json_text(report)))
        db.commit()
    except BaseException:
        db.rollback()
        raise
    return report


def record(db, run_id, claim_id, reviewer, outcome, reason):
    if not reviewer.strip() or not reason.strip() or outcome not in {"reimbursed", "rejected", "escalated"}:
        raise ValueError("Supply reviewer, reason and a human disposition.")
    db.execute("BEGIN IMMEDIATE")
    try:
        raw = db.execute("SELECT month, report FROM runs WHERE id=?", (run_id,)).fetchone()
        if not raw:
            raise ValueError("Unknown run.")
        month, serialized = raw
        row = next((x for x in json.loads(serialized)["claims"] if x["claim"]["id"] == claim_id), None)
        if not row:
            raise ValueError("Claim not found in this run.")
        previous = db.execute(
            "SELECT reviewer, outcome, reason FROM dispositions WHERE run_id=? AND claim_id=?", (run_id, claim_id)
        ).fetchone()
        if previous:
            if previous != (reviewer, outcome, reason):
                raise ValueError("A different disposition already exists for this run and claim.")
            db.commit()
            return
        if outcome == "reimbursed":
            if not row["receipt_key"]:
                raise ValueError("Resolve receipt identity before entering a paid claim.")
            db.execute("INSERT INTO paid VALUES (?,?,?,?,?)",
                       (json.dumps(row["receipt_key"], ensure_ascii=False), row["receipt"]["fingerprint"],
                        month, claim_id, run_id))
        db.execute("INSERT INTO dispositions VALUES (?,?,?,?,?,?)",
                   (run_id, claim_id, now(), reviewer, outcome, reason))
        db.commit()
    except sqlite3.IntegrityError as exc:
        db.rollback()
        raise ValueError("The receipt is already in the paid register.") from exc
    except BaseException:
        db.rollback()
        raise


def get_report(db, run_id):
    raw = db.execute("SELECT report FROM runs WHERE id=?", (run_id,)).fetchone()
    if not raw:
        raise ValueError("Unknown run.")
    report = json.loads(raw[0])
    report["dispositions"] = [
        dict(zip(("claim_id", "created_utc", "reviewer", "outcome", "reason"), row))
        for row in db.execute(
            "SELECT claim_id, created, reviewer, outcome, reason FROM dispositions WHERE run_id=? ORDER BY claim_id",
            (run_id,)
        )
    ]
    return report


def render_html(report):
    def esc(value):
        return escape(str(value))
    candidates = []
    routines = []
    dispositions = {x["claim_id"]: x for x in report.get("dispositions", [])}
    for row in report["claims"]:
        claim = row["claim"]
        issues = "".join(f"<li><strong>{esc(i['code'].replace('_', ' '))}</strong> {esc(i['details'])}</li>" for i in row["issues"])
        decision = dispositions.get(claim["id"])
        outcome = "" if decision is None else f"<p>Recorded by {esc(decision['reviewer'])}: {esc(decision['outcome'])}. {esc(decision['reason'])}</p>"
        receipt = row["receipt"] or {}
        sources = ", ".join(x["source"] for x in row["candidate_receipts"])
        transcription = json_text(receipt.get("reading", {}))
        element = (
            f"<details><summary>{esc(claim['id'])} · {esc(claim['category'])} · HK${esc(claim['amount'])} · "
            f"{len(row['issues'])} signals</summary>"
            f"<p>Match by {esc(row['match_method'])}. Source: {esc(sources or 'None')}. "
            f"{esc(receipt.get('extraction', ''))}</p><ul>{issues}</ul>{outcome}"
            f"<pre>{esc(transcription)}</pre></details>"
        )
        (candidates if row["issues"] else routines).append(element)
    unlinked = "".join(f"<li>{esc(r['ref'])} · {esc(r['source'])}</li>" for r in report["unlinked_receipts"])
    return f"""<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>Expense review batch {esc(report['month'])}</title>
<style>body{{margin:0;background:#eff4f8;color:#17334a;font:16px/1.55 system-ui,sans-serif}}
header{{background:#003262;color:white;padding:26px 0}}main,.frame{{width:min(1000px,calc(100% - 32px));margin:auto}}
details{{background:#fff;border:1px solid #cbd8e2;padding:8px 16px;margin:8px 0;border-radius:6px}}summary{{cursor:pointer;font-weight:650}}
pre{{white-space:pre-wrap;background:#edf3f7;padding:12px}}h1{{margin:0}}h2{{margin-top:28px}}footer{{margin:24px 0}}</style>
<header><div class="frame"><h1>Expense receipt review</h1><p>{esc(report['month'])} · Run {esc(report['run_id'])}</p></div></header>
<main><h2>Exception queue ({len(candidates)})</h2>{''.join(candidates) or '<p>No exceptions.</p>'}
<h2>Routine queue ({len(routines)})</h2>{''.join(routines) or '<p>No routine claims.</p>'}
<h2>Unlinked receipts ({len(report['unlinked_receipts'])})</h2><ul>{unlinked}</ul>
<footer>Queue results are evidence for the clerk. The clerk makes the decision in the existing reimbursement process.</footer></main></html>"""


def write_report(report, output):
    target = Path(output)
    target.write_text(json_text(report) + "\n", encoding="utf-8")
    target.with_suffix(".html").write_text(render_html(report), encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    run_parser = sub.add_parser("run", help="Review a claim sheet and receipts")
    for name in ("db", "month", "claims", "receipts", "policy", "out"):
        run_parser.add_argument("--" + name, required=True)
    run_parser.add_argument("--ocr-lang", default="eng")
    run_parser.add_argument("--ocr-profile", choices=("template", "hong-kong"), default="template")
    run_parser.add_argument("--tessdata-dir", type=Path, help="Directory containing eng and chi_tra for Hong Kong OCR")
    run_parser.add_argument("--vision-provider", choices=("none", "local", "deepseek"), default="none",
                            help="Opt in to a model for unresolved fields; deepseek sends images to its API")
    run_parser.add_argument("--hk-strategy", choices=("missing-fields", "amount-fallback"),
                            default="missing-fields", help="Amount fallback reads the footer locally and only asks vision for a missing total")
    run_parser.add_argument("--llama-endpoint", default="http://127.0.0.1:8767")
    run_parser.add_argument("--workers", type=int, choices=range(1, 13), default=4)
    rec = sub.add_parser("record", help="Record a clerk's disposition in the audit register")
    for name in ("db", "run-id", "claim", "reviewer", "reason"):
        rec.add_argument("--" + name, required=True)
    rec.add_argument("--outcome", choices=("reimbursed", "rejected", "escalated"), required=True)
    export = sub.add_parser("export", help="Export a saved run and its dispositions")
    for name in ("db", "run-id", "out"):
        export.add_argument("--" + name, required=True)
    args = parser.parse_args()
    try:
        if args.command == "run":
            source = Path(args.receipts)
            if (args.vision_provider != "none" or args.hk_strategy != "missing-fields") and (
                args.ocr_profile != "hong-kong" or not source.is_dir()
            ):
                raise ValueError("Vision providers and intake strategies require Hong Kong OCR and an image directory.")
            if not source.is_dir():
                documents = read_json_receipts(source)
            elif args.ocr_profile == "hong-kong":
                from hk_intake import choose_provider, read_hk_directory
                provider = choose_provider(args.vision_provider, args.llama_endpoint)
                documents = read_hk_directory(source, tessdata_dir=args.tessdata_dir, provider=provider,
                                              strategy=args.hk_strategy)
            else:
                documents = read_images(source, args.ocr_lang, args.workers)
            claims = read_claims(args.claims)
            caps = read_policy(args.policy)
            db = connect(args.db)
            try:
                report = run(db, args.month, claims, documents, caps,
                             claim_source=Path(args.claims).name, policy_source=Path(args.policy).name)
                write_report(report, args.out)
                print(f"{report['run_id']}  {len(claims)} claims, "
                      f"{sum(r['status'] == 'needs_review' for r in report['claims'])} need review.")
            finally:
                db.close()
        else:
            db = connect(args.db)
            try:
                if args.command == "record":
                    record(db, args.run_id, args.claim, args.reviewer, args.outcome, args.reason)
                    print("Disposition recorded.")
                else:
                    write_report(get_report(db, args.run_id), args.out)
            finally:
                db.close()
    except (ValueError, OSError, sqlite3.Error) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
