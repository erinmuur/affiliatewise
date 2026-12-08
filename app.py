import hmac
import os
import secrets
from datetime import date, datetime

from dotenv import load_dotenv
load_dotenv()

from flask import (
    Flask, abort, jsonify, redirect, render_template, request, session, url_for,
)

import auth
import datasync
import deals
import invoices as invoices_lib
import money
import outreach
from models import (
    PAID,
    PAYMENT_LABELS,
    PENDING,
    NOT_PAID,
    UPCOMING,
    Affiliate,
    Invoice,
    Payment,
    PayoutDetails,
    Quarter,
    Statement,
    db,
    sum_known,
)

app = Flask(__name__)

# Resolve the SQLite path. In production contextone mounts ./data at /app/data,
# so DATABASE_URL points inside it; locally we fall back to
# ./data/affiliatewise.db.
_db_url = os.environ.get("DATABASE_URL", "")
if not _db_url:
    _data_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
    os.makedirs(_data_dir, exist_ok=True)
    _db_url = "sqlite:///" + os.path.join(_data_dir, "affiliatewise.db")
elif _db_url.startswith("sqlite:////"):
    os.makedirs(os.path.dirname(_db_url.replace("sqlite:////", "/")), exist_ok=True)

app.config["SQLALCHEMY_DATABASE_URI"] = _db_url
app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False

# Session hardening + the password gate. Everything except /healthz, /login
# and the token-authed /api/data/* requires a session from here on.
auth.configure(app)
auth.login_view(app)
auth.install(app)

app.register_blueprint(datasync.bp)

db.init_app(app)
with app.app_context():
    db.create_all()


# --- formatting ---------------------------------------------------------------

@app.template_filter("money")
def money_filter(cents):
    return money.dollars(cents)


@app.template_filter("thousands")
def thousands(n):
    return "—" if n is None else f"{int(n):,}"


@app.template_filter("pct")
def pct(n):
    return "—" if n is None else f"{money.percent(n)}%"


@app.template_filter("shortdate")
def shortdate(d):
    if not d:
        return "—"
    return d.strftime("%b %-d, %Y")


@app.context_processor
def inject_globals():
    return {
        "nav_quarters": Quarter.query.order_by(Quarter.as_of.desc()).all(),
        "latest_quarter": latest_quarter(),
        "today": date.today(),
        "csrf_token": _csrf_token,
        "payment_labels": PAYMENT_LABELS,
    }


def _csrf_token():
    """A per-session token for the forms that change payment data. SameSite=Lax
    already stops most cross-site posts; this closes the rest for the payout
    form, which carries bank details."""
    if "csrf" not in session:
        session["csrf"] = secrets.token_urlsafe(24)
    return session["csrf"]


def _csrf_ok():
    sent = request.form.get("csrf_token") or ""
    return bool(session.get("csrf")) and hmac.compare_digest(sent, session["csrf"])


def latest_quarter():
    return Quarter.query.order_by(Quarter.as_of.desc()).first()


# --- the dashboard ------------------------------------------------------------

SORTS = {
    "owed": "what we owe, most first",
    "name": "name",
    "earnings": "total earnings",
    "paid": "paid to date",
    "signups": "sign-ups",
}

FILTERS = {
    "all": "Everyone",
    "due": "Owed this quarter",
    "blocked": "Blocked",
    "no_details": "No payment details",
    "needs_w9": "Needs a W-9/W-8",
    "self_invoice": "Raises own invoice",
}


def _matches(affiliate, which):
    if which == "due":
        return affiliate.payable
    if which == "blocked":
        return bool(affiliate.blockers) and affiliate.payable
    if which == "no_details":
        return not affiliate.self_invoices and not affiliate.payout_ready
    if which == "needs_w9":
        return bool(affiliate.needs_tax_form)
    if which == "self_invoice":
        return affiliate.self_invoices
    return True


@app.route("/")
def index():
    quarter = latest_quarter()
    affiliates = Affiliate.query.all()

    which = request.args.get("filter", "all")
    if which not in FILTERS:
        which = "all"
    shown = [a for a in affiliates if _matches(a, which)]

    order = request.args.get("sort", "owed")
    if order not in SORTS:
        order = "owed"

    def key(a):
        if order == "name":
            return (a.name or "").lower()
        # None sorts last on every numeric column.
        lookup = {
            "owed": a.payable_cents if a.payable else a.owed_cents,
            "earnings": a.total_earnings_cents,
            "paid": a.paid_to_date_cents,
            "signups": (a.latest_statement.full_onboards
                        if a.latest_statement else None),
        }
        value = lookup[order]
        return (value is None, -(value or 0))

    shown.sort(key=key)

    return render_template(
        "index.html",
        quarter=quarter,
        affiliates=shown,
        total=len(affiliates),
        filters=FILTERS,
        current_filter=which,
        sorts=SORTS,
        current_sort=order,
    )


