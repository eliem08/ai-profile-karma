import argparse
import csv
import os
import sys
from collections import defaultdict

from .core import LAWS, exposure_score, request_letter, scan_path
from .requests_log import Log, send_letter


def build_parser():
    ap = argparse.ArgumentParser(prog="ai-profile-karma", description="See what an AI could know about you.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("scan")
    s.add_argument("path")
    s.add_argument("--evidence", type=int, default=2, help="snippets shown per category")
    l = sub.add_parser("letter")
    l.add_argument("--vendor", required=True)
    l.add_argument("--law", choices=sorted(LAWS), default="gdpr")
    l.add_argument("--action", choices=["access", "correct", "delete"], default="delete")
    l.add_argument("--name", required=True)
    l.add_argument("--email", required=True)
    l.add_argument("--categories", nargs="*")
    store = os.environ.get("AI_PROFILE_KARMA_STORE", "requests.json")
    rs = sub.add_parser("request-send", help="email the letter to the company and start the deadline clock")
    rs.add_argument("--vendor", required=True)
    rs.add_argument("--to", required=True, help="the company's privacy or data-protection email address")
    rs.add_argument("--law", choices=sorted(LAWS), default="gdpr")
    rs.add_argument("--action", choices=["access", "correct", "delete"], default="delete")
    rs.add_argument("--name", required=True)
    rs.add_argument("--email", required=True, help="your email: copied on the letter, and replies go here")
    rs.add_argument("--categories", nargs="*")
    rs.add_argument("--record-only", action="store_true", help="you sent it yourself; just track the deadline")
    rs.add_argument("--store", default=store)
    rl = sub.add_parser("requests", help="every request and its deadline")
    rl.add_argument("--store", default=store)
    ru = sub.add_parser("request-update", help="record the company's answer, an extension, or close it")
    ru.add_argument("id")
    ru.add_argument("status", choices=["answered", "extended", "closed"])
    ru.add_argument("--note", default="")
    ru.add_argument("--store", default=store)
    rr = sub.add_parser("reminders", help="what is due within a week or overdue, and what to do next")
    rr.add_argument("--store", default=store)
    return ap


def _run(argv=None):
    ap = build_parser()
    a = ap.parse_args(argv)

    if a.cmd in ("request-send", "requests", "request-update", "reminders"):
        return _requests(a)
    if a.cmd == "letter":
        print(request_letter(a.vendor, a.law, a.action, a.name, a.email, a.categories))
        return 0
    findings = scan_path(a.path)
    rep = exposure_score(findings)
    print(f"Exposure score: {rep['score']}/100 ({rep['level']}) - {rep['distinct_facts']} distinct facts")
    grouped = defaultdict(list)
    for f in findings:
        grouped[f.category].append(f)
    for cat, items in sorted(grouped.items(), key=lambda kv: -max(i.weight for i in kv[1])):
        print(f"\n[{cat}] {len(items)} mention(s)")
        for f in items[: a.evidence]:
            print(f"  - {f.kind}: {f.snippet}")
    return 0


def _requests(a) -> int:
    from datetime import date

    log = Log(a.store)
    if a.cmd == "request-send":
        letter = request_letter(a.vendor, a.law, a.action, a.name, a.email, a.categories)
        subject = letter.splitlines()[3].removeprefix("Subject: ")
        if a.record_only:
            how, mid = "recorded (sent by you)", ""
        else:
            mid, how = send_letter(letter, subject, a.to, a.email), "emailed"
        item = log.add(a.vendor, a.to, a.law, a.action, date.today(), how, mid)
        log.save()
        print(f"{item['id']}: {a.action} request to {a.vendor} {how}; answer due by {item['due']}")
    elif a.cmd == "requests":
        for it in log.items:
            left = log.days_left(it)
            when = f"{left} day(s) left" if left >= 0 else f"{-left} day(s) OVERDUE"
            state = when if it["status"] == "waiting" else it["status"]
            print(
                f"{it['id']}  {it['vendor']:<22}{it['law'].upper():<5}{it['action']:<8}sent {it['sent']}  "
                f"due {it['due']}  {state}"
            )
        if not log.items:
            print("no requests yet: request-send starts one")
    elif a.cmd == "request-update":
        it = log.update(a.id, a.status, a.note)
        log.save()
        print(f"{it['id']}: {a.status}" + (f"; new deadline {it['due']}" if a.status == "extended" else ""))
    else:
        due = log.reminders()
        for it, text in due:
            print(f"{it['id']}  {text}")
        if not due:
            print("nothing due this week")
        return 1 if any(t.startswith("OVERDUE") for _, t in due) else 0
    return 0


def main(argv=None):
    """Run the CLI; a bad input file or argument exits 2 with a one-line error instead of a traceback.

    Set AGENT_ECONOMY_DEBUG=1 to see the full traceback.
    """
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    try:
        return _run(argv)
    except (OSError, ValueError, KeyError, csv.Error) as e:
        if os.environ.get("AGENT_ECONOMY_DEBUG"):
            raise
        msg = e.args[0] if isinstance(e, KeyError) and e.args else e
        print(f"error: {msg}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
