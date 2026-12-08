"""Receive the database from the machine that holds it.

The real data lives on Erin's Mac: `data/` is gitignored because this
repository is public (contextone can only deploy a public repo), so a deploy
brings the code and an empty volume. This endpoint lets `tools/push_data.py`
copy the database across directly, never through GitHub.

    GET  /api/data/fingerprint   the server's database: size and sha256
    PUT  /api/data/db            the whole database, replaced in one step
    GET  /api/data/payout-details  payout details as the server has them, so
                                 push_data.py can keep edits made on the live
                                 site before replacing its database

Everything here is behind SYNC_TOKEN, a bearer token of its own. Unset means
every endpoint answers 503 — closed, not open.

The database is checked (SQLite header, integrity_check, expected tables)
before it replaces anything, it is copied in with SQLite's backup API so the
other gunicorn worker's open handle stays valid, and the server's previous
copy is kept as `affiliatewise.db.bak-sync`.
"""

import hashlib
import hmac
import os
import sqlite3
import tempfile

from flask import Blueprint, current_app, jsonify, request

bp = Blueprint("datasync", __name__)

ENDPOINTS = {"datasync.fingerprint", "datasync.put_db", "datasync.payout_details"}

CHUNK = 1024 * 1024
SQLITE_HEADER = b"SQLite format 3\x00"
# A replacement database must contain these, so a stray SQLite file can't
# overwrite the real one.
REQUIRED_TABLES = {"affiliates", "quarters", "statements", "payout_details"}


def _token():
    return os.environ.get("SYNC_TOKEN") or ""


def _authorized():
    expected = _token()
    if not expected:
        return False
    sent = request.headers.get("Authorization", "")
    if not sent.startswith("Bearer "):
        return False
    return hmac.compare_digest(sent[7:], expected)


def _guard():
    """503 when no token is configured, 401 when the caller's is wrong."""
    if not _token():
        return jsonify(error="sync is not configured"), 503
    if not _authorized():
        return jsonify(error="unauthorized"), 401
    return None


def db_path():
    url = current_app.config["SQLALCHEMY_DATABASE_URI"]
    if url.startswith("sqlite:////"):
        return "/" + url[len("sqlite:////"):]
    if url.startswith("sqlite:///"):
        return url[len("sqlite:///"):]
    raise RuntimeError(f"not a SQLite database: {url}")


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(CHUNK), b""):
            h.update(block)
    return h.hexdigest()


@bp.get("/api/data/fingerprint")
def fingerprint():
    refused = _guard()
    if refused:
        return refused
    path = db_path()
    if not os.path.exists(path):
        return jsonify(exists=False)
    return jsonify(exists=True, size=os.path.getsize(path), sha256=_sha256(path))


@bp.get("/api/data/payout-details")
def payout_details():
    """What the server holds, so an upload can't lose an edit made here.

    Payout details are the one thing edited on the live site as well as on the
    Mac, so push_data.py reads this first and merges any row the server has
    more recently than the Mac does.
    """
    refused = _guard()
    if refused:
        return refused

    from models import Affiliate, PayoutDetails

    rows = []
    for d in PayoutDetails.query.all():
        affiliate = Affiliate.query.get(d.affiliate_id)
        if affiliate is None:
            continue
        rows.append({
            "email": affiliate.email,
            "billing_name": d.billing_name,
            "address": d.address,
            "phone": d.phone,
            "payee": d.payee,
            "bank_details": d.bank_details,
            "last_invoice_number": d.last_invoice_number,
            "updated_at": d.updated_at.isoformat() if d.updated_at else None,
        })
    return jsonify(rows=rows)


@bp.put("/api/data/db")
def put_db():
    refused = _guard()
    if refused:
        return refused

    target = db_path()
    os.makedirs(os.path.dirname(target), exist_ok=True)

    fd, staged = tempfile.mkstemp(dir=os.path.dirname(target), suffix=".upload")
    try:
        with os.fdopen(fd, "wb") as out:
            while True:
                block = request.stream.read(CHUNK)
                if not block:
                    break
                out.write(block)

        with open(staged, "rb") as f:
            if f.read(len(SQLITE_HEADER)) != SQLITE_HEADER:
                return jsonify(error="not a SQLite database"), 400

        con = sqlite3.connect(staged)
        try:
            if con.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                return jsonify(error="integrity_check failed"), 400
            names = {
                r[0] for r in con.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )
            }
            missing = REQUIRED_TABLES - names
            if missing:
                return jsonify(
                    error=f"not an affiliatewise database (missing {sorted(missing)})"
                ), 400
        finally:
            con.close()

        if os.path.exists(target):
            backup = target + ".bak-sync"
            source = sqlite3.connect(target)
            try:
                keep = sqlite3.connect(backup)
                try:
                    source.backup(keep)
                finally:
                    keep.close()
            finally:
                source.close()

        # SQLite's own backup API, so the other worker's open handle stays
        # valid — a plain rename would leave it reading a deleted inode.
        incoming = sqlite3.connect(staged)
        try:
            live = sqlite3.connect(target)
            try:
                incoming.backup(live)
            finally:
                live.close()
        finally:
            incoming.close()

        return jsonify(ok=True, size=os.path.getsize(target))
    finally:
        if os.path.exists(staged):
            os.remove(staged)
