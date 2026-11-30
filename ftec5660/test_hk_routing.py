import unittest

from hk_routing import Intake, normal, route


class IntakeTest(unittest.TestCase):
    def test_complete_input_does_not_call_provider(self):
        ready = Intake({"date": "2025-04-06", "total": "12.55", "receipt_number": "0003"})
        def cannot_run(*args):
            self.fail("Unnecessary model call")
        self.assertIs(route("test.jpg", ready, cannot_run), ready)

    def test_provider_fills_only_requested_and_routes_to_review(self):
        initial = Intake({"date": "2025-04-06", "total": "12.55", "receipt_number": None})
        def propose(path, fields):
            self.assertEqual(fields, ("receipt_number",))
            return {"total": "18.99", "receipt_number": "R-0003",
                    "evidence": {"receipt_number": "RECEIPT R-0003"}}
        result = route("test.jpg", initial, propose)
        self.assertEqual(result.fields, {
            "date": "2025-04-06", "total": "12.55", "receipt_number": "R0003"
        })
        self.assertTrue(result.requires_verification)

    def test_unsupported_candidate_remains_missing(self):
        result = route("test.jpg", Intake({}), lambda *args: {
            "total": "12.55", "date": "2025-04-06", "receipt_number": "12",
            "evidence": {"total": "$12.50", "date": "04/06/25", "receipt_number": "Reference 1234"}
        })
        self.assertEqual(len(result.missing), 3)

    def test_unavailable_model_preserves_manual_route(self):
        def offline(*args):
            raise RuntimeError("not available")
        result = route("test.jpg", Intake({"total": "12.55"}), offline)
        self.assertEqual(result.fields, {"total": "12.55"})
        self.assertEqual(result.model_error, "RuntimeError")
        self.assertTrue(result.requires_verification)

    def test_identifiers_keep_the_leading_zeros(self):
        self.assertEqual(normal("receipt_number", "000-013"), "000013")


if __name__ == "__main__":
    unittest.main()
