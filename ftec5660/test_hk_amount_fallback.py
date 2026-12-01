from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from PIL import Image

from hk_accuracy_lab import Trial, run
from hk_intake import route_paid_total
from hk_routing import Intake


class AmountFallbackTest(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        (self.root / "images").mkdir()
        self.sample = self.root / "images" / "receipt.jpg"
        Image.new("RGB", (40, 100), "white").save(self.sample)

    def test_skips_provider_even_with_missing_date_and_identifier(self):
        ready = Intake({"total": "13.45", "date": None, "receipt_number": None})
        provider = Mock()
        self.assertIs(route_paid_total(self.sample, ready, provider), ready)
        provider.assert_not_called()

    def test_only_amount_is_proposed_even_if_model_supplies_other_fields(self):
        ready = Intake({"total": None, "date": "2026-10-01", "receipt_number": None})

        def proposed(image, fields):
            self.assertTrue(image.is_file())
            self.assertEqual(fields, ("total",))
            return {"total": "13.45", "date": "2026-10-31", "receipt_number": "222",
                    "usage": {"prompt_tokens": 20}}

        answer = route_paid_total(self.sample, ready, proposed)
        self.assertEqual(answer.fields, {"total": "13.45", "date": "2026-10-01", "receipt_number": None})
        self.assertEqual(answer.provider_metadata["usage"], {"prompt_tokens": 20})
        self.assertEqual(answer.model_proposals, ("total",))
        self.assertTrue(answer.requires_verification)

    @patch("hk_accuracy_lab.ocr_variants")
    def test_cost_cap_uses_actual_ocr_triggers(self, adaptive_ocr):
        cells = {"total": None, "date": "2026-10-01", "receipt_number": "001"}
        adaptive_ocr.return_value = (None, SimpleNamespace(fields=cells), None)
        zone_reader = lambda *args, **kwargs: {"fields": cells}
        row = Trial("receipt.jpg", "a", "test", "b",
                    dict.fromkeys(cells, "visible"), dict(cells, total="13.45"))
        provider = Mock(return_value={"total": "13.45", "evidence": {"total": "AMOUNT PAID 13.45"}})
        with self.assertRaisesRegex(ValueError, "No calls were made"):
            run(self.root, [row], self.root / "invalid", hybrid=True,
                max_requests=0, zone_ocr=zone_reader, read_vision=provider, progress=lambda msg: None)
        provider.assert_not_called()
        report = run(self.root, [row], self.root / "valid", hybrid=True,
                     max_requests=1, zone_ocr=zone_reader, read_vision=provider, progress=lambda msg: None)
        provider.assert_called_once()
        result = report["methods"]["hybrid_paid_total"]
        self.assertEqual(result["correct_complete"], 1)
        self.assertEqual(result["model_requests"], 1)
        self.assertEqual(result["model_proposal_receipts"], 1)


if __name__ == "__main__":
    unittest.main()
