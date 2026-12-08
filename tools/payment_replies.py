#!/usr/bin/env python
"""Turn an affiliate's emailed reply into their payment details, invoice and
thank-you draft.

Driven by the daily `affiliatewise-payments` task, which finds the replies in
Superhuman and pipes each body in here. The three steps Erin asked for:

    awaiting   who has been emailed and still owes us details
    record     one reply -> PayoutDetails (+ their invoice)
    thanks     the reply drafts, as JSON for the Superhuman connector

**The banking block is stored verbatim, never parsed into columns.** The 32
rows already on file arrive in 29 different shapes — "Account #", "Account
Number", "Account:", IBAN and BIC, a UK sort code, a Hong Kong branch code,
an intermediary bank, three spellings of PayPal and one paypal.me link. Any
attempt to split those into fields would eventually put a BIC where a routing
number goes, and the invoice prints the block as it came. So this tool finds
where the banking block starts and keeps the rest as written.

That is also why the model never retypes anything: the reply body is piped in
on stdin and the digits go from the pipe to the database without being
rewritten. A wrong digit here is money sent to the wrong account.

Nothing is written without `--apply`, and the preview masks every long digit
run. Nothing is ever sent: `thanks` emits drafts.
"""

import argparse
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import invoices  # noqa: E402
import money  # noqa: E402
import outreach  # noqa: E402

# Where a banking block starts. Deliberately broad on the left and anchored at
# a line start, because these arrive as a labelled block under the prose.
BANK_CUES = re.compile(
    r"^\s*(?:"
    r"bank(?:\s*name)?\b|account\b|acct\b|routing\b|iban\b|bic\b|swift\b"
    r"|sort\s*code\b|branch\s*code\b|paypal\b|beneficiary\b|payee\b"
    r")",
    re.I,
)
# A line that is only a label we asked for, with no value yet.
FIELD = {
    # "Pay To:" is an invoice's own label for the payee, and the name sits on
    # the line beneath it. It is read as the billing name because that is
    # exactly what it is -- who the money goes to, which on a company's
    # invoice is the company, not the affiliate's own name.
    "name": re.compile(r"^\s*(?:(?:full\s*)?name\b[^:]*|pay\s*to)\s*:?\s*(.*)$", re.I),
    "address": re.compile(r"^\s*(?:personal\s*or\s*business\s*)?address\b[^:]*:?\s*(.*)$", re.I),
    "phone": re.compile(r"^\s*(?:personal\s*or\s*business\s*)?phone\b[^:]*:?\s*(.*)$", re.I),
}
# Where the quoted original begins.
QUOTED = re.compile(
    r"^\s*(?:>|On .+ wrote:|-+\s*Original Message|From:\s|_{5,})", re.I
)
# PayPal often arrives mid-sentence rather than as a labelled block --
# "Easiest is PayPal: jo@example.com" -- so it gets its own fallback. It
# needs an address or a paypal.me link after it, so "I don't use PayPal"
# doesn't match.
# A paypal.me or paypal.com payment link stands on its own -- the word
# "paypal" is inside the URL, so it needs no label in front of it.
PAYPAL_LINK = re.compile(
    r"(https?://(?:www\.)?paypal\.(?:me|com)/\S+)", re.I
)
PAYPAL_INLINE = re.compile(
    r"pay\s*pal\b[^\n]{0,24}?[:\s]\s*([\w.+-]+@[\w.-]+\.\w+)", re.I
)
PROCESSED = "payment-replies.json"


# A number as it might be written: optional country letters, then digits in
# one run or in groups separated by spaces or hyphens.
_NUMBERISH = re.compile(r"[A-Za-z]{0,2}\d(?:[\d \-]*\d)?")


def mask(text):
    """Account identifiers down to their last four digits, for printing.

    Two shapes, because the first European invoice exposed the gap: a
    contiguous run of five or more digits, and digits written in groups --
    an IBAN as "FR00 1111 2222 3333 ..." -- where eight or more add up
    across the groups. The old rule only caught the first, so an IBAN
    printed in full.

    Six digits or fewer in groups stay readable: that is a sort code
    (09-01-28) or a quarter ("Q3 2026"), not an account. A SWIFT/BIC has
    too few digits to match at all, which is right -- it identifies a bank
    branch, and Erin needs to see it to check the details are the ones she
    meant.

    This is only ever used for a preview a person reads. Nothing here makes
    it safe to log, export or email a value: don't.
    """
    def hide(match):
        token = match.group()
        digits = re.sub(r"\D", "", token)
        longest = max((len(run) for run in re.findall(r"\d+", token)), default=0)
        if longest >= 5 or len(digits) >= 8:
            return "•" * 4 + digits[-4:]
        return token

    return _NUMBERISH.sub(hide, text or "")


def strip_quoted(body):
    """The affiliate's own words: everything above the quoted original."""
    out = []
    for line in (body or "").splitlines():
        if QUOTED.match(line):
            break
        out.append(line)
    return "\n".join(out)


