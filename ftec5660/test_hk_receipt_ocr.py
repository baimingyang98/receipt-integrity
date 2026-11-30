from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from hk_receipt_ocr import _as_scan, combine_scans, parse_hk_lines


class HongKongParserTest(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.file = Path(self.temp.name, "receipt.png")
        self.file.write_bytes(b"fixture")

    def convert(self, raw, label="bilingual"):
        return _as_scan(self.file, parse_hk_lines(raw, label), (), (label,))

    def test_evidence_gated_fields_and_ignored_top_up(self):
        text = """商 戶 名 稱：明朗茶餐廳
        小計 $1,500.00
        折扣 $320.00
        應 付 金 額 $ 1,180.00
        八達通卡號 123456789
        結餘 $80.23
        TICKET#: ABC-105 27/11/26 19:02
        Last Add Value by Online on 2026-11-26 12:55
        """
        s = self.convert(text)
        self.assertEqual(s.document.merchant, "明朗茶餐廳")
        self.assertEqual(s.document.number, "ABC-105")
        self.assertEqual(s.document.date, "2026-11-27")
        self.assertEqual(s.document.total, "1180.00")
        self.assertIn("應 付 金 額", s.evidence["total"][0].text)
        self.assertFalse(s.issues)

    def test_subtotal_and_cash_tender_do_not_authorize_total(self):
        s = self.convert("SUBTOTAL $58.00\nCASH $100.00\nCHANGE $42.00\nOCTOPUS CARD NO. 2345678")
        self.assertIsNone(s.document.total)
        self.assertIn("total:missing", s.issues)

    def test_equal_priority_conflicting_amounts_are_not_chosen(self):
        a = self.convert("AMOUNT DUE $25.00")
        b = self.convert("AMOUNT PAID $35.00", "enhanced")
        combined = combine_scans(self.file, a, b)
        self.assertIsNone(combined.document.total)
        self.assertEqual(combined.attempts, ("bilingual", "enhanced"))
        self.assertIn("total:conflict", combined.issues)

    def test_second_pass_can_supply_missing_fields(self):
        a = self.convert("OCTOPUS $25.00")
        b = self.convert("Ticket no. R-25 10/05/26 17:11", "enhanced")
        combined = combine_scans(self.file, a, b)
        self.assertEqual(combined.document.total, "25.00")
        self.assertEqual(combined.document.number, "R-25")
        self.assertEqual(combined.document.date, "2026-05-10")


if __name__ == "__main__":
    unittest.main()
