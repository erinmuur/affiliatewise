"""Money in, money out.

Amounts are stored as integer cents everywhere. They arrive from the
spreadsheet as human-typed strings — thousands separators, a dollar sign,
accounting parentheses for a negative, a bare dash for "nothing here" — and
go back out as "$1,234" or "($87)".

A dash is not zero. An affiliate with no figure yet and an affiliate who
earned exactly nothing are different facts, so `parse` returns None for the
first and 0 for the second, and nothing in this module ever turns None into
0 on your behalf.
"""

import re

# Everything that means "no number", as opposed to a number that is zero.
BLANKS = {"", "-", "–", "—", "n/a", "na", "none", "tbd"}

_CLEAN = re.compile(r"[,$\s ]")


def parse(text):
    """A spreadsheet money cell as integer cents, or None if it states nothing.

    >>> parse("851,678")
    85167800
    >>> parse("(87)")
    -8700
    >>> parse("$41,437.50")
    4143750
    >>> parse("-") is None
    True
    """
    if text is None:
        return None
    s = str(text).strip()
    if s.lower() in BLANKS:
        return None

    negative = False
    # Accounting parentheses: (87) is -87.
    if s.startswith("(") and s.endswith(")"):
        negative = True
        s = s[1:-1]
    s = _CLEAN.sub("", s)
    if s.startswith("-"):
        negative = True
        s = s[1:]
    if not s:
        return None

    if not re.fullmatch(r"\d+(?:\.\d+)?", s):
        raise ValueError(f"not an amount: {text!r}")

    cents = int(round(float(s) * 100))
    return -cents if negative else cents


def parse_int(text):
    """A count cell ("20,991") as an int, or None if it states nothing."""
    if text is None:
        return None
    s = str(text).strip()
    if s.lower() in BLANKS:
        return None
    s = _CLEAN.sub("", s)
    if s.startswith("(") and s.endswith(")"):
        s = "-" + s[1:-1]
    if not re.fullmatch(r"-?\d+", s):
        raise ValueError(f"not a count: {text!r}")
    return int(s)


def parse_percent(text):
    """"40%" -> 40, "NA" -> None. Kept as a whole number of percent, which is
    how every deal on file is written."""
    if text is None:
        return None
    s = str(text).strip().rstrip("%").strip()
    if s.lower() in BLANKS:
        return None
    if not re.fullmatch(r"\d+(?:\.\d+)?", s):
        raise ValueError(f"not a percentage: {text!r}")
    value = float(s)
    return int(value) if value.is_integer() else value


def dollars(cents):
    """Cents as "$1,234", a negative as "($87)", None as an em dash. Whole
    dollars, because every figure in the affiliate sheet is whole dollars and
    a trailing .00 on 181 rows is noise."""
    if cents is None:
        return "—"
    whole = abs(cents) // 100
    frac = abs(cents) % 100
    body = f"{whole:,}" if frac == 0 else f"{whole:,}.{frac:02d}"
    return f"(${body})" if cents < 0 else f"${body}"


def plain(cents):
    """Cents as "1,234" with no sign decoration — for an invoice line."""
    if cents is None:
        return "—"
    whole = abs(cents) // 100
    frac = abs(cents) % 100
    body = f"{whole:,}" if frac == 0 else f"{whole:,}.{frac:02d}"
    return f"-{body}" if cents < 0 else body


def percent(value):
    """40.0 -> "40", 33.5 -> "33.5", None -> an em dash.

    Deal percentages come back off a Float column, so a whole number arrives
    as 20.0 and must not be printed that way.
    """
    if value is None:
        return "—"
    return str(int(value)) if float(value).is_integer() else str(value)
