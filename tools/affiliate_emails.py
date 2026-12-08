"""The other addresses an affiliate writes from.

`Affiliate.email` is the single unique primary and what every import keys
on. Some affiliates also write from a second address, and a reply or an
invoice arriving from one has to resolve to the right person -- so the
extras live in `affiliate_emails` and `Affiliate.find_by_address` reads
both.

    tools/affiliate_emails.py list
    tools/affiliate_emails.py add --affiliate them@example.com \\
        --address other@example.com --note "Erin, 2026-12-08" --apply

Dry run unless given --apply, like every other tool here. An address
already held by a *different* affiliate is refused rather than moved: that
is a conflict for a person to settle, and a wrong answer sends somebody
else's money to this account.
"""

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def cmd_list(args):
    from models import Affiliate

    rows = [a for a in Affiliate.query.order_by(Affiliate.name).all()
            if a.extra_emails]
    if not rows:
        print("no affiliate has a second address on file")
        return 0
    for a in rows:
        print(f"{a.name} <{a.email}>")
        for extra in a.extra_emails:
            note = f"  ({extra.note})" if extra.note else ""
            print(f"    also {extra.address}{note}")
    return 0


def cmd_add(args):
    from models import Affiliate, AffiliateEmail, db

    address = args.address.strip().lower()
    affiliate = Affiliate.query.filter_by(
        email=args.affiliate.strip().lower()).one_or_none()
    if affiliate is None:
        print(f"held: {args.affiliate} is not an affiliate on file")
        return 1

    if address == affiliate.email:
        print(f"held: {address} is already {affiliate.name}'s primary address")
        return 1

    # Somebody else's primary, or somebody else's secondary: either way this
    # is not ours to reassign.
    clash = Affiliate.query.filter_by(email=address).one_or_none()
    if clash is not None:
        print(f"held: {address} is already {clash.name}'s primary address")
        return 1
    held_by = [r.affiliate for r in
               AffiliateEmail.query.filter_by(address=address).all()
               if r.affiliate_id != affiliate.id]
    if held_by:
        print(f"held: {address} is already on file for "
              f"{', '.join(sorted(a.name for a in held_by))}")
        return 1

    if any(e.address == address for e in affiliate.extra_emails):
        print(f"{affiliate.name} already writes from {address} — nothing to do")
        return 0

    print(f"{affiliate.name} <{affiliate.email}>")
    print(f"  + {address}" + (f"  ({args.note})" if args.note else ""))
    if not args.apply:
        print("\ndry run — nothing written. Re-run with --apply.")
        return 0

    db.session.add(AffiliateEmail(affiliate_id=affiliate.id, address=address,
                                  note=args.note))
    db.session.commit()
    print("\nwritten.")
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="command", required=True)

    p = sub.add_parser("list")
    p.set_defaults(handler=cmd_list)

    p = sub.add_parser("add")
    p.add_argument("--affiliate", required=True,
                   help="their primary address, to say who this is")
    p.add_argument("--address", required=True, help="the address to add")
    p.add_argument("--note", help='where it came from, e.g. "Erin, 2026-12-08"')
    p.add_argument("--apply", action="store_true")
    p.set_defaults(handler=cmd_add)

    args = ap.parse_args(argv)

    import app as app_module

    with app_module.app.app_context():
        return args.handler(args)


if __name__ == "__main__":
    raise SystemExit(main())
