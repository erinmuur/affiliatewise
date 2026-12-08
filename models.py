"""Affiliatewise's data model.

The shape follows the quarterly spreadsheet that has always run this process:
one row per affiliate, recomputed from scratch every quarter. So an
`Affiliate` holds only the things that don't change between quarters — who
they are, their deal, how we pay them — and a `Statement` holds that
quarter's figures. Nothing is overwritten when a new quarter lands, which is
what makes "paid to date" auditable rather than merely current.

`db` is defined here and imported into app.py, not the reverse — the other way
round is a circular import.

Money is integer cents throughout (see money.py). An unknown figure is None
and stays None: the dashboard shows an em dash for it and totals skip it,
because a zero that looks like a measurement is worse than a blank.
"""

from datetime import date, datetime

from flask_sqlalchemy import SQLAlchemy

import deals

db = SQLAlchemy()


def sum_known(values):
    """Sum the figures we actually have, or None if we have none of them.

    Never treats a missing figure as zero — a quarter total built from 40 of
    181 rows would otherwise read like a real total.
    """
    known = [v for v in values if v is not None]
    return sum(known) if known else None


# --- payments -----------------------------------------------------------------

UPCOMING = "upcoming"      # a balance exists, the quarter isn't being paid yet
PENDING = "pending"        # due now, not yet paid
PAID = "paid"
NOT_PAID = "not_paid"      # deliberately not paid; reason in `note`

PAYMENT_STATUSES = (UPCOMING, PENDING, PAID, NOT_PAID)
PAYMENT_LABELS = {
    UPCOMING: "Upcoming",
    PENDING: "Due",
    PAID: "Paid",
    NOT_PAID: "Not paid",
}

# Which of Erin's three emails an affiliate gets. The dashboard shows it and
# tools/draft_emails.py drafts it; outreach.py holds the wording.
EMAIL_SELF_INVOICE = "generates_own_invoice"
EMAIL_HAVE_DETAILS = "have_payment_details"
EMAIL_NEED_DETAILS = "need_payment_details"