def parse(body, strip_reply=True):
    """{name, address, phone, bank_details} from one reply, or {} if it has
    no recognisable banking block.

    Returning nothing is the right answer for "thanks, will send Monday" — a
    held reply is reported, never guessed at.

    `strip_reply` cuts the quoted original off an email, which is what keeps
    our own ask's bare labels from being read back as the answer. Pass False
    for text that is not a reply: an invoice PDF's "From:" header looks
    exactly like a quoted-reply marker, and cutting there threw away the
    bank block underneath it.
    """
    unquoted = strip_quoted(body) if strip_reply else (body or "")
    lines = [l.rstrip() for l in unquoted.splitlines()]
    start = next((i for i, l in enumerate(lines) if BANK_CUES.match(l)), None)
    if start is None:
        # No labelled block. A PayPal address written into a sentence is
        # still complete payment details, and 8 of the 32 on file are PayPal.
        for pattern in (PAYPAL_LINK, PAYPAL_INLINE):
            hit = pattern.search(unquoted)
            if hit:
                return {"bank_details": f"PayPal: {hit.group(1)}"}
        return {}

    # The identity fields are looked for across the whole reply, not just
    # above the banking block. Erin's ask lists them first, but people answer
    # in their own order: one reply put the account and routing numbers at the
    # top and the name, address and phone underneath, which left billing_name
    # blank and the affiliate one field short of an invoice.
    found = {}
    identity_lines = set()
    for i, line in enumerate(lines):
        for key, pattern in FIELD.items():
            if key in found:
                continue
            m = pattern.match(line)
            if m:
                value = m.group(1).strip()
                # "Full Name associated with bank account" on its own line
                # means the value is on the next one.
                if not value and i + 1 < len(lines):
                    value = lines[i + 1].strip()
                    if value:
                        identity_lines.add(i + 1)
                if value:
                    found[key] = value
                    identity_lines.add(i)

    # Those lines have columns of their own, so they don't belong in the
    # verbatim banking block as well. Everything else is kept exactly as sent.
    block = [l for i, l in enumerate(lines)
             if i >= start and l.strip() and i not in identity_lines]
    # Drop a trailing sign-off ("Thanks!", "Best, Jo") that follows the block.
    while block and len(block[-1]) < 40 and not BANK_CUES.match(block[-1]) \
            and not re.search(r"\d|@", block[-1]):
        block.pop()
    if not block:
        return {}

    found["bank_details"] = "\n".join(block)
    return found


def _processed_path(app):
    """Beside the database, so it travels with the data and never the repo."""
    from datasync import db_path

    with app.app_context():
        return os.path.join(os.path.dirname(db_path()), PROCESSED)


def _processed(app):
    path = _processed_path(app)
    if not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _mark(app, message_id, email):
    if not message_id:
        return
    seen = _processed(app)
    seen[message_id] = email
    path = _processed_path(app)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(seen, f, indent=2, sort_keys=True)


def _quarter(label=None):
    from models import Quarter

    if label:
        return Quarter.query.filter_by(label=label).one_or_none()
    return Quarter.query.order_by(Quarter.as_of.desc()).first()


def cmd_awaiting(args):
    """Who has been emailed for this quarter and still owes us details.

    The daily scan uses this as its worklist: these are the senders whose
    replies matter.
    """
    from models import Affiliate

    quarter = _quarter(args.quarter)
    if quarter is None:
        print(json.dumps({"error": "no quarter imported yet"}))
        return 1

    waiting = []
    for a in Affiliate.query.all():
        if not a.payable or a.self_invoices:
            continue
        if a.payout and a.payout.is_complete:
            continue
        waiting.append({
            "affiliate_id": a.id,
            "name": a.name,
            "email": a.email,
            "owed": money.plain(a.payable_cents),
        })
    print(json.dumps({"quarter": quarter.label,
                      "processed_message_ids": sorted(_processed(args._app)),
                      "awaiting": waiting}, indent=2))
    return 0


