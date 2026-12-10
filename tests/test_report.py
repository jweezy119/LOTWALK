import unittest

from lotwalk.models import InquiryResult, Stage, SUCCESS
from lotwalk.report import build_report


class ReportTest(unittest.TestCase):
    def _result(self) -> InquiryResult:
        result = InquiryResult(
            homepage="https://dealer.example",
            status=SUCCESS,
            final_url="https://dealer.example/thank-you",
            confirmation="Thank you! We received your inquiry.",
            duration_s=12.34,
        )
        result.stages = [
            Stage("homepage", True, "loaded", "https://dealer.example/"),
            Stage("inventory", True, "followed inventory link", "https://dealer.example/new"),
            Stage("vehicle", True, "opened vehicle", "https://dealer.example/vehicle/1"),
            Stage("inquiry", True, "confirmation text", "https://dealer.example/thank-you"),
        ]
        return result

    def test_report_includes_result_details(self):
        report = build_report([self._result()])
        self.assertIn("dealer.example", report)
        self.assertIn("Confirmed", report)
        self.assertIn("Thank you! We received your inquiry.", report)
        self.assertIn("Homepage", report)
        self.assertIn("New-vehicle inventory", report)
        self.assertIn("https://dealer.example/thank-you", report)

    def test_report_accepts_dicts_and_failures(self):
        payload = {
            "homepage": "https://broken.example",
            "status": "NO_INQUIRY_FORM",
            "error": "no inquiry form with an email field found",
            "duration_s": 3.0,
            "stages": [{"name": "inquiry", "ok": False, "detail": "no form", "url": ""}],
        }
        report = build_report([payload])
        self.assertIn("broken.example", report)
        self.assertIn("No inquiry form", report)
        self.assertIn("no inquiry form with an email field found", report)

    def test_report_embeds_existing_screenshot(self):
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as tmp:
            image = Path(tmp) / "shot.png"
            image.write_bytes(b"\x89PNG\r\n\x1a\nfake")
            result = self._result()
            result.screenshot = str(image)
            report = build_report([result])
            self.assertIn("data:image/png;base64,", report)


if __name__ == "__main__":
    unittest.main()