class Affiliate(db.Model):
    __tablename__ = "affiliates"

    id = db.Column(db.Integer, primary_key=True)
    # The sheet's own row number. Kept so a report can be read back against
    # the spreadsheet it came from; not an identifier.
    number = db.Column(db.Integer)
    name = db.Column(db.String(200), nullable=False)
    # Lowercased on the way in. This is what every import matches on.
    email = db.Column(db.String(320), unique=True, nullable=False, index=True)
    # The affiliate link path, e.g. "/ali".
    url = db.Column(db.String(200))

    deal_term = db.Column(db.String(32), default=deals.UNKNOWN, nullable=False)
    deal_pct = db.Column(db.Float)

    # A W-9 or W-8 on file. Required before paying anyone past
    # deals.W9_THRESHOLD_CENTS in a year.
    has_tax_form = db.Column(db.Boolean, default=False, nullable=False)

    # The larger affiliates raise their own invoices instead of confirming
    # one of ours (three affiliates as of Q3 2026). It changes which email
    # they get and stops us generating a PDF.
    self_invoices = db.Column(db.Boolean, default=False, nullable=False)

    # Two affiliates sharing one company: the balance is carried on the other
    # one's row and paid once, there. One such pair exists as of Q3 2026.
    # Never pay a netted affiliate separately.
    netted_into_id = db.Column(db.Integer, db.ForeignKey("affiliates.id"))
    netted_into = db.relationship(
        "Affiliate", remote_side=[id], backref="nets_in", foreign_keys=[netted_into_id]
    )

    notes = db.Column(db.Text)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    statements = db.relationship(
        "Statement", back_populates="affiliate",
        cascade="all, delete-orphan", lazy="selectin",
    )
    payments = db.relationship(
        "Payment", back_populates="affiliate", cascade="all, delete-orphan",
    )
    invoices = db.relationship(
        "Invoice", back_populates="affiliate", cascade="all, delete-orphan",
    )
    payout = db.relationship(
        "PayoutDetails", back_populates="affiliate",
        uselist=False, cascade="all, delete-orphan",
    )
    extra_emails = db.relationship(
        "AffiliateEmail", back_populates="affiliate",
        cascade="all, delete-orphan", lazy="selectin",
    )

    # --- their addresses ---

    @property
    def addresses(self):
        """Every address they write from, the primary first."""
        out = [self.email]
        for extra in self.extra_emails:
            if extra.address not in out:
                out.append(extra.address)
        return out

    @classmethod
    def find_by_address(cls, address):
        """The affiliate who uses this address, or None.

        The primary wins outright, because `email` is unique and is what
        every import keys on. A secondary only resolves when exactly one
        affiliate holds it: two would be an ambiguity, and guessing which
        of them to credit is how money reaches the wrong account.
        """
        wanted = (address or "").strip().lower()
        if not wanted:
            return None
        primary = cls.query.filter_by(email=wanted).one_or_none()
        if primary is not None:
            return primary
        owners = {r.affiliate_id: r.affiliate
                  for r in AffiliateEmail.query.filter_by(address=wanted).all()}
        if len(owners) > 1:
            raise LookupError(
                f"{wanted} is on file for {len(owners)} affiliates: "
                + ", ".join(sorted(a.name for a in owners.values()))
            )
        return next(iter(owners.values()), None)

    # --- their deal ---

    @property
    def deal_description(self):
        return deals.describe(self.deal_term, self.deal_pct)

    @property
    def deal_phrase(self):
        """The clause Erin's emails use: "for the first year"."""
        return deals.phrase(self.deal_term)

    @property
    def deal_known(self):
        return self.deal_term != deals.UNKNOWN and self.deal_pct is not None

    # --- their figures, as of the latest quarter we imported ---

    def statement_for(self, quarter):
        for s in self.statements:
            if s.quarter_id == quarter.id:
                return s
        return None

    @property
    def latest_statement(self):
        """The newest quarter's figures, by the quarter's as-of date."""
        dated = [s for s in self.statements if s.quarter and s.quarter.as_of]
        if not dated:
            return None
        return max(dated, key=lambda s: s.quarter.as_of)

    @property
    def total_earnings_cents(self):
        s = self.latest_statement
        return s.total_earnings_cents if s else None

    @property
    def paid_to_date_cents(self):
        s = self.latest_statement
        return s.paid_to_date_cents if s else None

    @property
    def owed_cents(self):
        """What this affiliate alone is owed. Negative means we overpaid."""
        s = self.latest_statement
        return s.owed_cents if s else None

    # --- netting ---

    @property
    def is_netted_away(self):
        """Their balance is carried on someone else's row; never pay them."""
        return self.netted_into_id is not None

    @property
    def combined_owed_cents(self):
        """This row's balance plus any balance netted into it.

        For everyone outside a netting pair this is just `owed_cents`.
        """
        parts = [self.owed_cents] + [a.owed_cents for a in self.nets_in]
        return sum_known(parts)

    @property
    def payable_cents(self):
        """What we would actually send this quarter, or None.

        A netted-away affiliate is never paid directly. Everyone else is paid
        their combined balance, and only when it is positive.
        """
        if self.is_netted_away:
            return None
        combined = self.combined_owed_cents
        return combined if deals.payable(combined) else None

    @property
    def payable(self):
        return self.payable_cents is not None

    # --- compliance and readiness ---

    @property
    def needs_tax_form(self):
        """Counting the payout we're about to make, not just past ones."""
        return deals.needs_tax_form(
            self.paid_to_date_cents, self.has_tax_form, self.combined_owed_cents
        )

    @property
    def payout_ready(self):
        """Whether we hold enough to actually send money."""
        return bool(self.payout and self.payout.is_complete)

    @property
    def email_kind(self):
        """Which of the three emails this affiliate gets.

        Someone who raises their own invoice gets that email whether or not we
        hold their bank details — we're asking them for a document, not
        confirming ours.
        """
        if self.self_invoices:
            return EMAIL_SELF_INVOICE
        if self.payout_ready:
            return EMAIL_HAVE_DETAILS
        return EMAIL_NEED_DETAILS

    @property
    def blockers(self):
        """Everything standing between this affiliate and a payout, in words."""
        out = []
        if self.is_netted_away:
            into = self.netted_into.name if self.netted_into else "another row"
            out.append(f"netted into {into} — do not pay separately")
            return out
        if not self.deal_known:
            out.append("deal term not recorded")
        if self.needs_tax_form:
            out.append("needs a W-9/W-8")
        if not self.self_invoices and not self.payout_ready:
            out.append("no payment details on file")
        return out

    def __repr__(self):
        return f"<Affiliate {self.id} {self.name!r}>"


