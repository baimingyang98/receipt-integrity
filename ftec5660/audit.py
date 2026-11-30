"""Routing rules for reproducible, human-reviewed expense screening."""
from collections import defaultdict
from dataclasses import asdict
from decimal import Decimal

from inputs import norm
from receipt import HK, parse_reading, verdict


def select_matches(claims, receipts):
    by_ref = defaultdict(list)
    by_details = defaultdict(list)
    for i, doc in enumerate(receipts):
        if doc.ref:
            by_ref[norm(doc.ref)].append(i)
        if doc.match_key:
            by_details[doc.match_key].append(i)
    result = []
    for claim in claims:
        if claim.ref:
            result.append(("receipt reference", by_ref[norm(claim.ref)]))
        elif claim.merchant:
            result.append(("merchant + date + total", by_details[(norm(claim.merchant), claim.date, claim.amount)]))
        else:
            result.append(("no matching fields", []))
    return result


def arithmetic(document):
    raw = document.reading
    if raw.get("item_coverage_incomplete"):
        raw = dict(raw, items=[])
    reading = parse_reading(raw)
    if not reading:
        return [{"code": "arithmetic_unavailable", "details": "No independent printed amounts."}]
    status, failures, checks = verdict(reading, locale=HK)
    if status == "无法核验" and not document.reading.get("item_coverage_incomplete"):
        return [{"code": "arithmetic_unavailable", "details": "No applicable independent arithmetic check."}]
    equations = {
        "c1": "subtotal − post-subtotal discounts + tax + service fee + rounding = total",
        "c2": "sum of item amounts − pre-subtotal discounts = subtotal",
        "c4": "payment − change = total",
    }
    details = []
    if document.reading.get("item_coverage_incomplete"):
        details.append({"code": "item_coverage_incomplete",
                        "details": "One or more numbered item lines could not be read. The item-to-subtotal check needs manual review."})
    for rule in failures:
        gap = checks[f"{rule}_gap"]
        actual = reading["subtotal" if rule == "c2" else "total"]
        expected = actual - gap if rule == "c1" else actual + gap
        details.append({"code": "arithmetic_mismatch", "rule": rule,
                        "equation": equations[rule], "expected": str(expected),
                        "printed": str(actual), "gap": str(abs(gap)),
                        "details": f"{equations[rule]}. Expected HK${expected:.2f}, printed HK${actual:.2f}."})
    return details


def review(claims, receipts, caps, history=None, full=True):
    history = history or {}
    matches = select_matches(claims, receipts)
    linked = set()
    by_key, by_hash = defaultdict(set), defaultdict(set)
    for claim, (_, possible) in zip(claims, matches):
        linked.update(possible)
        if len(possible) == 1:
            doc = receipts[possible[0]]
            if doc.key:
                by_key[doc.key].add(claim.id)
            if doc.fingerprint:
                by_hash[doc.fingerprint].add(claim.id)

    results = []
    for claim, (method, possible) in zip(claims, matches):
        issues = []
        doc = None

        def flag(code, details):
            issues.append({"code": code, "details": details})

        if full:
            cap = caps.get(norm(claim.category))
            if cap is None:
                flag("policy_unavailable", f"No policy for {claim.category}.")
            elif Decimal(claim.amount) > Decimal(cap):
                flag("policy_limit", f"{claim.category}: claimed HK${claim.amount}, limit HK${cap}.")
        if len(possible) != 1:
            flag("missing_receipt" if not possible else "ambiguous_receipt",
                 f"{len(possible)} receipt candidates by {method}.")
        else:
            doc = receipts[possible[0]]
            proposals = doc.reading.get("model_proposals")
            if proposals:
                flag("model_field_verification", f"Check proposed fields against the source receipt: {', '.join(sorted(proposals))}.")
            if not doc.date or doc.total is None:
                flag("unreadable_fields", "Printed date or total could not be read.")
            else:
                if doc.date != claim.date:
                    flag("date_mismatch", f"Claim {claim.date}, receipt {doc.date}.")
                if doc.total != claim.amount:
                    flag("amount_mismatch", f"Claim HK${claim.amount}, printed HK${doc.total}.")
            if full:
                if not doc.key:
                    flag("missing_identity", "Merchant, date or receipt number is unavailable.")
                earlier = history.get(doc.key) or history.get(doc.fingerprint)
                if earlier:
                    flag("historical_duplicate", f"Matched prior paid claim {earlier}.")
                peers = by_key[doc.key] | by_hash[doc.fingerprint]
                if peers - {claim.id}:
                    flag("batch_duplicate", f"Matched claim(s) {', '.join(sorted(peers - {claim.id}))}.")
                issues.extend(arithmetic(doc))
        results.append({
            "claim": asdict(claim), "match_method": method,
            "candidate_receipts": [{"ref": receipts[i].ref, "source": receipts[i].source} for i in possible],
            "receipt": asdict(doc) if doc else None,
            "receipt_key": doc.key if doc else None,
            "issues": issues, "status": "needs_review" if issues else "routine",
        })
    unmatched = [{"ref": doc.ref, "source": doc.source} for i, doc in enumerate(receipts) if i not in linked]
    return {"claims": results, "unlinked_receipts": unmatched}
