"""Erin's affiliate emails, rendered from an affiliate's figures.

Four emails. The wording is hers, given on 2026-12-08, with the figures
parameterised; three are the quarterly outreach and the fourth is the reply
once someone sends their details.

  generates_own_invoice  the larger affiliates raise their own invoice, so we
                         ask for it rather than sending ours
  have_payment_details   we hold their bank details, so an invoice is attached
                         and we ask them to confirm it
  need_payment_details   we don't hold them, so we ask

`models.Affiliate.email_kind` decides which of those three. `thanks()` is the
fourth, sent as a reply in their own thread once the details arrive.

Nothing here is ever sent. The dashboard shows the text and
tools/draft_emails.py hands it to Superhuman as a draft for Erin to read and
send herself.

**No payment details go in an email body.** The figures below are sign-ups,
revenue, earnings and payouts only; bank details reach the affiliate on the
attached invoice, never in the text. There is a test for exactly this.

Two places the templates needed a decision rather than a transcription, both
flagged to Erin:

* **"Your first Readwise affiliate payment" is only true for a first-timer.**
  Three of the ten who need details at Q3 2026 have been paid before (one
  $1,579), because the earlier quarters ran outside this tool. Sending them a
  "first payment" subject and a "now that your earnings have reached the $100
  threshold" line would be plainly wrong, so `_first_payment` splits them: the
  ask is template 3's, the framing is template 1 and 2's, including the
  sentence that deducts what they've already had.

* **"for the first {X} years" is a fill-in-by-hand placeholder.** The deal
  term is rendered from `deals.phrase` instead, which reproduces the Q2 2026
  emails she actually sent ("for the lifetime of the user", "for the first
  year"). A lifetime deal has no number of years to put in that gap.
"""

import deals
import money
from models import EMAIL_HAVE_DETAILS, EMAIL_NEED_DETAILS, EMAIL_SELF_INVOICE

# The quarterly subject. Template 3 uses its own, below.
SUBJECT = "Readwise {quarter_short} affiliate payout"
SUBJECT_FIRST = "Your first Readwise affiliate payment"

# Copied to the thank-you reply: the two named in it, and the bills inbox.
# Eric is on undeferred.io, not readwise.io (Erin, 2026-12-08).
FINANCE_CC = ("meghan@readwise.io", "eric@undeferred.io", "readwise@bill.com")

SIGN_OFF = (
    "As always, thanks so much for your continued support \U0001f64f\U0001f3fb  "
    "If there's anything we can do to continue to support you, please feel "
    "free to reach out to me any time.\n\n\nWarmly,\nErin"
)

BANK_DETAILS_ASK = """In order to process your payout, can you please send back your banking information?

Full Name associated with bank account
Personal or business address
Personal or Business Phone Number
Bank Name
Account #
Routing #"""

# Template 4: the reply once the details arrive, with their invoice attached.
# `{via}` is " via PayPal" for a PayPal payee and empty for a bank transfer.
THANKS = """Hey {first_name}, thanks for sending!

Meghan and Eric from our team will get this processed for you{via} ASAP.

Thanks again for your continued support, and happy holidays!

Warmly,
Erin"""

VIA_PAYPAL = " via PayPal"


def first_name(name):
    """"Jo Example (Studio Co)" -> "Jo". The greeting uses a first name, so
    anything parenthesised is dropped."""
    cleaned = (name or "").split("(")[0].strip()
    return cleaned.split()[0] if cleaned else ""


def _first_payment(statement):
    """Whether this is the first money they've had from us.

    Paid-to-date of zero. Anything else means an earlier quarter paid them,
    whether or not we still hold the details, and the first-payment wording
    would be wrong.
    """
    return not statement.paid_to_date_cents


def greeting(kind, first_payment):
    """Someone being written to for the first time is introduced to; everyone
    else is greeted as a known correspondent."""
    if kind == EMAIL_NEED_DETAILS and first_payment:
        return "this is Erin here at Readwise!"
    return "hope everything is going well in your world :)"


def quarter_short(label):
    """"Q3 2026" -> "Q3"."""
    return (label or "").split()[0] if label else ""


def long_date(d):
    return d.strftime("%B %-d, %Y") if d else ""


def subject_for(kind, quarter, first_payment):
    if kind == EMAIL_NEED_DETAILS and first_payment:
        return SUBJECT_FIRST
    return SUBJECT.format(quarter_short=quarter_short(quarter.label))


