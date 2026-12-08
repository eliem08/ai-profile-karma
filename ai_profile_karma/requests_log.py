"""Send data requests by email and keep track of the legal deadline for each answer.

- `request-send` emails the letter (SMTP_HOST, SMTP_PORT, SMTP_USER, SMTP_PASSWORD, SMTP_FROM) to the company's
  privacy address, copies the person (proof of sending) and asks for replies to go to them. `--record-only`
  logs a letter the person sent some other way instead.
- Deadlines: GDPR, one calendar month from receipt (Article 12(3)), extendable by two further months when the
  company says so; CCPA, 45 days, extendable once by 45 more. The day sent counts as the day received.
- `requests` lists them with days left; `reminders` lists what is due within a week or overdue, with the next
  step. `request-update` marks a request answered, extended or closed.

This tracks dates; it is not legal advice. Check the deadline rules that apply to your case.
"""

from __future__ import annotations

import calendar
import json
import os
import re
import smtplib
from datetime import date, timedelta
from email.message import EmailMessage
from email.utils import make_msgid

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
NEXT_STEP = {
    "gdpr": "complain to your data protection authority (for example the ICO in the UK or the CNIL in France)",
    "ccpa": "complain to the California Privacy Protection Agency or the California Attorney General",
}


def add_months(d: date, months: int) -> date:
    y, m = divmod(d.month - 1 + months, 12)
    y, m = d.year + y, m + 1
    return date(y, m, min(d.day, calendar.monthrange(y, m)[1]))


def due_date(law: str, sent: date, extended: bool = False) -> date:
    if law == "gdpr":
        return add_months(sent, 3 if extended else 1)
    return sent + timedelta(days=90 if extended else 45)


class Log:
    def __init__(self, path: str):
        self.path = path
        try:
            with open(path, encoding="utf-8") as fh:
                doc = json.load(fh)
        except FileNotFoundError:
            doc = {}
        if not isinstance(doc, dict):
            raise ValueError(f"{path}: not a request log")
        self.items: list[dict] = list(doc.get("requests", []))

    def save(self):
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump({"requests": self.items}, fh, indent=2)
        os.replace(tmp, self.path)

    def add(self, vendor, to, law, action, sent: date, how: str, message_id: str = "") -> dict:
        rid = f"R{len(self.items) + 1:03d}"
        item = {
            "id": rid,
            "vendor": vendor,
            "to": to,
            "law": law,
            "action": action,
            "sent": sent.isoformat(),
            "due": due_date(law, sent).isoformat(),
            "status": "waiting",
            "how": how,
            "message_id": message_id,
            "notes": [],
        }
        self.items.append(item)
        return item

    def get(self, rid: str) -> dict:
        for it in self.items:
            if it["id"] == rid:
                return it
        raise ValueError(f"no request {rid!r}")

    def update(self, rid: str, status: str, note: str = "", today: date | None = None) -> dict:
        it = self.get(rid)
        if status == "extended":
            if it.get("extended"):
                raise ValueError(f"{rid} was already extended once")
            it["extended"] = True
            it["due"] = due_date(it["law"], date.fromisoformat(it["sent"]), extended=True).isoformat()
            status = "waiting"
        it["status"] = status
        if note:
            it["notes"].append(f"{(today or date.today()).isoformat()}: {note}")
        return it

    def days_left(self, it: dict, today: date | None = None) -> int:
        return (date.fromisoformat(it["due"]) - (today or date.today())).days

    def reminders(self, today: date | None = None, within: int = 7) -> list[tuple[dict, str]]:
        out = []
        for it in self.items:
            if it["status"] != "waiting":
                continue
            left = self.days_left(it, today)
            if left < 0:
                out.append(
                    (
                        it,
                        f"OVERDUE by {-left} day(s): {it['vendor']} has not answered; next step: "
                        f"{NEXT_STEP[it['law']]}",
                    )
                )
            elif left <= within:
                out.append((it, f"due in {left} day(s) ({it['due']}): no answer from {it['vendor']} yet"))
        return out


def send_letter(letter: str, subject: str, to: str, person_email: str, env=None, smtp=None) -> str:
    """Email the letter; the person is copied and replies go to them. Returns the Message-ID."""
    env = os.environ if env is None else env
    host = env.get("SMTP_HOST", "")
    if not host:
        raise ValueError("set SMTP_HOST (and SMTP_USER, SMTP_PASSWORD, SMTP_FROM) to send, or use --record-only")
    for addr in (to, person_email):
        if not EMAIL_RE.match(addr or ""):
            raise ValueError(f"{addr!r} is not an email address")
    msg = EmailMessage()
    msg["From"] = env.get("SMTP_FROM") or env.get("SMTP_USER", "")
    msg["To"], msg["Cc"], msg["Reply-To"], msg["Subject"] = to, person_email, person_email, subject
    msg["Message-ID"] = make_msgid(domain=(msg["From"].split("@")[-1] or "localhost"))
    msg.set_content(letter)
    try:
        with (smtp or smtplib.SMTP)(host, int(env.get("SMTP_PORT", "587")), timeout=30) as s:
            s.starttls()
            if env.get("SMTP_USER"):
                s.login(env["SMTP_USER"], env.get("SMTP_PASSWORD", ""))
            s.send_message(msg)
    except (OSError, smtplib.SMTPException) as e:
        raise ValueError(f"the email was NOT sent ({e}); nothing was recorded") from None
    return msg["Message-ID"]
