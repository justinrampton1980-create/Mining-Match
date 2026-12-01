"""Remove accounts nobody uses (Privacy Act APP 11.2: don't keep personal information you no longer need).

Run once a day by daily.py. Safe to run more than once a day.

1. An account with no login for INACTIVE_DAYS (default 730, about 2 years; MM_INACTIVE_DAYS) gets an
   email: "log in by <date> or your account will be removed".
2. If there is still no login WARNING_DAYS later (default 30; MM_INACTIVE_WARNING_DAYS), it is removed:
   - a candidate is deleted the same way as "Delete my account": profile, licences, work history and
     uploaded documents (and their files). Introductions, hires and invoices are kept as business records.
   - an employer is closed the same way as "Close account" (access_control.close_employer). It is held,
     and listed for an admin, while one of its invoices is unpaid or still to be issued.
   - admin accounts are never removed automatically; they are only listed.
3. Logging in (auth._insert_session -> data_layer.record_login) restarts the clock and cancels a warning.

An account the job sees for the first time starts counting from that day, so turning this on for an
existing database never warns anyone straight away. A warning that can't be emailed isn't recorded, so
it's tried again the next day and the 30 days only start once the email has gone.
"""
from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone as dt_timezone
from typing import Optional

import access_control as ac
import auth
import data_layer as dl

DAY = 24 * 3600
INACTIVE_DAYS = 730
WARNING_DAYS = 30


def _setting(name: str, default: int) -> int:
    try:
        value = int(os.environ.get(name, default))
    except ValueError:
        return default
    return value if value > 0 else default


def _local_date(ts: int) -> str:
    """'15 March 2027' in the business's time zone (MM_TIMEZONE, as reminders.py uses)."""
    name = os.environ.get("MM_TIMEZONE", "Australia/Brisbane")
    try:
        from zoneinfo import ZoneInfo
        tz = ZoneInfo(name)
    except Exception:
        tz = dt_timezone(timedelta(hours=10))
    d = datetime.fromtimestamp(ts, tz)
    return f"{d.day} {d:%B %Y}"


def _accounts(conn, where: str, params: tuple) -> list:
    return conn.execute(
        "SELECT u.id AS user_id, u.email, u.role, a.last_login_at, a.warned_at, a.delete_after, "
        "c.id AS candidate_id, c.name AS candidate_name, e.id AS employer_id, e.company_name, e.contact_name "
        "FROM account_activity a JOIN users u ON u.id = a.user_id "
        "LEFT JOIN candidates c ON c.user_id = u.id LEFT JOIN employers e ON e.user_id = u.id "
        f"WHERE {where} ORDER BY a.last_login_at, u.id", params).fetchall()


def _closed(row) -> bool:
    return ac.is_closed_email(row["email"])


def _warning(row, base_url: str, delete_after: int, inactive_days: int) -> tuple[str, str]:
    when = _local_date(delete_after)
    years = inactive_days / 365
    since = f"over {years:g} years" if years >= 1 else f"{inactive_days} days"
    login = f"{base_url}/#/login"
    if row["role"] == "candidate":
        first = (row["candidate_name"] or "").split(" ")[0] or "there"
        body = [
            f"Hello {first},",
            "",
            f"You haven't logged in to Mining Match for {since}. To protect your privacy, we remove accounts "
            "that aren't being used.",
            "",
            f"Your account will be deleted on {when}: your profile, licences, work history and uploaded documents.",
            "",
            f"To keep your account, just log in before then: {login}",
            "",
            "Want a copy of your information first? Log in and download it from your account page.",
            "If you're happy for the account to go, you don't need to do anything.",
            "",
            "Mining Match",
        ]
        return f"Your Mining Match account will be deleted on {when}", "\n".join(body)
    first = (row["contact_name"] or "").split(" ")[0] or "there"
    body = [
        f"Hello {first},",
        "",
        f"Nobody has logged in to the Mining Match account for {row['company_name']} for {since}. "
        "To protect privacy, we close accounts that aren't being used.",
        "",
        f"The account will be closed on {when}. Your sign-in, contact details, jobs, shortlists, notes and "
        "contact requests will be removed. Company details, introductions, hires and invoices are kept, "
        "as we must keep them for tax records.",
        "",
        f"To keep the account, just log in before then: {login}",
        "",
        "Mining Match",
    ]
    return f"Your Mining Match account will be closed on {when}", "\n".join(body)


