from base64 import b64decode
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from deepseek_vision import read_vision_images
from hk_accuracy_lab import CORE, Prediction, agreement, compare_evidence, make_demo, paired, read_manifest, save_views, summarize


class AccuracyLabTest(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = make_demo(Path(work.name))

    def test_real_crops_overlap_and_use_one_mocked_request(self):
        full, zones = save_views(self.root / "images" / "example-1.jpg", self.root / "views")
        self.assertEqual(len(full),1)
        self.assertEqual(len(zones),2)
        response = {"model":"test-model-123", "choices":[{"message":{"content":"{}"}}]}
        with patch.dict("os.environ", {"DEEPSEEK_API_KEY":"test-only"}), patch("deepseek_vision.build_opener") as op:
            op.return_value.open.return_value = io.BytesIO(json.dumps(response).encode())
            result = read_vision_images(zones, CORE)
            op.return_value.open.assert_called_once()
            req = op.return_value.open.call_args.args[0]
            parts = json.loads(req.data)["messages"][1]["content"]
            self.assertEqual(len(parts),3)
            self.assertEqual(result["image_parts"],2)
            self.assertEqual(result["served_model"],"test-model-123")
            for part, file in zip(parts[1:], zones):
                self.assertEqual(b64decode(part["image_url"]["url"].split(",",1)[1]),file.read_bytes())

    def test_false_fills_and_pair_denominators(self):
        cases = read_manifest(self.root,"test")
        exact = [Prediction(c.value) for c in cases]
        blanks = [Prediction({}) for c in cases]
        totals = summarize(cases,exact)
        self.assertEqual(totals["correct_complete"],3)
        self.assertEqual(paired(cases, blanks, exact)["receipt_number"]["b_only_correct"], 4)
        self.assertEqual(paired(cases, blanks, exact)["receipt_number"]["n"],4)
        self.assertIsNone(summarize(cases,blanks)["wrong_among_populated_complete"])

    def test_agreement_rejects_wrong_semantics_even_if_value_matches(self):
        metadata = Prediction({"total":"15.00","receipt_number":"0007","date":"2026-11-12"},
                              {"total":"DISCOUNT -15.00", "receipt_number":"TERMINAL NO 0007",
                               "date":"LAST TOP-UP DATE 2026-11-12"})
        result = agreement(metadata, metadata, metadata, require_ocr=True)
        self.assertTrue(all(v is None for v in result.values.values()))

    def test_numeric_agreement_does_not_hide_unrecognized_label(self):
        full = Prediction({"total": "15.00"}, {"total": "HK$15.00"})
        zones = Prediction({"total": "15.00"}, {"total": "AMOUNT PAID HK$15.00"})
        ocr = Prediction({})
        status = compare_evidence(ocr, full, zones)["total"]
        self.assertEqual(status["value_agreement"], "same_value")
        self.assertEqual(status["full_evidence"], "label_not_recognized")
        self.assertEqual(status["zone_evidence"], "supported")
        self.assertIsNone(agreement(ocr, full, zones, require_ocr=False).values["total"])
        self.assertEqual(agreement(ocr, full, zones, require_ocr=False, require_evidence=False).values["total"], "15.00")

    def test_agreement_uses_specific_anchors_and_can_require_ocr(self):
        labeled = Prediction({"total":"15.00","receipt_number":"0007","date":"2026-11-12"},
                             {"total":"AMOUNT PAID 15.00", "receipt_number":"RECEIPT NO 0007",
                              "date":"TRANSACTION DATE 2026-11-12"})
        self.assertTrue(agreement(labeled,labeled,labeled, require_ocr=True).complete)
        self.assertFalse(agreement(Prediction({}),labeled,labeled, require_ocr=True).complete)


if __name__ == "__main__":
    unittest.main()
