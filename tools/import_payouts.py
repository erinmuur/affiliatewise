"""Load affiliates' payment details from Erin's payout CSV.

    ./venv/bin/python tools/import_payouts.py payout_details.csv
    ./venv/bin/python tools/import_payouts.py payout_details.csv --apply

Dry run unless `--apply`, like every importer here. Columns: Name, Email,
Last Invoice #, Billing Name, Address, Phone, Payee, Bank Details.

Matching is on **lowercased email**, then an exact full-name match when the
row has no address. A row that matches nobody, or more than one person, is
held and reported — a first name never counts.

**Account numbers never reach the terminal.** The preview shows bank details
masked to their last four digits, the same as the dashboard does, so a dry run
can be read over someone's shoulder. The real value goes into the database and
onto an invoice, nowhere else.

The `Quarter` column is ignored: it records which quarter the last invoice was
for, which Affiliatewise derives from the quarter itself.
"""

import argparse
import csv
import os
import re
import sys
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

FIELDS = {
    "billing name": "billing_name",
    "address": "address",
    "phone": "phone",
    "payee": "payee",
    "bank details": "bank_details",
}
IGNORED = {"quarter", "name", "email", "last invoice #"}


def mask(text):
    """Every run of 5+ digits reduced to its last four."""
    if not text:
        return ""
    return re.sub(
        r"\d{5,}", lambda m: "•" * max(0, len(m.group(0)) - 4) + m.group(0)[-4:],
        text,
    )


def read(path):
    with open(path, newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        names = [(h or "").strip() for h in (reader.fieldnames or [])]
        rows = []
        for n, raw in enumerate(reader, start=2):
            row = {(k or "").strip(): (v or "").strip()
                   for k, v in raw.items() if k}
            if not any(row.values()):
                continue
            row["_line"] = n
            rows.append(row)
    unknown = [
        h for h in names
        if h and h.strip().lower() not in FIELDS and h.strip().lower() not in IGNORED
    ]
    return rows, unknown


def _same_details(a, b):
    """Whether two rows state the same thing, ignoring row numbers."""
    keys = set(a) | set(b)
    return all(
        (a.get(k) or "").strip() == (b.get(k) or "").strip()
        for k in keys if k != "_line"
    )


def resolve(session, rows):
    """(matched, held) — matched is [(row, affiliate)]."""
    from models import Affiliate

    matched, held = [], []
    claimed = {}

    for row in rows:
        email = row.get("Email", "").lower()
        name = row.get("Name", "")
        affiliate = None

        if email:
            affiliate = session.query(Affiliate).filter_by(email=email).one_or_none()
            if affiliate is None:
                held.append((row["_line"], name or email,
                             f"{email} is not an affiliate on file"))
                continue
        elif name:
            found = session.query(Affiliate).filter(
                Affiliate.name.ilike(name)
            ).all()
            if len(found) != 1:
                held.append((row["_line"], name,
                             f"no email, and the name matches {len(found)} "
                             f"affiliates"))
                continue
            affiliate = found[0]
        else:
            held.append((row["_line"], "(blank)", "no name and no email"))
            continue

        if affiliate.id in claimed:
            first_line, first_row = claimed[affiliate.id]
            if _same_details(row, first_row):
                # The file lists one person twice with identical details. The
                # first row already carries everything, so nothing is lost.
                held.append((row["_line"], name,
                             f"identical duplicate of line {first_line} — "
                             f"nothing lost by skipping it"))
            elif (name or "").strip().lower() == (
                    first_row.get("Name") or "").strip().lower():
                # The same person listed twice with details that don't agree.
                # The first row wins by default; which copy is current is a
                # question for Erin, not something to merge automatically.
                held.append((row["_line"], name,
                             f"a second copy of line {first_line} whose "
                             f"details don't match it — line {first_line} was "
                             f"used; ask which is current"))
            else:
                # Two different people on one address: one affiliate account
                # between them. Which name an invoice should carry is Erin's
                # call, not a guess.
                held.append((row["_line"], name,
                             f"shares {affiliate.email} with "
                             f"{first_row.get('Name') or 'line ' + str(first_line)} "
                             f"— one affiliate account, two people; ask which "
                             f"billing name to invoice"))
            continue
        claimed[affiliate.id] = (row["_line"], row)
        matched.append((row, affiliate))

    return matched, held


def apply(session, matched):
    """Write details. A blank cell never overwrites what's already there."""
    from models import PayoutDetails

    written = 0
    for row, affiliate in matched:
        details = affiliate.payout
        if details is None:
            details = PayoutDetails(affiliate_id=affiliate.id)
            session.add(details)

        for header, field in FIELDS.items():
            value = next(
                (v for k, v in row.items()
                 if k != "_line" and k.strip().lower() == header), ""
            )
            if value:
                setattr(details, field, value)

        raw = row.get("Last Invoice #", "")
        if raw:
            try:
                details.last_invoice_number = int(raw)
            except ValueError:
                pass
        details.updated_at = datetime.utcnow()
        written += 1
    session.flush()
    return written


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("csv_path")
    ap.add_argument("--apply", action="store_true",
                    help="write to the database (default is a dry run)")
    args = ap.parse_args(argv)

    import app as app_module

    rows, unknown = read(args.csv_path)

    with app_module.app.app_context():
        from models import db

        matched, held = resolve(db.session, rows)

        print(f"\n{os.path.basename(args.csv_path)}")
        print(f"  {len(rows)} row(s): {len(matched)} matched, {len(held)} held")
        if unknown:
            print(f"  columns not read: "
                  f"{', '.join(repr(c) for c in unknown)}")

        complete = 0
        print("\n  matched (bank details masked):")
        for row, affiliate in matched:
            bank = next((v for k, v in row.items()
                         if k.strip().lower() == "bank details"), "")
            billing = next((v for k, v in row.items()
                            if k.strip().lower() == "billing name"), "")
            if bank and billing:
                complete += 1
            shown = mask(bank).replace("\n", " ")[:46]
            print(f"    {affiliate.name[:26]:28s} #{row.get('Last Invoice #','-'):>3s}"
                  f"  {shown}")

        print(f"\n  {complete} of {len(matched)} have both a billing name and "
              f"bank details — enough to invoice.")

        if held:
            print(f"\n  HELD — {len(held)} row(s) not imported:")
            for line, who, reason in held:
                print(f"    line {line}: {who} — {reason}")

        if not args.apply:
            print("\n  dry run — nothing written. Re-run with --apply.\n")
            db.session.rollback()
            return 0

        written = apply(db.session, matched)
        db.session.commit()
        print(f"\n  applied: {written} affiliate(s) now have payment details.\n")
        return 0


if __name__ == "__main__":
    sys.exit(main())