class AffiliateEmail(db.Model):
    """Another address one affiliate writes from.

    `Affiliate.email` stays the single unique primary and the key every
    import matches on; this holds the extras, so a reply or an invoice from
    a second address still resolves to the right person (Erin, 2026-12-08:
    one affiliate writes from two different providers).

    Unique per (affiliate, address). An address already held by a different
    affiliate is never reassigned -- that is a conflict to report, the same
    rule the importers follow. Adding a third address is a row, not a
    migration.
    """

    __tablename__ = "affiliate_emails"
    __table_args__ = (
        db.UniqueConstraint("affiliate_id", "address", name="uq_affiliate_address"),
    )

    id = db.Column(db.Integer, primary_key=True)
    affiliate_id = db.Column(db.Integer, db.ForeignKey("affiliates.id"),
                             nullable=False, index=True)
    # Lowercased on the way in, like the primary.
    address = db.Column(db.String(320), nullable=False, index=True)
    # Where it came from, e.g. "Erin, 2026-12-08".
    note = db.Column(db.String(200))
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    affiliate = db.relationship("Affiliate", back_populates="extra_emails")

    def __repr__(self):
        return f"<AffiliateEmail {self.address}>"


class Quarter(db.Model):
    """One import of the quarterly summary report."""

    __tablename__ = "quarters"

    id = db.Column(db.Integer, primary_key=True)
    # "Q3 2026" — what the sheet calls itself, and what an invoice prints.
    label = db.Column(db.String(32), unique=True, nullable=False)
    as_of = db.Column(db.Date, nullable=False)
    source = db.Column(db.String(300))
    imported_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    statements = db.relationship(
        "Statement", back_populates="quarter",
        cascade="all, delete-orphan", lazy="selectin",
    )
    payments = db.relationship("Payment", back_populates="quarter")

    @property
    def total_owed_cents(self):
        """Every balance, negatives included — the sheet's "Total Owed"."""
        return sum_known(s.owed_cents for s in self.statements)

    @property
    def to_be_paid_cents(self):
        """What actually goes out: the positive balances only, after netting.

        This is the sheet's "TOTAL TO BE PAID THIS QUARTER", and it is larger
        than `total_owed_cents` because overpaid affiliates carry their
        negative forward instead of refunding it.
        """
        seen = {}
        for s in self.statements:
            a = s.affiliate
            if a is None or a.is_netted_away:
                continue
            seen[a.id] = a.payable_cents
        return sum_known(seen.values())

    @property
    def paid_to_date_cents(self):
        return sum_known(s.paid_to_date_cents for s in self.statements)

    @property
    def lifetime_revenue_cents(self):
        return sum_known(s.lifetime_revenue_cents for s in self.statements)

    @property
    def total_earnings_cents(self):
        return sum_known(s.total_earnings_cents for s in self.statements)

    def __repr__(self):
        return f"<Quarter {self.label}>"


class Statement(db.Model):
    """One affiliate's figures as of one quarter. Never rewritten in place by
    a later quarter — that history is the audit trail."""

    __tablename__ = "statements"
    __table_args__ = (
        db.UniqueConstraint("quarter_id", "affiliate_id", name="uq_statement"),
    )

    id = db.Column(db.Integer, primary_key=True)
    quarter_id = db.Column(db.Integer, db.ForeignKey("quarters.id"), nullable=False)
    affiliate_id = db.Column(db.Integer, db.ForeignKey("affiliates.id"), nullable=False)

    # The deal as the sheet stated it that quarter, so a changed deal doesn't
    # silently rewrite how an old quarter was computed.
    deal_term = db.Column(db.String(32), default=deals.UNKNOWN, nullable=False)
    deal_pct = db.Column(db.Float)

    lifetime_revenue_cents = db.Column(db.Integer)
    eligible_revenue_cents = db.Column(db.Integer)
    total_earnings_cents = db.Column(db.Integer)
    paid_to_date_cents = db.Column(db.Integer)
    # What the sheet's own "Total Owed" column said. Kept beside the computed
    # balance so an import can report a disagreement instead of hiding it.
    reported_owed_cents = db.Column(db.Integer)

    full_onboards = db.Column(db.Integer)
    converted_onboards = db.Column(db.Integer)

    quarter = db.relationship("Quarter", back_populates="statements")
    affiliate = db.relationship("Affiliate", back_populates="statements")

    @property
    def owed_cents(self):
        return deals.owed(self.total_earnings_cents, self.paid_to_date_cents)

    @property
    def conversion(self):
        return deals.conversion(self.full_onboards, self.converted_onboards)

    @property
    def disagrees_with_sheet(self):
        """True when earnings less payouts isn't what the sheet's Total Owed
        column says. Surfaced, never corrected."""
        if self.reported_owed_cents is None or self.owed_cents is None:
            return False
        return self.reported_owed_cents != self.owed_cents

    def __repr__(self):
        return f"<Statement {self.affiliate_id}@{self.quarter_id}>"


