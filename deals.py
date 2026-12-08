"""Affiliate deals: what each term means, and what it is called in an email.

Every deal on file is a share of the revenue from the customers an affiliate
sent us, differing only in how long that share runs. The sheet writes the
term in its own words ("Year 1 Revenue"); this module is the one place that
maps those words onto a key, a label for the dashboard and the phrase Erin's
emails use ("for the first year").

A term we don't recognise is kept as UNKNOWN rather than guessed at — 13 rows
in the Q3 2026 sheet say "NA" and 7 are blank, and a blank deal is a question
for Erin, not a 33% default.
"""

import money

LIFETIME = "lifetime"
YEAR_1 = "year_1"
FIRST_2_YEARS = "first_2_years"
UNKNOWN = "unknown"

# key -> (dashboard label, the phrase an email uses after "affiliate share")
TERMS = {
    LIFETIME: ("Lifetime revenue", "for the lifetime of the user"),
    YEAR_1: ("Year 1 revenue", "for the first year"),
    FIRST_2_YEARS: ("First 2 years revenue", "for the first two years"),
    UNKNOWN: ("Not recorded", ""),
}

# What the spreadsheet writes in its "Deal Term" column, lowercased. Add a new
# wording here rather than reshaping the export.
ALIASES = {
    "lifetime revenue": LIFETIME,
    "lifetime": LIFETIME,
    "year 1 revenue": YEAR_1,
    "year 1": YEAR_1,
    "first year revenue": YEAR_1,
    "first 2 years revenue": FIRST_2_YEARS,
    "first two years revenue": FIRST_2_YEARS,
    "first 2 years": FIRST_2_YEARS,
}


def term_from(text):
    """The sheet's wording as a term key. Anything unrecognised is UNKNOWN."""
    if not text:
        return UNKNOWN
    return ALIASES.get(str(text).strip().lower(), UNKNOWN)


def label(term):
    return TERMS.get(term, TERMS[UNKNOWN])[0]


def phrase(term):
    """The clause an email puts after "your 40% affiliate share"."""
    return TERMS.get(term, TERMS[UNKNOWN])[1]


def describe(term, pct):
    """"40% of lifetime revenue" for the dashboard; "40%" alone when the term
    isn't recorded, and "Not recorded" when neither is."""
    if pct is None and term == UNKNOWN:
        return "Not recorded"
    if term == UNKNOWN:
        return f"{money.percent(pct)}%"
    if pct is None:
        return label(term)
    return f"{money.percent(pct)}% of {label(term).lower()}"


def owed(total_earnings_cents, paid_to_date_cents):
    """What we owe: everything earned, less everything already paid.

    Returns None if either side is unknown — an affiliate whose earnings
    haven't been computed has no balance, which is different from a balance of
    zero. A negative result means we overpaid, and is returned as it is; it is
    `payable` below that decides nothing is sent.
    """
    if total_earnings_cents is None or paid_to_date_cents is None:
        return None
    return total_earnings_cents - paid_to_date_cents


# The smallest balance worth sending. 0 would pay every positive balance.
#
# $100, confirmed by Erin 2026-12-08. A balance under this carries forward to
# the next quarter rather than being paid, the same way a negative one does.
#
# It was derived from the sheet before she confirmed it, and the derivation is
# worth keeping because it does not quite close: the Q3 2026 sheet's own
# "TOTAL TO BE PAID THIS QUARTER" cell reads $41,437, while its 142 positive
# balances add up to $46,851. A $100 minimum accounts for all but $102 of
# that $5,414 gap, and no other round threshold comes close. The residual
# $102 is still unexplained — if a later quarter shows the same small
# discrepancy, this is the first place to look, and the quarter page prints
# both figures so it stays visible rather than being quietly absorbed.
MINIMUM_PAYOUT_CENTS = 100 * 100


def payable(owed_cents):
    """Whether this balance gets paid out this quarter.

    Only a positive balance at or above `MINIMUM_PAYOUT_CENTS` does. An
    overpaid affiliate (one was $87 ahead at Q3 2026)
    carries the negative forward against future earnings rather than being
    asked for money back — which is why a quarter's payout total is larger
    than the net of its balances.
    """
    if owed_cents is None or owed_cents <= 0:
        return False
    return owed_cents >= MINIMUM_PAYOUT_CENTS


def conversion(full_onboards, converted_onboards):
    """Converted as a percentage of full onboards, or None if we can't say.

    Zero onboards is not a 0% conversion rate, it's no rate at all.
    """
    if not full_onboards or converted_onboards is None:
        return None
    return round(converted_onboards * 100 / full_onboards)


# A W-9 (US) or W-8 (non-US) is required once we have paid someone more than
# this in a calendar year. The sheet tracks it in three columns; the dashboard
# derives the third from the first two and flags any row where they disagree.
W9_THRESHOLD_CENTS = 2000 * 100


def needs_tax_form(paid_to_date_cents, has_form, owed_cents=0):
    """Whether we must collect a W-9/W-8 before paying.

    The test is what they will have been paid *once this payout goes out* —
    paid to date plus the balance we're about to send — not what they've been
    paid already. The form has to be in hand before the money crosses the
    threshold, not after.

    That is also the rule the spreadsheet uses: on the Q3 2026 sheet it
    reproduces the "Need W9/W8?" column exactly on all 175 rows, where
    testing payouts alone gets one row wrong — an affiliate who has been
    paid nothing and is owed $2,229.

    None when we don't know how much they've been paid.
    """
    if paid_to_date_cents is None:
        return None
    after_payout = paid_to_date_cents + max(owed_cents or 0, 0)
    return after_payout > W9_THRESHOLD_CENTS and not has_form
