"""Invoice numbering and the fields an invoice prints.

Numbers are **per affiliate**, not global: the sheet Erin has been keeping
tracks a "Last Invoice #" against each person and they run from 1 upwards, so
each affiliate has their own sequence and the next one is simply theirs plus
one. Someone we've never invoiced starts at 1.

This module holds no rendering. The PDF is produced on Erin's Mac by
tools/generate_invoices.py, from her own Word template, because invoices
carry full bank details and belong in `data/invoices/` — gitignored, and
never synced to the server.
"""

from datetime import date

import money

FIRST_NUMBER = 1


def next_number(affiliate):
    """The number this affiliate's next invoice gets."""
    details = affiliate.payout
    last = details.last_invoice_number if details else None
    if last is None:
        return FIRST_NUMBER
    return last + 1


def can_issue(affiliate):
    """Whether we can raise an invoice, and why not if we can't.

    Returns (True, None) or (False, reason). An affiliate who raises their own
    invoice is not a failure — we simply don't produce one for them.
    """
    if affiliate.self_invoices:
        return False, "raises their own invoice"
    if affiliate.is_netted_away:
        into = affiliate.netted_into.name if affiliate.netted_into else "another row"
        return False, f"netted into {into}"
    if not affiliate.payable:
        return False, "nothing owed this quarter"
    details = affiliate.payout
    if details is None or not details.is_complete:
        return False, "no payment details on file"
    if affiliate.needs_tax_form:
        return False, "needs a W-9/W-8 first"
    return True, None


def spec(affiliate, quarter, number=None, issued_on=None):
    """The placeholder values for one invoice.

    Keys match the placeholders in Erin's Word template exactly, so the
    template needs no editing. `{Bank Details}` is the real, unmasked value —
    that is the whole point of an invoice — which is why nothing in this
    project ever logs or prints the result of this function.
    """
    ok, reason = can_issue(affiliate)
    if not ok:
        raise ValueError(f"{affiliate.name}: {reason}")

    details = affiliate.payout
    amount = affiliate.payable_cents

    return {
        "{Last Invoice #}": str(number if number is not None
                                else next_number(affiliate)),
        "{Date}": (issued_on or date.today()).strftime("%B %-d, %Y"),
        "{Billing Name}": details.billing_name or affiliate.name,
        "{Address}": details.address or "",
        "{Phone}": details.phone or "",
        "{Quarter}": quarter.label,
        "{Total Owed}": whole_dollars(amount),
        "{Payee}": details.payee or details.billing_name or affiliate.name,
        "{Bank Details}": details.bank_details or "",
    }


def whole_dollars(cents):
    """"569" for $569.

    The Word template prints `${Total Owed}.00`, so the placeholder must be
    whole dollars with no cents of its own. Every figure in the affiliate
    sheet is whole dollars; an amount that isn't raises rather than quietly
    printing the wrong number on an invoice.
    """
    if cents is None:
        raise ValueError("no amount to invoice")
    if cents % 100:
        raise ValueError(
            f"{money.dollars(cents)} has cents, which the invoice template "
            f"cannot print (it appends '.00')"
        )
    return f"{cents // 100:,}"


def filename(affiliate, quarter):
    """"Jo Example - 2026 - Q3 Invoice.pdf", as her existing files are named."""
    safe = "".join(
        c if c.isalnum() or c in "-_ " else "_" for c in (affiliate.name or "")
    ).strip()
    year = quarter.as_of.year if quarter.as_of else date.today().year
    short = quarter.label.split()[0] if quarter.label else ""
    return f"{safe} - {year} - {short} Invoice.pdf"
