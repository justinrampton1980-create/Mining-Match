import importlib.util
import shutil
import tempfile
import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path

import extract
from extract import (
    find_money,
    fix_ocr,
    match_date_start,
    parse_receipt_text,
    parse_statement_text,
)

HAS_PDF = all(importlib.util.find_spec(m) for m in ("pdfplumber", "pypdfium2", "reportlab", "PIL"))
HAS_OCR = HAS_PDF and importlib.util.find_spec("pytesseract") is not None and shutil.which("tesseract") is not None


class MoneyTests(unittest.TestCase):
    def test_signs(self):
        self.assertEqual(find_money("-$400.00")[0].value, Decimal("-400.00"))
        self.assertEqual(find_money("+$200.00")[0].value, Decimal("200.00"))
        self.assertEqual(find_money("(12.50)")[0].value, Decimal("-12.50"))
        self.assertEqual(find_money("1,234.56 DR")[0].value, Decimal("-1234.56"))
        self.assertEqual(find_money("1,234.56 CR")[0].value, Decimal("1234.56"))
        m = find_money("ATM 0231 500.00")
        self.assertEqual([x.value for x in m], [Decimal("500.00")])
        self.assertFalse(m[0].explicit)

    def test_ignores_numbers_without_cents(self):
        self.assertEqual(find_money("TERMINAL 0231 REF 4455667788"), [])

    def test_ocr_sign_fixes(self):
        self.assertEqual(fix_ocr("Branch Hay St Perth¢1,500.00"), "Branch Hay St Perth -$1,500.00")
        self.assertEqual(fix_ocr("ATM ~$40.00"), "ATM -$40.00")
        self.assertEqual(fix_ocr("ATM -S40.00"), "ATM -$40.00")