def _ask(kind, owed_cents):
    if kind == EMAIL_SELF_INVOICE:
        return (
            f"When you have a chance, can you pass along an invoice for "
            f"{money.dollars(owed_cents)}? Once we have that, we'll promptly "
            f"get you paid!"
        )
    if kind == EMAIL_HAVE_DETAILS:
        return (
            "Can you please confirm the payment details on the attached "
            "invoice are correct? Once confirmed, we'll promptly process your "
            "payout!"
        )
    return BANK_DETAILS_ASK


def thanks(affiliate):
    """Template 4, as (body, cc): the reply once their details arrive.

    Sent as a reply in the thread where she asked, so it has no subject of its
    own. The invoice is attached by tools/draft_emails.py, which uploads the
    file straight from disk — its contents never pass through here.

    A PayPal payee is told so; everyone else gets the sentence unqualified.
    The method is the only thing read off their details, and the address
    itself never reaches the body.
    """
    paypal = bool(affiliate.payout and affiliate.payout.is_paypal)
    body = THANKS.format(first_name=first_name(affiliate.name),
                         via=VIA_PAYPAL if paypal else "")
    return body, list(FINANCE_CC)


def render(affiliate, quarter, statement=None, kind=None):
    """The email for one affiliate in one quarter, as (subject, body).

    Raises ValueError if the figures needed aren't there — an email that says
    "you've earned $0" because a cell was blank is worse than no email.
    """
    statement = statement or affiliate.statement_for(quarter)
    if statement is None:
        raise ValueError(f"{affiliate.name} has no figures for {quarter.label}")

    kind = kind or affiliate.email_kind

    revenue = statement.lifetime_revenue_cents
    earnings = statement.total_earnings_cents
    paid = statement.paid_to_date_cents
    owed = affiliate.payable_cents if affiliate.payable else statement.owed_cents
    conversion = statement.conversion
    pct = statement.deal_pct if statement.deal_pct is not None else affiliate.deal_pct
    phrase = deals.phrase(statement.deal_term or affiliate.deal_term)
    first_payment = _first_payment(statement)

    missing = [
        label for label, value in (
            ("lifetime revenue", revenue),
            ("total earnings", earnings),
            ("sign-ups", statement.full_onboards),
            ("conversions", statement.converted_onboards),
            ("deal percentage", pct),
        ) if value is None
    ]
    if missing:
        raise ValueError(
            f"{affiliate.name}: can't write the {quarter.label} email — "
            f"missing {', '.join(missing)}"
        )
    if not phrase:
        raise ValueError(
            f"{affiliate.name}: deal term not recorded, so the email has no "
            f"wording for how long their share runs"
        )

    opening = (
        f"We're preparing to process {quarter_short(quarter.label)} affiliate "
        f"payouts and I wanted to reach out to you with an update"
    )
    # The threshold is only news to someone crossing it for the first time.
    if kind == EMAIL_NEED_DETAILS and first_payment:
        opening += (
            f" now that your affiliate earnings have reached the "
            f"{money.dollars(deals.MINIMUM_PAYOUT_CENTS)} threshold."
        )
    else:
        opening += "."

    lines = [
        f"Hey {first_name(affiliate.name)}, {greeting(kind, first_payment)}",
        "",
        opening,
        "",
        f"As of {long_date(quarter.as_of)} you've sent us "
        f"{statement.full_onboards:,} sign-ups, of which "
        f"{statement.converted_onboards:,} have converted to customers"
        + (f" ({conversion}%)!" if conversion is not None else "!"),
        "",
        f"These customers have generated {money.dollars(revenue)} in revenue "
        f"to date.",
    ]

    earned = (
        f"Using your {_pct(pct)}% affiliate share {phrase}, you've earned "
        f"{money.dollars(earnings)} so far."
    )
    # A first-time payee's earnings figure already is the balance, so there is
    # nothing to deduct and template 3 leaves the sentence out.
    if paid:
        earned += (
            f" Deducting previous payouts of {money.dollars(paid)}, we owe you "
            f"{money.dollars(owed)} this payout period."
        )
    lines.append(earned)

    lines += ["", _ask(kind, owed), "", SIGN_OFF]

    return subject_for(kind, quarter, first_payment), "\n".join(lines)


def _pct(value):
    """The share as it is written in an email: "40", not "40.0"."""
    return "" if value is None else money.percent(value)


def wants_invoice_attached(kind):
    """Only the confirm-these-details email carries an invoice PDF."""
    return kind == EMAIL_HAVE_DETAILS
