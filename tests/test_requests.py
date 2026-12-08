"""Sending requests by email and tracking their legal deadlines (no network)."""

import contextlib
import io
import os
import tempfile
import unittest
from datetime import date
from typing import ClassVar
from unittest import mock

from ai_profile_karma.__main__ import main
from ai_profile_karma.requests_log import Log, add_months, due_date, send_letter

SMTP_ENV = {
    "SMTP_HOST": "smtp.example.com",
    "SMTP_USER": "karma@example.com",
    "SMTP_PASSWORD": "pw",
    "SMTP_FROM": "karma@example.com",
}


class FakeSMTP:
    sent: ClassVar[list] = []

    def __init__(self, host, port, timeout):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def starttls(self):
        pass

    def login(self, user, pw):
        pass

    def send_message(self, msg):
        FakeSMTP.sent.append(msg)


class DeadlineTests(unittest.TestCase):
    def test_calendar_month_and_45_days(self):
        self.assertEqual(add_months(date(2026, 1, 31), 1), date(2026, 2, 28))  # no 31 February
        self.assertEqual(due_date("gdpr", date(2026, 3, 15)), date(2026, 4, 15))
        self.assertEqual(due_date("gdpr", date(2026, 3, 15), extended=True), date(2026, 6, 15))
        self.assertEqual(due_date("ccpa", date(2026, 3, 15)), date(2026, 4, 29))
        self.assertEqual(due_date("ccpa", date(2026, 3, 15), extended=True), date(2026, 6, 13))

    def test_reminders_and_one_extension(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = Log(os.path.join(tmp, "r.json"))
            a = log.add("Acme AI", "privacy@acme.example", "gdpr", "delete", date(2026, 3, 1), "emailed")
            log.add("Beta Bot", "dpo@beta.example", "ccpa", "access", date(2026, 3, 20), "emailed")
            due = log.reminders(today=date(2026, 4, 3))
            self.assertEqual(len(due), 1)
            self.assertIn("OVERDUE by 2 day(s)", due[0][1])
            self.assertIn("data protection authority", due[0][1])
            log.update(a["id"], "extended", "they asked for more time", today=date(2026, 3, 25))
            self.assertEqual(a["due"], "2026-06-01")
            with self.assertRaisesRegex(ValueError, "already extended"):
                log.update(a["id"], "extended")
            log.update(a["id"], "answered")
            self.assertEqual(log.reminders(today=date(2026, 7, 1))[0][0]["vendor"], "Beta Bot")


class SendTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = os.path.join(self.tmp.name, "r.json")
        FakeSMTP.sent = []
        self.net = mock.patch("smtplib.SMTP", side_effect=AssertionError("no network"))
        self.net.start()

    def tearDown(self):
        self.net.stop()
        self.tmp.cleanup()

    def cli(self, *argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = main([*argv, "--store", self.store])
        return code, out.getvalue()

    def test_send_copies_the_person_and_starts_the_clock(self):
        with mock.patch.dict(os.environ, SMTP_ENV), mock.patch("ai_profile_karma.requests_log.smtplib.SMTP", FakeSMTP):
            code, out = self.cli(
                "request-send",
                "--vendor",
                "Acme AI",
                "--to",
                "privacy@acme.example",
                "--name",
                "Jane Doe",
                "--email",
                "jane@example.com",
                "--law",
                "ccpa",
            )
        self.assertEqual(code, 0, out)
        self.assertIn("R001: delete request to Acme AI emailed; answer due by", out)
        msg = FakeSMTP.sent[0]
        self.assertEqual(
            (msg["To"], msg["Cc"], msg["Reply-To"]), ("privacy@acme.example", "jane@example.com", "jane@example.com")
        )
        self.assertIn("California Consumer Privacy Act", msg.get_content())
        _, out = self.cli("requests")
        self.assertIn("45 day(s) left", out)

    def test_failures_record_nothing(self):
        with mock.patch.dict(os.environ, {"SMTP_HOST": ""}):
            code, _ = self.cli(
                "request-send", "--vendor", "A", "--to", "p@a.example", "--name", "J", "--email", "j@x.example"
            )
        self.assertEqual(code, 2)
        self.assertEqual(self.cli("requests")[1].strip(), "no requests yet: request-send starts one")
        with self.assertRaisesRegex(ValueError, "not an email"):
            send_letter("x", "s", "not-an-address", "j@x.example", env=SMTP_ENV, smtp=FakeSMTP)

        class Down(FakeSMTP):
            def send_message(self, msg):
                raise OSError("connection refused")

        with self.assertRaisesRegex(ValueError, "NOT sent"):
            send_letter("x", "s", "p@a.example", "j@x.example", env=SMTP_ENV, smtp=Down)

    def test_record_only_and_update(self):
        code, _ = self.cli(
            "request-send",
            "--vendor",
            "A",
            "--to",
            "p@a.example",
            "--name",
            "J",
            "--email",
            "j@x.example",
            "--record-only",
        )
        self.assertEqual(code, 0)
        self.assertEqual(self.cli("request-update", "R001", "answered", "--note", "data deleted")[0], 0)
        self.assertEqual(self.cli("reminders")[1].strip(), "nothing due this week")
        self.assertEqual(self.cli("request-update", "R009", "closed")[0], 2)


if __name__ == "__main__":
    unittest.main()
