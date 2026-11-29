import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

from statement_transfers import (
    extract_destination,
    group_by_destination,
    is_own_account,
    is_transfer,
    parse_amount,
    read_statement,
)

HERE = Path(__file__).parent


class ParseAmountTests(unittest.TestCase):
    def test_common_formats(self):
        self.assertEqual(parse_amount("1,234.50"), Decimal("1234.50"))
        self.assertEqual(parse_amount("-12.00"), Decimal("-12.00"))
        self.assertEqual(parse_amount("(12.00)"), Decimal("-12.00"))
        self.assertEqual(parse_amount("12.00 DR"), Decimal("-12.00"))
        self.assertEqual(parse_amount("12.00 CR"), Decimal("12.00"))
        self.assertEqual(parse_amount("$5"), Decimal("5"))

    def test_blank_or_garbage(self):
        self.assertIsNone(parse_amount(""))
        self.assertIsNone(parse_amount(None))
        self.assertIsNone(parse_amount("abc"))


class TransferDetectionTests(unittest.TestCase):
    def test_transfer_words(self):
        self.assertTrue(is_transfer("NETBANK TRANSFER TO A/C 4455667788"))
        self.assertTrue(is_transfer("OSKO PAYMENT 083-004 98765432"))
        self.assertTrue(is_transfer("PAYID TO alex@example.com"))

    def test_not_transfers(self):
        self.assertFalse(is_transfer("POS WOOLWORTHS 1234"))
        self.assertFalse(is_transfer("SALARY ACME PTY LTD"))


class DestinationTests(unittest.TestCase):
    def test_bsb_and_account(self):
        self.assertEqual(
            extract_destination("OSKO PAYMENT 083-004 98765432 Jane"),
            ("bsb:083004-98765432", "BSB 083-004 acct 98765432"),
        )

    def test_account_label(self):
        key, _ = extract_destination("NETBANK TRANSFER TO A/C 4455667788 Invoice 1042")
        self.assertEqual(key, "acct:4455667788")

    def test_iban(self):
        key, _ = extract_destination("EFT TO IBAN GB29NWBK60161331926819 ref cars")
        self.assertEqual(key, "iban:GB29NWBK60161331926819")

    def test_payid_email_is_case_insensitive(self):
        a, _ = extract_destination("PAYID TO Alex@Example.com REF rent")
        b, _ = extract_destination("PAYID TO alex@example.com REF groceries")
        self.assertEqual(a, b)

    def test_name_after_to(self):
        key, label = extract_destination("TO John Carter REF boat")
        self.assertEqual(key, "name:john carter")
        self.assertEqual(label, "John Carter")

    def test_fallback_uses_description(self):
        key, _ = extract_destination("TRANSFER something odd")
        self.assertTrue(key.startswith("desc:"))


class OwnAccountTests(unittest.TestCase):
    def test_account_number_ignores_separators(self):
        self.assertTrue(is_own_account("TRANSFER TO SAVINGS 063 000 87654321", ["063-000-87654321"]))

    def test_name_match(self):
        self.assertTrue(is_own_account("OSKO PAYMENT Jane Smith", ["Jane Smith"]))

    def test_no_match(self):
        self.assertFalse(is_own_account("PAY TO John Carter", ["Jane Smith", "12345678"]))

    def test_direct_debit_is_not_a_transfer(self):
        self.assertFalse(is_transfer("DIRECT DEBIT ENERGY CO"))


class ReadStatementTests(unittest.TestCase):
    def test_sample_file(self):
        transfers = read_statement(HERE / "sample_statement.csv", own_items=["063-000 12345678", "87654321", "Jane Smith"])
        self.assertEqual(len(transfers), 9)
        own = [t for t in transfers if t.own]
        self.assertEqual(len(own), 4)  # three savings transfers plus the OSKO payment to Jane Smith
        external = group_by_destination([t for t in transfers if not t.own and t.outgoing])
        totals = {g.label: g.total for g in external}
        self.assertEqual(totals["PayID alex.morgan@example.com"], Decimal("-1260.00"))
        self.assertEqual(totals["Account 4455667788"], Decimal("-300.00"))
        self.assertEqual(totals["John Carter"], Decimal("-150.00"))

    def test_debit_credit_columns_and_debits_positive(self):
        text = (
            "Date,Narrative,Debit,Credit\n"
            "01/10/2026,TRANSFER TO A/C 11223344,50.00,\n"
            "02/10/2026,TRANSFER FROM A/C 11223344,,20.00\n"
        )
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "s.csv"
            path.write_text(text, encoding="utf-8")
            transfers = read_statement(path)
        self.assertEqual([t.amount for t in transfers], [Decimal("-50.00"), Decimal("20.00")])

    def test_header_below_preamble(self):
        text = (
            "Bank of Somewhere\n"
            "Statement for period\n"
            "\n"
            "Date,Description,Amount\n"
            "2026-01-05,TFR TO 063-000 11112222,-99.00\n"
        )
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "s.csv"
            path.write_text(text, encoding="utf-8")
            transfers = read_statement(path)
        self.assertEqual(len(transfers), 1)
        self.assertEqual(transfers[0].destination_key, "bsb:063000-11112222")


if __name__ == "__main__":
    unittest.main()
