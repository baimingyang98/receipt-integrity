import csv
import json
from pathlib import Path
import tempfile
import unittest

from audit import review
from image_reader import read_text
from inputs import Claim, input_document, read_claims
from project import connect, get_report, record, run


CAPS = {"meals": "150.00"}


def make_receipt(ref="R-1", no="029", fingerprint=""):
    return input_document(ref,{
        "merchant": "TEST MARKET", "number": no, "date": "2026-10-24",
        "reading": {"items":["72.00", "18.00"],"subtotal":"90.00","service":"10.00","total":"100.00"},
    }, fingerprint=fingerprint)


def make_claim(ident="C-1", ref="R-1"):
    return Claim(ident,"meals","2026-10-24","100.00",ref,"Test Market")


class CourseWorkflowTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name)

    def test_xlsx_and_csv_apply_same_claim_contract(self):
        from openpyxl import Workbook
        fields = ["claim_id","category","date","amount","receipt_ref","merchant"]
        record = ["C-1","meals","2026-10-24",100,"R-1","Test Market"]
        wb = Workbook()
        wb.active.append(fields)
        wb.active.append(record)
        wb.save(self.path / "input.xlsx")
        with (self.path / "input.csv").open("w", newline="") as f:
            csv.writer(f).writerows([fields,record])
        self.assertEqual(read_claims(self.path / "input.xlsx"),read_claims(self.path / "input.csv"))
        with (self.path / "input.csv").open("a", newline="") as f:
            csv.writer(f).writerow(record)
        with self.assertRaisesRegex(ValueError,"row 3"):
            read_claims(self.path / "input.csv")

    def test_same_metadata_separate_ids_and_ambiguous_match(self):
        docs = [make_receipt(),make_receipt("R-2","030")]
        precise = review([make_claim()], docs, CAPS)
        self.assertEqual(precise["claims"][0]["status"],"routine")
        self.assertEqual(precise["unlinked_receipts"][0]["ref"],"R-2")
        fallback = review([make_claim(ref="")], docs, CAPS)
        self.assertEqual(fallback["claims"][0]["issues"][0]["code"],"ambiguous_receipt")
        unique = review([make_claim(ref="")], docs[:1], CAPS)
        self.assertEqual(unique["claims"][0]["status"],"routine")

    def test_missing_ocr_value_stays_missing(self):
        raw = "MERCHANT: TEST 01\nDATE: 2026-10-24\nRECEIPT NO: 0620\nITEM 01: 12.00\nTOTAL: 1l.00"
        doc = input_document("R-1",read_text(raw))
        self.assertIsNone(doc.total)
        case = review([make_claim()], [doc], CAPS)["claims"][0]
        self.assertIn("unreadable_fields", [i["code"] for i in case["issues"]])

    def test_label_repair_does_not_change_money_and_gap_remains_unchecked(self):
        sample = "ITEM @1: 45.59\nITEM 02: 16.26"
        self.assertEqual(read_text(sample)["reading"]["items"], ["45.59", "16.26"])
        self.assertEqual(read_text(sample, False)["reading"]["items"], ["16.26"])
        gap = read_text("ITEM 02: 16.26")
        self.assertTrue(gap["reading"]["item_coverage_incomplete"])
        self.assertEqual(gap["reading"]["items"], [])
        make = make_receipt()
        doc = input_document("R-1", {"merchant": make.merchant, "date": make.date, "number": make.number,
                "reading": dict(make.reading, items=["18.00"], item_coverage_incomplete=True)})
        codes = [x["code"] for x in review([make_claim()],[doc],CAPS)["claims"][0]["issues"]]
        self.assertEqual(codes, ["item_coverage_incomplete"])

    def test_paid_disposition_is_opt_in_and_persists(self):
        path = self.path / "ledger.sqlite"
        db = connect(path)
        oct_run = run(db,"2026-10",[make_claim()],[make_receipt()],CAPS)
        december = run(db,"2026-12",[make_claim("DEC")],[make_receipt()],CAPS)
        self.assertEqual(december["claims"][0]["status"],"routine")
        args = (oct_run["run_id"],"C-1","Test clerk","reimbursed","Manual approval")
        record(db,*args)
        record(db,*args)
        with self.assertRaises(ValueError):
            record(db,oct_run["run_id"],"C-1","Test clerk","rejected","Another reason")
        db.close()
        db = connect(path)
        try:
            november = run(db,"2026-11",[make_claim("NOV")],[make_receipt()],CAPS)
            flags = november["claims"][0]["issues"]
            self.assertIn("historical_duplicate",[i["code"] for i in flags])
            with self.assertRaisesRegex(ValueError,"already in the paid register"):
                record(db,november["run_id"],"NOV","Other clerk","reimbursed","Attempted duplicate")
            self.assertEqual(get_report(db,november["run_id"])["dispositions"],[])
            self.assertEqual(get_report(db,oct_run["run_id"])["dispositions"][0]["outcome"],"reimbursed")
        finally:
            db.close()

    def test_baseline_does_not_confuse_equal_amounts_with_arithmetic(self):
        doc = input_document("R-1",{
            "merchant":"TEST MARKET", "date":"2026-10-24", "number":"55",
            "reading":{"items":["60.00","10.00"],"subtotal":"70.00","service":"10.00","total":"100.00"},
        })
        base = review([make_claim()],[doc],CAPS,full=False)["claims"][0]
        full = review([make_claim()],[doc],CAPS)["claims"][0]
        self.assertEqual(base["status"],"routine")
        self.assertEqual(full["issues"][0]["gap"],"20.00")

    def test_same_file_with_different_extraction_is_flagged(self):
        docs = [make_receipt(fingerprint="abc"),make_receipt("R-2","different",fingerprint="abc")]
        review_rows = review([make_claim(),make_claim("C-2","R-2")],docs,CAPS)["claims"]
        for row in review_rows:
            self.assertEqual(row["issues"][0]["code"],"batch_duplicate")


if __name__ == "__main__":
    unittest.main()
