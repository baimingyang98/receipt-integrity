"""Exercise request/response handling without a credential or network call."""

from base64 import b64decode
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError

from deepseek_vision import ENDPOINT, VisionError, read_vision


class DeepSeekVisionTest(unittest.TestCase):
    def setUp(self):
        assets = tempfile.TemporaryDirectory()
        self.addCleanup(assets.cleanup)
        self.image = Path(assets.name, "synthetic.png")
        self.image.write_bytes(bytes.fromhex(
            "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c489"
            "0000000d49444154789c63606060f80f0001040100a5f645400000000049454e44ae426082"
        ))

    @patch.dict("os.environ", {"DEEPSEEK_API_KEY": "test-only-not-a-real-token"})
    @patch("deepseek_vision.build_opener")
    def test_requested_fields_and_usage(self, opener_builder):
        payload = {
            "date": "2025-04-09", "total": "HK$006.50", "receipt_number": "0007",
            "evidence": {"date": "2025/04/09", "total": "合計 HK$006.50", "receipt_number": "#0007"},
        }
        response = {"choices": [{"message": {"content": json.dumps(payload)}}],
                    "usage": {"prompt_tokens": 500, "completion_tokens": 40, "total_tokens": 540}}
        opener_builder.return_value.open.return_value = io.BytesIO(json.dumps(response).encode())

        result = read_vision(self.image, ("date", "total"), timeout=12)
        request = opener_builder.return_value.open.call_args.args[0]
        parameters = json.loads(request.data)
        content = parameters["messages"][1]["content"]
        self.assertEqual(request.full_url, ENDPOINT)
        self.assertEqual(opener_builder.return_value.open.call_args.kwargs["timeout"], 12)
        self.assertEqual(parameters["model"], "deepseek-flash")
        self.assertNotIn("receipt_number", content[0]["text"])
        self.assertEqual(b64decode(content[1]["image_url"]["url"].split(",", 1)[1]), self.image.read_bytes())
        self.assertEqual(result["total"], "HK$006.50")
        self.assertEqual(result["date"], "2025-04-09")
        self.assertNotIn("receipt_number", result)
        self.assertEqual(result["evidence"], {"date": "2025/04/09", "total": "合計 HK$006.50"})
        self.assertEqual(result["usage"]["total_tokens"], 540)

    @patch.dict("os.environ", {"DEEPSEEK_API_KEY": ""})
    @patch("deepseek_vision.build_opener")
    def test_missing_secret_stops_request(self, opener_builder):
        with self.assertRaisesRegex(VisionError, "Set DEEPSEEK_API_KEY"):
            read_vision(self.image)
        opener_builder.assert_not_called()

    @patch.dict("os.environ", {"DEEPSEEK_API_KEY": "test-only-not-a-real-token"})
    @patch("deepseek_vision.build_opener")
    def test_http_error_excludes_response_or_secret(self, opener_builder):
        opener_builder.return_value.open.side_effect = HTTPError(
            ENDPOINT, 401, "server detail", {}, io.BytesIO(b"test-only-not-a-real-token")
        )
        with self.assertRaisesRegex(VisionError, r"^DeepSeek vision returned HTTP 401\.$"):
            read_vision(self.image)

    @patch.dict("os.environ", {"DEEPSEEK_API_KEY": "test-only-not-a-real-token"})
    @patch("deepseek_vision.build_opener")
    def test_ambiguous_or_nontranscribed_values_stay_empty(self, opener_builder):
        payload = {"date": "04/05/2025", "total": 10.25, "merchant": None,
                   "evidence": {"date": "04/05/2025", "total": "10.25"}}
        response = {"choices": [{"message": {"content": json.dumps(payload)}}]}
        opener_builder.return_value.open.return_value = io.BytesIO(json.dumps(response).encode())
        result = read_vision(self.image)
        self.assertTrue(all(result[field] is None for field in ("date", "total", "merchant", "receipt_number")))
        self.assertTrue(all(value is None for value in result["evidence"].values()))


if __name__ == "__main__":
    unittest.main()
