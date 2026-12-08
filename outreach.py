"""Erin's quarterly payout emails, rendered from an affiliate's figures.

Three emails, one per situation — the wording is hers, taken from the Q2 2026
run (`affiliate-emails/output_emails/`), with the figures parameterised:

  have_payment_details   we hold their bank details, so an invoice is attached
                         and we ask them to confirm it
  need_payment_details   we don't, so we ask for it
  generates_own_invoice  the larger affiliates raise their own invoice; we ask
                         for it rather than sending ours

`models.Affiliate.email_kind` decides which. Nothing here is ever sent: the
dashboard shows the text and tools/draft_emails.py hands it to Superhuman as a
draft for Erin to read and send herself.

**No payment details go in an email body.** The figures below are revenue,
earnings and payouts only; bank details reach the affiliate on the attached
invoice, never in the text. There is a test for exactly this.
"""

import deals
import money
from models import EMAIL_HAVE_DETAILS, EMAIL_NEED_DETAILS, EMAIL_SELF_INVOICE

# Confirm with Erin before the first send — her own sent subjects weren't in
# the saved Q2 output, so this is a placeholder, not her wording.
SUBJECT = "Readwise affiliate payout — {quarter}"

SIGN_OFF = (
    "As always, thanks so much for your continued support \U0001f64f\U0001f3fb  "
    "If there's anything we can do to continue to support you, please feel "
    "free to reach out to me any time.\n\n\nWarmly,\nErin"
)

BANK_DETAILS_ASK = """In order to process your payout, can you please send back your banking information?

* Full Name associated with bank account
* Personal or business address
* Personal or Business Phone Number
* Bank Name
* Account #
* Routing #"""


def first_name(name):
    """"Jo Example (Studio Co)" -> "Jo". The greeting uses a first name,
    so anything parenthesised or hyphenated is dropped."""
    cleaned = (name or "").split("(")[0].strip()
    return cleaned.split()[0] if cleaned else ""


def greeting(kind):
    """Someone we've paid before is greeted as a known correspondent; someone
    we're asking for details is introduced to."""
    if kind == EMAIL_NEED_DETAILS:
        return "this is Erin from Readwise!"
    return "hope you're well!"


def quarter_short(label):
    """"Q3 2026" -> "Q3"."""
    return (label or "").split()[0] if label else ""


def long_date(d):
    return d.strftime("%B %-d, %Y") if d else ""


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

    lines = [
        f"Hey {first_name(affiliate.name)}, {greeting(kind)}",
        "",
        f"We're preparing to process {quarter_short(quarter.label)} affiliate "
        f"payouts and I wanted to reach out to you with an update.",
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
    # Only someone we've paid before gets the deduction sentence; for a
    # first-time payee the earnings figure above already is the balance.
    if paid:
        earned += (
            f" Deducting previous payouts of {money.dollars(paid)}, we owe you "
            f"{money.dollars(owed)} this payout period."
        )
    lines.append(earned)

    lines += ["", _ask(kind, owed), "", SIGN_OFF]

    return SUBJECT.format(quarter=quarter.label), "\n".join(lines)


def _pct(value):
    """The share as it is written in an email: "40", not "40.0"."""
    return "" if value is None else money.percent(value)


def wants_invoice_attached(kind):
    """Only the confirm-these-details email carries an invoice PDF."""
    return kind == EMAIL_HAVE_DETAILS
