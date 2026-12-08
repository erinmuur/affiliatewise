"""Hand this quarter's payout emails to Superhuman as drafts.

Affiliatewise does not send anything and does not talk to Superhuman itself.
This tool renders, and a Claude session with the Superhuman connector creates
the draft — the same split creatorwise uses for its payment emails, so the
mail client's credentials stay with the person, not the app.

    ./venv/bin/python tools/draft_emails.py list
    ./venv/bin/python tools/draft_emails.py drafts > drafts.json
    ./venv/bin/python tools/draft_emails.py upload --url URL --file PATH
    ./venv/bin/python tools/draft_emails.py record --email X --draft-id Y

`list` is the human view: who gets which of the three emails, and who can't
be written to yet. `drafts` is the same thing as JSON for the model to pass
to `create_or_update_draft` — one object per affiliate, with `to`, `subject`,
`body`, and `attachment` where an invoice should go with it.

`upload` exists so an invoice's bytes never pass through the model: Superhuman
hands back an upload URL, and this POSTs the file straight from disk. Always
confirm with `get_draft` that the attachment arrived.

**Drafts, never sends.** Erin reads and sends every one. Nothing in this file
prints an affiliate's payment details; the email body carries none by
construction, and there is a test for that.
"""

import argparse
import json
import os
import sys
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

KIND_LABELS = {
    "have_payment_details": "confirm the attached invoice",
    "need_payment_details": "ask for bank details",
    "generates_own_invoice": "ask them for an invoice",
}


def _quarter(args):
    from models import Quarter

    if args.quarter:
        return Quarter.query.filter_by(label=args.quarter).one_or_none()
    return Quarter.query.order_by(Quarter.as_of.desc()).first()


def _candidates(quarter, only):
    """(writable, held) for one quarter.

    Writable is [(affiliate, subject, body, invoice_path_or_None)]. An
    affiliate whose email can't be written — a missing figure, no deal term —
    is held with the reason rather than sent something with a hole in it.
    """
    import invoices as invoices_lib
    import outreach
    from models import Affiliate

    writable, held = [], []
    for affiliate in Affiliate.query.order_by(Affiliate.name).all():
        if only and affiliate.email not in only:
            continue
        if affiliate.is_netted_away:
            continue
        if not affiliate.payable:
            continue

        try:
            subject, body = outreach.render(affiliate, quarter)
        except ValueError as e:
            held.append((affiliate, str(e)))
            continue

        attachment = None
        if outreach.wants_invoice_attached(affiliate.email_kind):
            attachment = _invoice_path(affiliate, quarter, invoices_lib)
            if attachment is None:
                held.append((
                    affiliate,
                    "the email attaches an invoice, but none has been "
                    "generated yet — run tools/generate_invoices.py --apply",
                ))
                continue

        writable.append((affiliate, subject, body, attachment))
    return writable, held


def _invoice_path(affiliate, quarter, invoices_lib):
    from models import Invoice

    record = (
        Invoice.query
        .filter_by(affiliate_id=affiliate.id, quarter_id=quarter.id)
        .order_by(Invoice.number.desc())
        .first()
    )
    if record is None or not record.filename:
        return None
    path = os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        "data", "invoices", quarter.label.replace(" ", "-"), record.filename,
    )
    return path if os.path.exists(path) else None


def cmd_list(args):
    import money

    from models import db  # noqa: F401

    quarter = _quarter(args)
    if quarter is None:
        print("no quarter imported yet")
        return 1

    only = {e.strip().lower() for e in args.only if e.strip()}
    writable, held = _candidates(quarter, only)

    print(f"\n{quarter.label} — {len(writable)} email(s) to draft, "
          f"{len(held)} held\n")
    for affiliate, _, _, attachment in writable:
        print(f"    {affiliate.name[:28]:30s} "
              f"{money.dollars(affiliate.payable_cents):>10s}  "
              f"{KIND_LABELS.get(affiliate.email_kind, affiliate.email_kind)}"
              f"{'  + invoice' if attachment else ''}")
    if held:
        print("\n  held:")
        for affiliate, reason in held:
            print(f"    {affiliate.name[:28]:30s} {reason}")
    print()
    return 0


def cmd_drafts(args):
    quarter = _quarter(args)
    if quarter is None:
        print(json.dumps({"error": "no quarter imported yet"}))
        return 1

    only = {e.strip().lower() for e in args.only if e.strip()}
    writable, held = _candidates(quarter, only)

    payload = {
        "quarter": quarter.label,
        "as_of": quarter.as_of.isoformat(),
        "drafts": [
            {
                "email": affiliate.email,
                "name": affiliate.name,
                "kind": affiliate.email_kind,
                "to": [affiliate.email],
                "subject": subject,
                "body": body,
                "attachment": attachment,
            }
            for affiliate, subject, body, attachment in writable
        ],
        "held": [
            {"email": affiliate.email, "name": affiliate.name, "reason": reason}
            for affiliate, reason in held
        ],
    }
    print(json.dumps(payload, indent=2))
    return 0


def cmd_upload(args):
    """POST a file's bytes to an upload URL Superhuman gave us.

    The point is that the bytes go from disk to Superhuman without passing
    through the model.
    """
    if not os.path.exists(args.file):
        print(f"no such file: {args.file}")
        return 1
    with open(args.file, "rb") as f:
        body = f.read()

    request = urllib.request.Request(
        args.url, data=body, method="PUT" if args.put else "POST",
        headers={"Content-Type": args.content_type,
                 "Content-Length": str(len(body))},
    )
    with urllib.request.urlopen(request, timeout=120) as response:
        print(f"{response.status} {os.path.basename(args.file)} "
              f"({len(body):,} bytes)")
    print("now call get_draft and confirm the file is in attachments[]")
    return 0


def cmd_record(args):
    """Note which email a payment last got, as creatorwise does."""
    from models import Affiliate, Payment, Quarter, db, UPCOMING

    quarter = _quarter(args)
    affiliate = Affiliate.query.filter_by(
        email=args.email.strip().lower()
    ).one_or_none()
    if affiliate is None or quarter is None:
        print("unknown affiliate or quarter")
        return 1

    payment = next(
        (p for p in affiliate.payments if p.quarter_id == quarter.id), None
    )
    if payment is None:
        payment = Payment(affiliate_id=affiliate.id, quarter_id=quarter.id,
                          status=UPCOMING)
        db.session.add(payment)
    payment.amount_cents = affiliate.payable_cents
    payment.draft_id = f"{affiliate.email_kind}:{args.draft_id}"
    db.session.commit()
    print(f"recorded {payment.draft_id} for {affiliate.name}")
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--quarter", help="quarter label; the latest by default")
    sub = ap.add_subparsers(dest="command", required=True)

    for name, handler in (("list", cmd_list), ("drafts", cmd_drafts)):
        p = sub.add_parser(name)
        p.add_argument("--only", action="append", default=[], metavar="EMAIL")
        p.set_defaults(handler=handler)

    p = sub.add_parser("upload")
    p.add_argument("--url", required=True)
    p.add_argument("--file", required=True)
    p.add_argument("--content-type", default="application/pdf")
    p.add_argument("--put", action="store_true",
                   help="use PUT instead of POST")
    p.set_defaults(handler=cmd_upload)

    p = sub.add_parser("record")
    p.add_argument("--email", required=True)
    p.add_argument("--draft-id", required=True)
    p.set_defaults(handler=cmd_record)

    args = ap.parse_args(argv)

    if args.command == "upload":
        return cmd_upload(args)

    import app as app_module

    with app_module.app.app_context():
        return args.handler(args)


if __name__ == "__main__":
    sys.exit(main())
