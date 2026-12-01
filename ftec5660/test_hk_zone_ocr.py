import unittest

from hk_zone_ocr import footer_evidence


class FooterEvidenceTest(unittest.TestCase):
    def test_same_date_can_confirm_unlabeled_identifier(self):
        result = footer_evidence("單号模糊 0042 12/11/26 19:15:05", "lower", "2026-11-12")
        self.assertEqual(result["number"][0].value, "0042")
        self.assertEqual(result["date"][0].value, "2026-11-12")

    def test_marker_and_timestamp_are_required_before_date_is_known(self):
        weak = footer_evidence("字跡不清 0042 12/11/26 19:15:05", "footer")
        strong = footer_evidence("字跡不清 #: 0042 12/11/26 19:15:05", "footer")
        self.assertFalse(weak["number"])
        self.assertEqual(strong["number"][0].value, "0042")

    def test_previous_top_up_date_does_not_yield_a_receipt_number(self):
        result = footer_evidence("LAST ADD VALUE 0042 12/11/26 19:15:05", "footer", "2026-11-12")
        self.assertFalse(result["number"])

    def test_mismatched_date_does_not_fill_an_unlabeled_identifier(self):
        result = footer_evidence("#: 0042 13/11/26 19:15:05", "footer", "2026-11-12")
        self.assertFalse(result["number"])

    def test_terminal_metadata_is_not_a_receipt_number(self):
        result = footer_evidence("TERMINAL NO: 0042 12/11/26 19:15:05", "footer", "2026-11-12")
        self.assertFalse(result["number"])


if __name__ == '__main__':
    unittest.main()