class DateTests(unittest.TestCase):
    def test_formats(self):
        cases = {
            "12 Nov ATM": date(2026, 11, 12),
            "12/11/2026 ATM": date(2026, 11, 12),
            "12/11/26 ATM": date(2026, 11, 12),
            "2026-11-12 ATM": date(2026, 11, 12),
            "Thu 13 Nov 2026": date(2026, 11, 13),
            "Nov 12, 2026 ATM": date(2026, 11, 12),
            "12-Nov-2026 ATM": date(2026, 11, 12),
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(match_date_start(text, 2026)[0], expected)

    def test_us_dates(self):
        self.assertEqual(match_date_start("11/12/2026 X", 2026, us_dates=True)[0], date(2026, 11, 12))

    def test_amount_is_not_a_year(self):
        d, rest, explicit = match_date_start("12 Nov 50.00", 2026)
        self.assertEqual(d, date(2026, 11, 12))
        self.assertFalse(explicit)
        self.assertIn("50.00", rest)


class StatementTextTests(unittest.TestCase):
    def test_balance_decides_money_in_or_out(self):
        text = (
            "Opening balance 1,000.00\n"
            "01 Nov SALARY ACME 500.00 1,500.00\n"
            "02 Nov MYSTERY THING 200.00 1,300.00\n"
            "03 Nov ANOTHER THING 50.00 1,350.00\n"
        )
        txns = parse_statement_text(text, "s.pdf", year_hint=2026)
        self.assertEqual([t.amount for t in txns], [Decimal("500.00"), Decimal("-200.00"), Decimal("50.00")])
        self.assertTrue(all(t.sign_source == "balance" for t in txns))

    def test_newest_first_statement(self):
        text = (
            "03 Nov ANOTHER THING 50.00 1,350.00\n"
            "02 Nov MYSTERY THING 200.00 1,300.00\n"
            "01 Nov SALARY ACME 500.00 1,500.00\n"
        )
        txns = parse_statement_text(text, "s.pdf", year_hint=2026)
        by_desc = {t.description: t.amount for t in txns}
        self.assertEqual(by_desc["MYSTERY THING"], Decimal("-200.00"))
        self.assertEqual(by_desc["ANOTHER THING"], Decimal("50.00"))

    def test_multi_line_description(self):
        text = "05 Nov ATM WITHDRAWAL 500.00 4,865.84\nCENTRAL ST PERTH\n06 Nov EFTPOS COLES 10.00 4,855.84\n"
        txns = parse_statement_text(text, "s.pdf", year_hint=2026)
        self.assertEqual(txns[0].description, "ATM WITHDRAWAL CENTRAL ST PERTH")
        self.assertEqual(len(txns), 2)

    def test_app_layout_with_date_headings(self):
        text = (
            "Transactions\n"
            "Thu 13 Nov 2026\n"
            "ATM Withdrawal Central St Perth -$400.00\n"
            "Coles Kalgoorlie -$62.35\n"
            "Fri 14 Nov 2026\n"
            "Transfer from Mum +$200.00\n"
        )
        txns = parse_statement_text(text, "shot.png")
        self.assertEqual([(t.when.day, t.amount) for t in txns],
                         [(13, Decimal("-400.00")), (13, Decimal("-62.35")), (14, Decimal("200.00"))])

    def test_year_rolls_over(self):
        text = "Statement 2026\n30 Dec ATM WITHDRAWAL -$20.00\n02 Jan ATM WITHDRAWAL -$30.00\n"
        txns = parse_statement_text(text, "s.pdf")
        self.assertEqual([t.when for t in txns], [date(2026, 12, 30), date(2027, 1, 2)])

    def test_skips_summary_lines(self):
        text = "Opening balance 100.00\nClosing balance 50.00\nTotal debits 50.00\n01 Nov ATM -$50.00\n"
        self.assertEqual(len(parse_statement_text(text, "s.pdf", year_hint=2026)), 1)


class ReceiptTextTests(unittest.TestCase):
    def test_servo_receipt(self):
        text = ("GOLDFIELDS SERVO\nHannan St Kalgoorlie WA\nTAX INVOICE\nDate 05/11/2026 Time 14:32\n"
                "Unleaded 91 45.20\nSUBTOTAL 52.45\nTOTAL $57.70\nEFTPOS CARD ****1234\n")
        r = parse_receipt_text(text, Path("r.jpg"))
        self.assertEqual((r.merchant, r.when, r.time, r.total, r.card_last4),
                         ("GOLDFIELDS SERVO", date(2026, 11, 5), "14:32", Decimal("57.70"), "1234"))

    def test_atm_slip_and_ocr_stars(self):
        text = "ANZ ATM 0231\nCENTRAL ST PERTH\n13/11/2026 22:05\nWITHDRAWAL $400.00\nEPNEOS GARD 47471234\n"
        r = parse_receipt_text(text, Path("r.jpg"))
        self.assertEqual((r.when, r.total, r.card_last4), (date(2026, 11, 13), Decimal("400.00"), "1234"))


@unittest.skipUnless(HAS_PDF, "pdfplumber / pypdfium2 / reportlab not installed")
class PdfTests(unittest.TestCase):
    def test_text_pdf_statement(self):
        import make_samples
        with tempfile.TemporaryDirectory() as d:
            path = make_samples.text_pdf(Path(d) / "s.pdf")
            txns, method = extract.statement_from_file(path)
        self.assertEqual(method, "text")
        self.assertEqual(len(txns), len(make_samples.STATEMENT_ROWS))
        branch = next(t for t in txns if "BRANCH" in t.description)
        self.assertEqual((branch.when, branch.amount), (date(2026, 11, 7), Decimal("-2000.00")))
        self.assertEqual(next(t for t in txns if "SALARY" in t.description).amount, Decimal("3000.00"))


@unittest.skipUnless(HAS_OCR, "Tesseract OCR not installed")
class OcrTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import make_samples
        cls.tmp = tempfile.TemporaryDirectory()
        cls.files = make_samples.make_all(Path(cls.tmp.name))

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_scanned_pdf(self):
        txns, method = extract.statement_from_file(self.files["scanned_pdf"])
        self.assertEqual(method, "ocr")
        self.assertEqual(len(txns), 8)
        self.assertIn(Decimal("-2000.00"), [t.amount for t in txns])

    def test_screenshots_light_and_dark(self):
        for key in ("screenshot", "screenshot_dark"):
            with self.subTest(key=key):
                txns, _ = extract.statement_from_file(self.files[key])
                self.assertEqual([t.amount for t in txns],
                                 [Decimal("-400.00"), Decimal("-62.35"), Decimal("-1500.00"), Decimal("200.00")])

    def test_receipt_photo(self):
        r = extract.receipt_from_file(self.files["receipt"])
        self.assertEqual((r.when, r.total), (date(2026, 11, 5), Decimal("57.70")))


if __name__ == "__main__":
    unittest.main()
