"""Send the local database to the deployed instance.

`data/` is gitignored because this repository is public, so a deploy carries
code and an empty volume. This copies the database across through
`datasync.py`, never through GitHub.

    ./venv/bin/python tools/push_data.py            # dry run
    ./venv/bin/python tools/push_data.py --apply

**The local copy is the source of truth** — the server's database is replaced
whole, its previous copy kept as `affiliatewise.db.bak-sync`.

With one exception: payment details are edited on the live site as well as on
the Mac. So this reads `/api/data/payout-details` first and merges any row the
server has more recently than we do (`updated_at`) into the local database
before uploading. **If it can't read them, it refuses to upload** rather than
risk losing an edit someone made on the site.

Invoices are never sent. They live in `data/invoices/` and stay on the Mac.

`SYNC_TOKEN` and `SYNC_URL` come from `.env`. The token is never sent over
plain http except to localhost.
"""

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dotenv import load_dotenv

load_dotenv()

TIMEOUT = 300


def _base():
    url = (os.environ.get("SYNC_URL") or "").rstrip("/")
    if not url:
        raise SystemExit("SYNC_URL is not set (put it in .env)")
    token = os.environ.get("SYNC_TOKEN") or ""
    if not token:
        raise SystemExit("SYNC_TOKEN is not set (put it in .env)")
    if url.startswith("http://") and not (
        url.startswith("http://localhost") or url.startswith("http://127.0.0.1")
    ):
        raise SystemExit(
            f"refusing to send the sync token over plain http to {url} — "
            f"use https"
        )
    return url, token


def _get(url, token, path):
    request = urllib.request.Request(
        url + path, headers={"Authorization": f"Bearer {token}"}
    )
    with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
        return json.load(response)


def merge_server_payouts(rows):
    """Bring back any payout row the server has more recently than we do.

    Returns the names changed. Never deletes: a row the server doesn't know
    about is simply ours.
    """
    from models import Affiliate, PayoutDetails, db

    changed = []
    for row in rows:
        email = (row.get("email") or "").lower()
        stamp = row.get("updated_at")
        if not email or not stamp:
            continue
        affiliate = Affiliate.query.filter_by(email=email).one_or_none()
        if affiliate is None:
            continue

        theirs = datetime.fromisoformat(stamp)
        details = affiliate.payout
        if details is None:
            details = PayoutDetails(affiliate_id=affiliate.id)
            db.session.add(details)
        elif details.updated_at and details.updated_at >= theirs:
            continue

        for field in ("billing_name", "address", "phone", "payee",
                      "bank_details", "last_invoice_number"):
            if field in row:
                setattr(details, field, row[field])
        details.updated_at = theirs
        changed.append(affiliate.name)

    if changed:
        db.session.commit()
    return changed


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--apply", action="store_true",
                    help="actually upload (default is a dry run)")
    args = ap.parse_args(argv)

    url, token = _base()

    import app as app_module
    import datasync

    with app_module.app.app_context():
        path = datasync.db_path()
        if not os.path.exists(path):
            raise SystemExit(f"no local database at {path}")
        size = os.path.getsize(path)

        print(f"\n  local:  {path} ({size:,} bytes)")
        print(f"  remote: {url}")

        try:
            remote = _get(url, token, "/api/data/fingerprint")
        except urllib.error.HTTPError as e:
            raise SystemExit(f"  can't reach the server: {e.code} {e.reason}")
        except urllib.error.URLError as e:
            raise SystemExit(f"  can't reach the server: {e.reason}")
        print(f"  server database: "
              f"{remote.get('size', 0):,} bytes" if remote.get("exists")
              else "  server has no database yet")

        # Payment details first — if we can't read them, we don't upload.
        try:
            payouts = _get(url, token, "/api/data/payout-details")
        except (urllib.error.HTTPError, urllib.error.URLError) as e:
            raise SystemExit(
                f"  refusing to replace the server's database: couldn't read "
                f"its payment details ({e}). An edit made on the site would "
                f"be lost."
            )

        rows = payouts.get("rows", [])
        print(f"  server holds payment details for {len(rows)} affiliate(s)")

        if not args.apply:
            print("\n  dry run — nothing uploaded. Re-run with --apply.\n")
            return 0

        changed = merge_server_payouts(rows)
        if changed:
            print(f"  merged {len(changed)} newer row(s) from the site: "
                  f"{', '.join(sorted(changed))}")
        else:
            print("  nothing newer on the site")

        with open(path, "rb") as f:
            body = f.read()
        request = urllib.request.Request(
            url + "/api/data/db", data=body, method="PUT",
            headers={"Authorization": f"Bearer {token}",
                     "Content-Type": "application/octet-stream",
                     "Content-Length": str(len(body))},
        )
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
            result = json.load(response)
        print(f"\n  uploaded: {result.get('size', 0):,} bytes "
              f"(previous copy kept as affiliatewise.db.bak-sync)\n")
        return 0


if __name__ == "__main__":
    sys.exit(main())