def cmd_record(args):
    """One reply, read on stdin, into that affiliate's payment details."""
    from models import Affiliate, PayoutDetails, db

    body = sys.stdin.read()
    # Any address they write from, not just the primary: one affiliate
    # replies from a second one (models.AffiliateEmail).
    try:
        affiliate = Affiliate.find_by_address(args.email)
    except LookupError as clash:
        print(f"held: {clash}")
        return 1
    if affiliate is None:
        print(f"held: {args.email} is not an affiliate on file")
        return 1

    if args.message_id and args.message_id in _processed(args._app):
        print(f"already recorded: message {args.message_id}")
        return 0

    fields = parse(body, strip_reply=not getattr(args, "not_a_reply", False))
    if not fields:
        print(f"held: no banking block found in {affiliate.name}'s reply — "
              f"it may just be an acknowledgement. Nothing written.")
        return 1

    details = affiliate.payout or PayoutDetails(affiliate_id=affiliate.id)
    before = bool(details.bank_details)

    print(f"  {affiliate.name} <{affiliate.email}>")
    for key, column in (("name", "billing_name"), ("address", "address"),
                        ("phone", "phone")):
        if fields.get(key):
            print(f"    {column:14} {mask(fields[key])}")
    print(f"    {'bank_details':14} "
          f"{mask(fields['bank_details']).splitlines()[0]}")
    for line in mask(fields["bank_details"]).splitlines()[1:]:
        print(f"    {'':14} {line}")
    if before:
        print("    (replaces details already on file)")

    if not args.apply:
        print("\n  dry run — nothing written. Re-run with --apply.")
        return 0

    if fields.get("name"):
        details.billing_name = fields["name"]
        if not details.payee:
            details.payee = fields["name"]
    if fields.get("address"):
        details.address = fields["address"]
    if fields.get("phone"):
        details.phone = fields["phone"]
    details.bank_details = fields["bank_details"]
    if details.affiliate_id is None:
        details.affiliate_id = affiliate.id
    db.session.add(details)
    db.session.commit()
    _mark(args._app, args.message_id, affiliate.email)
    print(f"\n  saved. payment_ready={bool(affiliate.payout_ready)}")

    if affiliate.payout_ready and not args.no_invoice:
        path = _make_invoice(affiliate, _quarter(args.quarter))
        print(f"  invoice: {path}" if path else "  invoice: not issued")
    return 0


def _make_invoice(affiliate, quarter):
    """Their invoice PDF, issued now that we hold details for them.

    This raises an invoice the same way tools/generate_invoices.py does, and
    must keep doing so: writing the PDF alone leaves it orphaned. The number
    goes into the document, an `Invoice` row records it, and the affiliate's
    `last_invoice_number` advances. Without the row, `draft_emails.py` can't
    find the file -- it looks the invoice up in the database, not on disk --
    so every affiliate whose details arrived by reply would be held with
    "no invoice has been generated yet" while the PDF sat right there.
    """
    import generate_invoices
    from models import Invoice, db

    ok, reason = invoices.can_issue(affiliate)
    if not ok:
        print(f"  no invoice: {reason}")
        return None

    number = invoices.next_number(affiliate)
    spec = invoices.spec(affiliate, quarter, number=number)
    out_dir = os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        "data", "invoices", quarter.label.replace(" ", "-"),
    )
    path = generate_invoices.render(
        spec, out_dir, invoices.filename(affiliate, quarter)
    )

    db.session.add(Invoice(
        affiliate_id=affiliate.id,
        quarter_id=quarter.id,
        number=number,
        amount_cents=affiliate.payable_cents,
        filename=os.path.basename(path),
    ))
    affiliate.payout.last_invoice_number = number
    db.session.commit()
    return path


def cmd_thanks(args):
    """The thank-you drafts, as JSON for the Superhuman connector.

    One per affiliate whose details arrived **by reply** — not everyone whose
    details happen to be on file. Without that scope this drafts a
    "thanks for sending!" to the eleven whose details came from the Q3
    spreadsheet and who have sent nothing.

    Replies go in the affiliate's own thread, never under a new subject.
    """
    from models import Affiliate

    quarter = _quarter(args.quarter)
    only = {e.strip().lower() for e in args.only if e.strip()}
    replied = {e.lower() for e in _processed(args._app).values()}
    out = []
    for a in Affiliate.query.all():
        if only:
            if a.email.lower() not in only:
                continue
        elif a.email.lower() not in replied:
            continue
        if not a.payout_ready or not a.payable:
            continue
        path = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            "data", "invoices", quarter.label.replace(" ", "-"),
            invoices.filename(a, quarter) + ".pdf",
        )
        body, cc = outreach.thanks(a)
        out.append({
            "email": a.email,
            "name": a.name,
            "to": [a.email],
            "cc": cc,
            "reply_in_thread": True,
            "body": body,
            "paypal": bool(a.payout and a.payout.is_paypal),
            "attachment": path if os.path.exists(path) else None,
        })
    print(json.dumps({"quarter": quarter.label if quarter else None,
                      "drafts": out}, indent=2))
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--quarter", help="quarter label; the latest by default")
    sub = ap.add_subparsers(dest="command", required=True)

    p = sub.add_parser("awaiting")
    p.set_defaults(handler=cmd_awaiting)

    p = sub.add_parser("record")
    p.add_argument("--email", required=True, help="the sender's address")
    p.add_argument("--message-id", help="so a reply isn't recorded twice")
    p.add_argument("--apply", action="store_true")
    p.add_argument("--not-a-reply", action="store_true",
                   help="the text is not an email reply (an invoice PDF, say), "
                        "so don't cut it at what looks like a quoted original")
    p.add_argument("--no-invoice", action="store_true",
                   help="save the details but don't issue the invoice")
    p.set_defaults(handler=cmd_record)

    p = sub.add_parser("thanks")
    p.add_argument("--only", action="append", default=[], metavar="EMAIL")
    p.set_defaults(handler=cmd_thanks)

    args = ap.parse_args(argv)

    import app as app_module

    args._app = app_module.app
    with app_module.app.app_context():
        return args.handler(args)


if __name__ == "__main__":
    raise SystemExit(main())