@app.route("/affiliates/<int:affiliate_id>")
def affiliate_page(affiliate_id):
    affiliate = db.session.get(Affiliate, affiliate_id)
    if affiliate is None:
        abort(404)

    quarter = latest_quarter()
    statement = affiliate.statement_for(quarter) if quarter else None

    # The email we'd send, so Erin can read it before anything is drafted.
    email, email_error = None, None
    if quarter and statement:
        try:
            subject, body = outreach.render(affiliate, quarter, statement)
            email = {"subject": subject, "body": body,
                     "kind": affiliate.email_kind}
        except ValueError as e:
            email_error = str(e)

    history = sorted(
        (s for s in affiliate.statements if s.quarter),
        key=lambda s: s.quarter.as_of, reverse=True,
    )

    return render_template(
        "affiliate.html",
        a=affiliate,
        quarter=quarter,
        statement=statement,
        history=history,
        email=email,
        email_error=email_error,
        next_invoice_number=invoices_lib.next_number(affiliate),
    )


@app.post("/affiliates/<int:affiliate_id>/payout")
def save_payout(affiliate_id):
    """Save payout details, typed by Erin. Claude never fills bank numbers in."""
    if not _csrf_ok():
        abort(400)
    affiliate = db.session.get(Affiliate, affiliate_id)
    if affiliate is None:
        abort(404)

    details = affiliate.payout
    if details is None:
        details = PayoutDetails(affiliate_id=affiliate.id)
        db.session.add(details)

    for field in ("billing_name", "address", "phone", "payee", "bank_details"):
        details_value = (request.form.get(field) or "").strip()
        setattr(details, field, details_value or None)

    raw = (request.form.get("last_invoice_number") or "").strip()
    if raw:
        try:
            details.last_invoice_number = int(raw)
        except ValueError:
            # Name the field, never the value — this form carries bank details.
            return render_template(
                "error.html",
                message="Last invoice number has to be a whole number.",
                back=url_for("affiliate_page", affiliate_id=affiliate.id),
            ), 400
    else:
        details.last_invoice_number = None

    details.updated_at = datetime.utcnow()
    db.session.commit()
    return redirect(url_for("affiliate_page", affiliate_id=affiliate.id))


@app.post("/affiliates/<int:affiliate_id>/flags")
def save_flags(affiliate_id):
    if not _csrf_ok():
        abort(400)
    affiliate = db.session.get(Affiliate, affiliate_id)
    if affiliate is None:
        abort(404)

    affiliate.self_invoices = request.form.get("self_invoices") == "1"
    affiliate.has_tax_form = request.form.get("has_tax_form") == "1"
    db.session.commit()
    return redirect(url_for("affiliate_page", affiliate_id=affiliate.id))


@app.route("/quarters/<label>")
def quarter_page(label):
    quarter = Quarter.query.filter_by(label=label).one_or_none()
    if quarter is None:
        abort(404)

    rows = sorted(
        quarter.statements,
        key=lambda s: (s.owed_cents is None, -(s.owed_cents or 0)),
    )
    disagreeing = [s for s in quarter.statements if s.disagrees_with_sheet]
    return render_template(
        "quarter.html", quarter=quarter, rows=rows, disagreeing=disagreeing,
    )


@app.route("/payments")
def payments_page():
    quarter = latest_quarter()
    if quarter is None:
        return render_template("payments.html", quarter=None, rows=[])

    rows = []
    for a in Affiliate.query.all():
        if a.is_netted_away or not a.payable:
            continue
        payment = next(
            (p for p in a.payments if p.quarter_id == quarter.id), None
        )
        rows.append({"affiliate": a, "payment": payment,
                     "amount": a.payable_cents})
    rows.sort(key=lambda r: -(r["amount"] or 0))

    return render_template(
        "payments.html",
        quarter=quarter,
        rows=rows,
        total=sum_known(r["amount"] for r in rows),
        ready=sum_known(
            r["amount"] for r in rows
            if not r["affiliate"].blockers
        ),
    )


@app.post("/payments/<int:affiliate_id>/status")
def set_payment_status(affiliate_id):
    if not _csrf_ok():
        abort(400)
    affiliate = db.session.get(Affiliate, affiliate_id)
    quarter = latest_quarter()
    if affiliate is None or quarter is None:
        abort(404)

    status = request.form.get("status", "")
    if status not in (UPCOMING, PENDING, PAID, NOT_PAID):
        abort(400)

    payment = next(
        (p for p in affiliate.payments if p.quarter_id == quarter.id), None
    )
    if payment is None:
        payment = Payment(affiliate_id=affiliate.id, quarter_id=quarter.id)
        db.session.add(payment)

    payment.amount_cents = affiliate.payable_cents
    payment.status = status
    payment.paid_on = date.today() if status == PAID else None
    note = (request.form.get("note") or "").strip()
    if note:
        payment.note = note
    db.session.commit()
    return redirect(request.referrer or url_for("payments_page"))


@app.route("/healthz")
def healthz():
    return jsonify(ok=True)


if __name__ == "__main__":
    # Port 5001, not 5000: on macOS the AirPlay Receiver answers 5000 with a 403.
    app.run(debug=True, port=int(os.environ.get("PORT", 5001)))
