import unittest

from audit import review
from inputs import Claim, input_document


class CourseVisionIntegrationTest(unittest.TestCase):
    def test_provisional_field_forces_manual_review_on_a_matching_claim(self):
        doc = input_document("R-1", {
            "merchant": "TEST MARKET", "date": "2026-10-24", "number": "55",
            "reading": {"items": ["50.00", "20.00"], "subtotal": "70.00", "service": "10.00",
                        "total": "80.00", "model_proposals": {"receipt_number": {"value": "55",
                        "snippet": "Receipt 55"}}},
        })
        claim = Claim("C-1", "meals", "2026-10-24", "80.00", "R-1", "TEST MARKET")
        row = review([claim], [doc], {"meals": "150.00"})["claims"][0]
        self.assertEqual(row["status"], "needs_review")
        self.assertEqual([x["code"] for x in row["issues"]], ["model_field_verification"])


if __name__ == "__main__":
    unittest.main()