class PayoutDetails(db.Model):
    """How we pay one affiliate.

    Its own table, so adding it needed no migration. `bank_details` is free
    text because that is how it arrives and how the invoice prints it — one
    affiliate's IBAN and SWIFT, another's account and routing number, a third's
    PayPal address. Parsing it into columns would lose what people actually
    sent.

    Full numbers are stored in plain text, matching the decision already taken
    for creatorwise: the database sits behind one shared password. So nothing
    here is ever logged, printed or emailed — the dashboard shows
    `masked_bank_details` and only the edit form holds the real thing.
    """

    __tablename__ = "payout_details"

    id = db.Column(db.Integer, primary_key=True)
    affiliate_id = db.Column(
        db.Integer, db.ForeignKey("affiliates.id"), unique=True, nullable=False
    )

    billing_name = db.Column(db.String(200))
    address = db.Column(db.Text)
    phone = db.Column(db.String(64))
    # Who the money is made out to, when that differs from the billing name.
    payee = db.Column(db.String(200))
    bank_details = db.Column(db.Text)

    # The last invoice number we issued them; the next one is this plus one.
    last_invoice_number = db.Column(db.Integer)

    updated_at = db.Column(
        db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False
    )

    affiliate = db.relationship("Affiliate", back_populates="payout")

    @property
    def is_complete(self):
        """Enough to send money and print an invoice."""
        return bool(
            (self.billing_name or "").strip()
            and (self.bank_details or "").strip()
        )

    @property
    def is_paypal(self):
        """Whether this affiliate is paid by PayPal rather than bank transfer.

        Read from the free text, because that is where it arrives — the Q3
        file spells it "PAYPAL:", "Paypal:" and "PayPal:", and one row is a
        paypal.me link rather than an address, so the match is a
        case-insensitive search and nothing narrower.

        It only changes a sentence in the thank-you reply. Nothing pays out
        on it.
        """
        import re

        return bool(re.search(r"paypal", self.bank_details or "", re.I))

    @property
    def masked_bank_details(self):
        """The details with every long digit run reduced to its last four.

        Shown everywhere in the dashboard. The unmasked value appears only in
        the edit form and on a generated invoice.
        """
        import re

        if not self.bank_details:
            return ""

        def mask(m):
            digits = m.group(0)
            return "•" * max(0, len(digits) - 4) + digits[-4:]

        return re.sub(r"\d{5,}", mask, self.bank_details)

    def __repr__(self):
        return f"<PayoutDetails affiliate={self.affiliate_id}>"


class Payment(db.Model):
    """What we owe one affiliate for one quarter, and whether it went out."""

    __tablename__ = "payments"
    __table_args__ = (
        db.UniqueConstraint("affiliate_id", "quarter_id", name="uq_payment"),
    )

    id = db.Column(db.Integer, primary_key=True)
    affiliate_id = db.Column(db.Integer, db.ForeignKey("affiliates.id"), nullable=False)
    quarter_id = db.Column(db.Integer, db.ForeignKey("quarters.id"), nullable=False)

    amount_cents = db.Column(db.Integer)
    status = db.Column(db.String(32), default=UPCOMING, nullable=False)
    paid_on = db.Column(db.Date)
    # Which email this payment last got, as "<kind>:<draft id>".
    draft_id = db.Column(db.String(200))
    note = db.Column(db.Text)

    affiliate = db.relationship("Affiliate", back_populates="payments")
    quarter = db.relationship("Quarter", back_populates="payments")
    invoice = db.relationship(
        "Invoice", back_populates="payment", uselist=False,
    )

    @property
    def status_label(self):
        return PAYMENT_LABELS.get(self.status, self.status)

    @property
    def is_settled(self):
        return self.status in (PAID, NOT_PAID)

    def __repr__(self):
        return f"<Payment {self.affiliate_id}@{self.quarter_id} {self.status}>"


class Invoice(db.Model):
    """An invoice we raised. Numbers continue each affiliate's own sequence,
    which is what `PayoutDetails.last_invoice_number` tracks."""

    __tablename__ = "invoices"

    id = db.Column(db.Integer, primary_key=True)
    affiliate_id = db.Column(db.Integer, db.ForeignKey("affiliates.id"), nullable=False)
    quarter_id = db.Column(db.Integer, db.ForeignKey("quarters.id"), nullable=False)
    payment_id = db.Column(db.Integer, db.ForeignKey("payments.id"))

    number = db.Column(db.Integer, nullable=False)
    amount_cents = db.Column(db.Integer, nullable=False)
    issued_on = db.Column(db.Date, default=date.today, nullable=False)
    # The file under data/invoices/. Never synced to the server.
    filename = db.Column(db.String(300))

    affiliate = db.relationship("Affiliate", back_populates="invoices")
    quarter = db.relationship("Quarter")
    payment = db.relationship("Payment", back_populates="invoice")

    def __repr__(self):
        return f"<Invoice {self.number} affiliate={self.affiliate_id}>"
