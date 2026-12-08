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

import re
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


# The 50 states, DC and the territories whose addresses use the same shape.
# A two-letter code is only read as a state if it is one of these: without
# the check, "Maceio-AL. 57035-320" and "Example Kong, 99077" both look like a
# state and a ZIP from a distance.
US_STATES = {
    "AL", "AK", "AZ", "AR", "CA", "CO", "CT", "DE", "FL", "GA", "HI", "ID",
    "IL", "IN", "IA", "KS", "KY", "LA", "ME", "MD", "MA", "MI", "MN", "MS",
    "MO", "MT", "NE", "NV", "NH", "NJ", "NM", "NY", "NC", "ND", "OH", "OK",
    "OR", "PA", "RI", "SC", "SD", "TN", "TX", "UT", "VT", "VA", "WA", "WV",
    "WI", "WY", "DC", "PR", "VI", "GU", "AS", "MP",
}

# The tail of a US address: a state code, then a ZIP. The state may be
# followed by a comma but never a full stop -- "Maceio-AL." is a Brazilian
# state, not a US one, and must not match.
_STATE_ZIP = re.compile(
    r"[,\s]\s*(?P<state>[A-Z]{2}),?\s+(?P<zip>\d{5})"
    r"(?:\s*-\s*(?P<plus4>\d{4}))?\.?\s*$"
)

# A secondary unit goes on a line of its own.
_UNIT = re.compile(
    r"\s+(?P<unit>(?:apt|apartment|ste|suite|unit|fl|floor|rm|room|#)\.?\s*"
    r"[\w-]+)\s*,?$",
    re.I,
)


def _split_unit(street):
    """["123 Main St", "Apt 4"], or just ["123 Main St"].

    With no unit to lift out the line is returned untouched, punctuation
    included: a comma at the end of a line somebody wrote is theirs to keep
    (Erin, 2026-12-08). The comma before a unit is a separator this is
    consuming, so that one goes.
    """
    unit = _UNIT.search(street)
    if not unit:
        return [street]
    return [street[:unit.start()].rstrip(" ,"), unit.group("unit").strip()]


def _us_line(line):
    """One line as US address lines, or None if it isn't one.

    Anchored on the state and ZIP at the end and read backwards, because the
    city is the only part whose length can't be guessed from the front: a
    non-greedy match from the left turns "1 Example Blvd.  Springfield, IL
    62701" into a street of "1".
    """
    m = _STATE_ZIP.search(line)
    if not m or m.group("state") not in US_STATES:
        return None

    zip_code = m.group("zip")
    if m.group("plus4"):
        zip_code += "-" + m.group("plus4")

    head = line[:m.start()].rstrip(" ,")
    # The city is what follows the last comma, or a run of two or more
    # spaces; with neither, the line is the city on its own.
    cut = head.rfind(",")
    if cut == -1:
        gap = list(re.finditer(r"\s{2,}", head))
        cut = gap[-1].start() if gap else -1
        city = head[cut:].strip() if cut != -1 else head
    else:
        city = head[cut + 1:].strip()
    street = head[:cut].rstrip(" ,") if cut != -1 else ""

    out = _split_unit(street) if street else []
    out.append(f"{city.strip()}, {m.group('state')} {zip_code}")
    return [l for l in out if l]


def _is_city_line(line):
    """Whether a line is already "City, ST ZIP"."""
    m = re.match(r"^[^,]+,\s+([A-Z]{2})\s+\d{5}(?:-\d{4})?$", line or "")
    return bool(m and m.group(1) in US_STATES)


# How much of an address line fits the template's column. Measured from a
# rendered invoice: 42 characters fit, so 40 leaves room for wider glyphs.
ADDRESS_WIDTH = 40


def _wrap_at_commas(line, width=ADDRESS_WIDTH):
    """Break one over-long line at its commas, packing greedily.

    Two addresses on file are single-line Taiwanese ones. Left whole they
    wrapped wherever the column ran out -- mid-township in one case. Broken
    at commas they come out as street, then district and city, then country.

    A line that fits, or has no comma to break at, is returned untouched: a
    break invented mid-phrase would be this function guessing at an address
    convention it can't read.
    """
    if len(line) <= width or "," not in line:
        return [line]

    out, current = [], ""
    for part in [p.strip() for p in line.split(",") if p.strip()]:
        if not current:
            current = part
        elif len(current) + 2 + len(part) <= width:
            current = f"{current}, {part}"
        else:
            out.append(current)
            current = part
    if current:
        out.append(current)
    return out or [line]


def address_lines(address):
    """An address as the invoice should print it, line by line.

    Erin's layout (2026-12-08): the street, then the suite or apartment on a
    line of its own if there is one, then city, state and ZIP together on the
    next line.

    **Only a US address is rearranged**, and only when the state and ZIP at
    the end are unmistakable. Of the 28 addresses on file, 18 are already
    written on several lines and 13 are not US at all -- Taiwan, the
    Netherlands, Brazil, Ukraine -- and none of those has a
    street/unit/city-state-ZIP shape to be rearranged into. Those are never
    reordered, which is the rule the rest of this project uses for payment
    details: recognise it, or leave it alone; never guess.

    A line too long for the column is broken at its commas (Erin, 2026-12-08)
    so it breaks somewhere meaningful instead of wherever the text ran out.
    That is a change of line breaks only -- every part keeps its place, and
    nothing is added, dropped or reordered.

    **Punctuation at the end of a stored line is kept** (Erin, 2026-12-08).
    These lines were typed by a person or taken off their own invoice, and a
    trailing comma is theirs. Commas are still rewritten *inside* a line the
    US rule rebuilds, where they are separators being read rather than
    punctuation being printed.
    """
    lines = [l.strip() for l in (address or "").splitlines() if l.strip()]
    if not lines:
        return []

    out = []
    for line in lines:
        out.extend(_us_line(line) or [line])

    # A street that arrived on its own line can still carry a unit, which
    # only shows once the line under it is known to be the city.
    final = []
    for i, line in enumerate(out):
        if i + 1 < len(out) and _is_city_line(out[i + 1]) \
                and not _is_city_line(line):
            final.extend(_split_unit(line))
        else:
            final.append(line)
    wrapped = []
    for line in [l for l in final if l.strip()]:
        wrapped.extend(_wrap_at_commas(line))
    return wrapped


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
        "{Address}": "\n".join(address_lines(details.address)),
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
