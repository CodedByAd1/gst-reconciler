"""No test here calls the API."""
import io
import random
import unittest
from decimal import Decimal
from types import SimpleNamespace

from evaluate import is_correct
from extract import InvoiceFields, check, content_block, extract, valid_gstin_checksum
from make_invoices import grouped, make_one, photograph
from reconcile import FIELDS

GOOD = dict(gstin="27AAPFU0939F1ZV", number="A-1", date="01-11-2026",
            taxable="1,000.00", igst=None, cgst="90", sgst="90", total="1180")


class FakeClient:
    """Stands in for anthropic.Anthropic and records the request."""

    def __init__(self, fields, stop_reason="end_turn"):
        parsed = InvoiceFields(**fields) if fields else None
        self.response = SimpleNamespace(stop_reason=stop_reason, parsed_output=parsed, usage="usage")
        self.messages = self

    def parse(self, **request):
        self.request = request
        return self.response


class ExtractTest(unittest.TestCase):
    def test_gstin_checksum(self):
        self.assertTrue(valid_gstin_checksum("27AAPFU0939F1ZV"))
        self.assertFalse(valid_gstin_checksum("27AAPFU0938F1ZV"))

    def test_check(self):
        self.assertEqual(check(GOOD), "")
        for change, message in (
            ({"gstin": "27AAPFU0938F1ZV"}, "check digit"), ({"gstin": None}, "invalid GSTIN"),
            ({"total": "1810"}, "add up"), ({"total": None}, "invalid total"),
            ({"cgst": None, "sgst": None, "total": "1000"}, "no tax"),
        ):
            with self.subTest(change):
                self.assertIn(message, check(GOOD | change))

    def test_file_types(self):
        self.assertEqual(content_block(b"%PDF-1.7")["type"], "document")
        self.assertEqual(content_block(b"\xff\xd8\xff\xe0")["source"]["media_type"], "image/jpeg")
        self.assertEqual(content_block(b"RIFF1234WEBP")["source"]["media_type"], "image/webp")
        for bad in (b"", b"PK\x03\x04", b"RIFF1234WAVE"):
            with self.assertRaises(ValueError):
                content_block(bad)

    def test_extract(self):
        client = FakeClient(GOOD)
        self.assertEqual(extract(b"%PDF-1.7", client), (GOOD, "usage"))
        self.assertEqual(client.request["messages"][0]["content"][0]["type"], "document")

    def test_unusable_answers_are_errors(self):
        for client in (FakeClient(GOOD, "max_tokens"), FakeClient(None, "refusal"), FakeClient(None)):
            with self.assertRaises(ValueError):
                extract(b"%PDF-1.7", client)


class SyntheticTest(unittest.TestCase):
    def test_truth_is_consistent(self):
        rng = random.Random(7)
        for _ in range(20):
            self.assertEqual(check(make_one(rng)[0]), "")

    def test_photo_is_readable_as_an_image(self):
        rng = random.Random(7)
        buffer = io.BytesIO()
        photograph(make_one(rng)[1], rng).save(buffer, "JPEG")
        self.assertEqual(content_block(buffer.getvalue())["type"], "image")

    def test_indian_grouping(self):
        for value, text in (("5", "5.00"), ("1234", "1,234.00"), ("1234567.8", "12,34,567.80")):
            self.assertEqual(grouped(Decimal(value)), text)

    def test_scoring(self):
        self.assertTrue(is_correct("total", "1,180.0", "1180.00"))
        self.assertTrue(is_correct("igst", None, "0.00"))
        self.assertFalse(is_correct("total", None, "1180.00"))
        self.assertFalse(is_correct("number", "A1", "A-1"))
        self.assertEqual(set(FIELDS), set(InvoiceFields.model_fields))


if __name__ == "__main__":
    unittest.main()