def run(conn, mailer, base_url: str, storage=None, *, now: Optional[int] = None,
        inactive_days: Optional[int] = None, warning_days: Optional[int] = None) -> dict:
    """Warn, then remove, accounts nobody has logged in to. Returns what happened, for the daily job's output.

    storage: where uploaded files live (storage.LocalStorage); a deleted candidate's files are removed from it.
    """
    now = auth.clock() if now is None else now
    inactive_days = inactive_days or _setting("MM_INACTIVE_DAYS", INACTIVE_DAYS)
    warning_days = warning_days or _setting("MM_INACTIVE_WARNING_DAYS", WARNING_DAYS)
    base_url = base_url.rstrip("/")
    out = {"warned": 0, "failed": 0, "candidates_deleted": 0, "employers_closed": 0,
           "held": [], "admins_inactive": [], "started": 0}

    with conn:  # accounts seen for the first time start counting today
        out["started"] = conn.execute(
            "INSERT INTO account_activity (user_id, last_login_at) "
            "SELECT id, ? FROM users WHERE id NOT IN (SELECT user_id FROM account_activity)", (now,)).rowcount

    # 1. Remove accounts whose warning ran out with no login since.
    for row in _accounts(conn, "a.delete_after IS NOT NULL AND a.delete_after <= ?", (now,)):
        still_due = conn.execute("SELECT 1 FROM account_activity WHERE user_id = ? AND delete_after IS NOT NULL "
                                 "AND delete_after <= ?", (row["user_id"], now)).fetchone()
        if not still_due:  # they logged in a moment ago
            continue
        if row["role"] == "candidate" and row["candidate_id"]:
            keys = dl.delete_candidate(conn, row["candidate_id"])
            for key in keys:
                if storage is not None:
                    try:
                        storage.delete(key)
                    except Exception:  # the database row is gone; a stray file is not worth stopping for
                        pass
            ac.audit_allowed(conn, None, "candidate.delete", "candidate", row["candidate_id"],
                             f"removed after {inactive_days} days without a login")
            out["candidates_deleted"] += 1
        elif row["role"] == "employer" and row["employer_id"] and not _closed(row):
            try:
                ac.close_inactive_employer(conn, row["employer_id"],
                                           f"closed after {inactive_days} days without a login")
            except dl.DataError as exc:
                out["held"].append({"employer_id": row["employer_id"], "company": row["company_name"],
                                    "reason": str(exc)})
                continue
            with conn:
                conn.execute("UPDATE account_activity SET warned_at = NULL, delete_after = NULL WHERE user_id = ?",
                             (row["user_id"],))
            out["employers_closed"] += 1

    # 2. Warn accounts that have just passed the limit.
    cutoff = now - inactive_days * DAY
    for row in _accounts(conn, "a.warned_at IS NULL AND a.last_login_at <= ?", (cutoff,)):
        if row["role"] == "admin":
            out["admins_inactive"].append(row["email"])
            continue
        if _closed(row) or not (row["candidate_id"] or row["employer_id"]):
            continue
        delete_after = now + warning_days * DAY
        subject, body = _warning(row, base_url, delete_after, inactive_days)
        try:
            mailer.send(row["email"], subject, body)
        except Exception:
            out["failed"] += 1
            continue
        with conn:
            conn.execute("UPDATE account_activity SET warned_at = ?, delete_after = ? "
                         "WHERE user_id = ? AND warned_at IS NULL", (now, delete_after, row["user_id"]))
        out["warned"] += 1

    if out["warned"] or out["candidates_deleted"] or out["employers_closed"] or out["held"] or out["failed"]:
        ac.audit_allowed(conn, None, "accounts.inactive", None, None,
                         f"{out['warned']} warned, {out['candidates_deleted']} candidates deleted, "
                         f"{out['employers_closed']} employers closed, {len(out['held'])} held"
                         + (f", {out['failed']} emails failed" if out["failed"] else ""))
    return out
