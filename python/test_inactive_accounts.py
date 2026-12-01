"""Tests for removing unused accounts. Run: python -m unittest -v test_inactive_accounts"""
import unittest
from datetime import date

import access_control as ac
import auth
import billing
import data_layer as dl
import inactive_accounts as ia
from test_access_control import World
from test_billing import CFG

URL = "https://miningmatch.example"
DAY = 24 * 3600
T0 = 1_800_000_000          # the first run: every account starts counting here
TWO_YEARS = T0 + 730 * DAY   # the inactivity limit is reached
REMOVE = TWO_YEARS + 30 * DAY


class FakeStorage:
    def __init__(self):
        self.deleted = []

    def delete(self, key):
        self.deleted.append(key)


class FailingMailer:
    def send(self, *a, **k):
        raise OSError("mail server down")


class InactiveAccounts(unittest.TestCase):
    def setUp(self):
        self.w = World()
        self.conn = self.w.conn
        self.out = auth.Outbox()
        self.files = FakeStorage()

    def tearDown(self):
        self.conn.close()

    def run_at(self, now, mailer=None):
        return ia.run(self.conn, mailer or self.out, URL, self.files, now=now,
                      inactive_days=730, warning_days=30)

    def to(self):
        return sorted(m["to"] for m in self.out.messages)

    def exists(self, table, id_):
        return self.conn.execute(f"SELECT 1 FROM {table} WHERE id = ?", (id_,)).fetchone() is not None

    def email_of(self, key):
        return self.conn.execute("SELECT email FROM users WHERE id = ?", (self.w.users[key],)).fetchone()["email"]

    # ------------------------------------------------------------------
    def test_first_run_only_starts_the_clock(self):
        result = self.run_at(T0)
        self.assertEqual(result["started"], 5)  # admin, two employers, two candidates
        self.assertEqual((result["warned"], self.out.messages), (0, []))
        # Even a database full of old accounts gets no warnings the day this is turned on.
        self.assertEqual(self.run_at(T0 + DAY)["warned"], 0)

    def test_warning_after_two_years_then_removal_after_thirty_days(self):
        self.run_at(T0)
        self.assertEqual(self.run_at(TWO_YEARS - DAY)["warned"], 0)
        result = self.run_at(TWO_YEARS)
        self.assertEqual(result["warned"], 4)
        self.assertEqual(self.to(), ["e1@example.com", "e2@example.com", "jordan@example.com", "sam@example.com"])
        self.assertEqual(result["admins_inactive"], ["admin@example.com"])  # listed, never emailed or removed
        jordan = next(m for m in self.out.messages if m["to"] == "jordan@example.com")
        self.assertIn("will be deleted on", jordan["subject"])
        self.assertIn("Hello Jordan,", jordan["body"])
        self.assertIn(f"{URL}/#/login", jordan["body"])
        alpha = next(m for m in self.out.messages if m["to"] == "e1@example.com")
        self.assertIn("will be closed on", alpha["subject"])
        self.assertIn("Alpha Mining", alpha["body"])
        self.assertIn("Hello Pat,", alpha["body"])

        # No second warning while one is pending, and nothing removed before the 30 days are up.
        self.assertEqual(self.run_at(REMOVE - DAY)["warned"], 0)
        self.assertEqual(len(self.out.messages), 4)
        self.assertTrue(self.exists("candidates", self.w.c1))

        result = self.run_at(REMOVE)
        self.assertEqual((result["candidates_deleted"], result["employers_closed"]), (2, 2))
        self.assertFalse(self.exists("candidates", self.w.c1))
        self.assertFalse(self.exists("users", self.w.users["c1"]))
        self.assertEqual(self.files.deleted, ["candidates/c1/doc1"])  # the uploaded file goes too
        self.assertTrue(ac.is_closed_email(self.email_of("e1")))
        company = self.conn.execute("SELECT company_name FROM employers WHERE id = ?", (self.w.e1,)).fetchone()
        self.assertEqual(company["company_name"], "Alpha Mining")  # business records stay
        self.assertTrue(self.exists("users", self.w.users["admin"]))
        log = [r["detail"] for r in self.w.audit(action="candidate.delete")]
        self.assertEqual(log, ["removed after 730 days without a login"] * 2)

        # Later runs leave the closed employers alone: no emails, no errors.
        self.run_at(REMOVE + 800 * DAY)
        self.assertNotIn("e1@example.com", [m["to"] for m in self.out.messages[4:]])

    def test_logging_in_cancels_the_warning_and_restarts_the_clock(self):
        self.run_at(T0)
        self.run_at(TWO_YEARS)
        with self.conn:
            dl.record_login(self.conn, self.w.users["c1"], TWO_YEARS + 5 * DAY)
        self.run_at(REMOVE)
        self.assertTrue(self.exists("candidates", self.w.c1))       # kept: they logged in
        self.assertFalse(self.exists("candidates", self.w.c2))      # removed: they didn't
        # Two years after that login, Jordan is warned again.
        before = len(self.out.messages)
        self.run_at(TWO_YEARS + 5 * DAY + 730 * DAY)
        self.assertEqual([m["to"] for m in self.out.messages[before:]], ["jordan@example.com"])

    def test_a_real_login_is_recorded(self):
        self.run_at(T0)
        self.run_at(TWO_YEARS)
        auth._start_session(self.conn, self.w.users["c1"], "candidate")
        row = self.conn.execute("SELECT warned_at, delete_after, last_login_at FROM account_activity WHERE user_id = ?",
                                (self.w.users["c1"],)).fetchone()
        self.assertEqual((row["warned_at"], row["delete_after"]), (None, None))
        self.assertGreater(row["last_login_at"], 0)

    def test_an_employer_who_owes_an_invoice_is_held_not_closed(self):
        self.w.unlock("c1", "e1")
        billing.record_hire(self.conn, CFG, self.out, URL, self.w.p["e1"], self.w.c1, "2026-12-15", 95000,
                            job_id=self.w.j1, today=date(2026, 12, 1))
        self.run_at(T0)
        self.run_at(TWO_YEARS)
        result = self.run_at(REMOVE)
        self.assertEqual([h["employer_id"] for h in result["held"]], [self.w.e1])
        self.assertIn("invoice", result["held"][0]["reason"])
        self.assertFalse(ac.is_closed_email(self.email_of("e1")))
        self.assertTrue(ac.is_closed_email(self.email_of("e2")))     # the other employer is closed as normal
        # Introductions and hires survive the hired candidate's own removal.
        self.assertFalse(self.exists("candidates", self.w.c1))
        hires = self.conn.execute("SELECT COUNT(*) FROM placements WHERE employer_id = ?", (self.w.e1,)).fetchone()[0]
        self.assertEqual(hires, 1)

    def test_a_failed_warning_is_tried_again_and_the_thirty_days_wait_for_it(self):
        self.run_at(T0)
        result = self.run_at(TWO_YEARS, mailer=FailingMailer())
        self.assertEqual((result["warned"], result["failed"]), (0, 4))
        self.run_at(TWO_YEARS + 30 * DAY)   # first successful warning only now
        self.assertEqual(len(self.out.messages), 4)
        self.run_at(TWO_YEARS + 59 * DAY)
        self.assertTrue(self.exists("candidates", self.w.c1))       # 30 days since the email, not since day 730
        self.run_at(TWO_YEARS + 60 * DAY)
        self.assertFalse(self.exists("candidates", self.w.c1))

    def test_accounts_already_closed_are_skipped(self):
        ac.close_employer(self.conn, self.w.p["admin"], self.w.e2, reason="asked by email")
        self.run_at(T0)
        self.run_at(TWO_YEARS)
        self.assertNotIn(self.email_of("e2"), self.to())
        self.assertEqual(self.run_at(REMOVE)["employers_closed"], 1)  # only Alpha

    def test_running_twice_the_same_day_changes_nothing_more(self):
        self.run_at(T0)
        self.run_at(TWO_YEARS)
        self.assertEqual(self.run_at(TWO_YEARS)["warned"], 0)
        self.assertEqual(len(self.out.messages), 4)
        first = self.run_at(REMOVE)
        second = self.run_at(REMOVE)
        self.assertEqual((first["candidates_deleted"], second["candidates_deleted"]), (2, 0))
        self.assertEqual((first["employers_closed"], second["employers_closed"]), (2, 0))

    def test_settings_from_the_environment(self):
        import os
        from unittest import mock
        with mock.patch.dict(os.environ, {"MM_INACTIVE_DAYS": "365", "MM_INACTIVE_WARNING_DAYS": "14"}):
            ia.run(self.conn, self.out, URL, self.files, now=T0)
            self.assertEqual(ia.run(self.conn, self.out, URL, self.files, now=T0 + 365 * DAY)["warned"], 4)
            ia.run(self.conn, self.out, URL, self.files, now=T0 + 379 * DAY)
        self.assertFalse(self.exists("candidates", self.w.c1))
        with mock.patch.dict(os.environ, {"MM_INACTIVE_DAYS": "nonsense"}):
            self.assertEqual(ia._setting("MM_INACTIVE_DAYS", 730), 730)


if __name__ == "__main__":
    unittest.main()
