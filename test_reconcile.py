import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from app import MAX_BYTES, app
from reconcile import load_books, load_gstr2b, make_invoice, normalise_number, reconcile

SAMPLE = Path(__file__).parent / "sample"
BOOKS = (SAMPLE / "books.csv").read_bytes()
GSTR2B = (SAMPLE / "gstr2b.json").read_bytes()
ROW = dict(gstin="27AAAAA0000A1Z5", number="1", date="01-11-2026",
           taxable="100", igst="18", cgst="", sgst="", total="118")


class ReconcileTest(unittest.TestCase):
    def test_sample_files(self):
        filed, skipped = load_gstr2b(GSTR2B)
        results = reconcile(load_books(BOOKS), filed)
        got = {(book or theirs)["number"]: (status, diffs) for status, book, theirs, diffs in results}
        self.assertEqual(got, {
            "INV/001": ("matched", []),
            "INV/002": ("mismatched", ["taxable", "cgst", "sgst", "total"]),
            "B-77": ("missing_in_2b", []),
            "B-78": ("matched", []),
            "B-79": ("missing_in_books", []),
        })
        self.assertEqual(skipped, [])

    def test_number_formatting(self):
        self.assertEqual(normalise_number("INV/001"), normalise_number("inv 1"))
        self.assertNotEqual(normalise_number("1/11"), normalise_number("11/1"))
        self.assertNotEqual(normalise_number("100"), normalise_number("1"))

    def test_duplicate_pairs_with_closest(self):
        wrong, right = make_invoice(ROW | {"total": "500"}), make_invoice(ROW)
        results = reconcile([wrong, right], [make_invoice(ROW)])
        self.assertEqual([(r[0], r[1]) for r in results], [("matched", right), ("missing_in_2b", wrong)])

    def test_tolerance_boundary(self):
        for total, status in (("119", "matched"), ("119.01", "mismatched")):
            self.assertEqual(reconcile([make_invoice(ROW | {"total": total})], [make_invoice(ROW)])[0][0], status)

    def test_rejects_bad_input(self):
        for bad in ({"gstin": "27AAAAA"}, {"number": " "}, {"date": "2026-11-01"}, {"total": ""}, {"taxable": "NaN"}):
            with self.subTest(bad), self.assertRaises(ValueError):
                make_invoice(ROW | bad)

    def test_rejects_heavily_repeated_invoice(self):
        with self.assertRaises(ValueError):
            reconcile([make_invoice(ROW)] * 101, [make_invoice(ROW)] * 100)


class WebTest(unittest.TestCase):
    def post(self, books, gstr2b):
        return TestClient(app).post("/reconcile", files={"books": books, "gstr2b": gstr2b})

    def test_page_and_upload(self):
        self.assertEqual(TestClient(app).get("/").status_code, 200)
        response = self.post(BOOKS, GSTR2B)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.json()["rows"]), 5)

    def test_reports_unchecked_sections(self):
        response = self.post(BOOKS, b'{"data": {"docdata": {"b2b": [], "cdnr": [{}]}}}')
        self.assertEqual(response.json()["skipped"], ["cdnr"])

    def test_bad_files_get_a_clear_error(self):
        for books, gstr2b in (
            (b"", GSTR2B), (b"\xff\xfe", GSTR2B), (b"a,b\n1,2", GSTR2B),
            (BOOKS, b""), (BOOKS, b"[]"), (BOOKS, b'{"docdata": []}'), (BOOKS, b'{"docdata": {"b2b": [{}]}}'),
        ):
            with self.subTest(books=books[:10], gstr2b=gstr2b[:30]):
                response = self.post(books, gstr2b)
                self.assertEqual(response.status_code, 400)
                self.assertIsInstance(response.json()["detail"], str)

    def test_rejects_large_file(self):
        self.assertEqual(self.post(b"x" * (MAX_BYTES + 1), GSTR2B).status_code, 413)


if __name__ == "__main__":
    unittest.main()
