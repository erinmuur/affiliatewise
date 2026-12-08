"""Read the quarterly affiliate summary report into the database.

`plan()` then `apply()`, never one without the other, and the CLI dry-runs
unless given `--apply`:

    ./venv/bin/python importer.py "Q3 2026 - Summary_Report.csv"
    ./venv/bin/python importer.py "Q3 2026 - Summary_Report.csv" --apply

The spreadsheet is the source of truth and is recomputed every quarter, so
re-running an updated export is the normal workflow. What that means here:

  - Columns are matched on **aliases** (`ALIASES`), not an exact header. A
    renamed column is a one-line addition here, not a reshape of the sheet.
  - Matching is on **lowercased email**. `Affiliate.email` is unique and is
    what everything keys on; names are not unique and are not trusted.
  - **A blank cell never overwrites existing data.** Partial exports happen.
  - Rows that can't be resolved are **held and reported with a line number**,
    never guessed at — no email, no name, a duplicate address in the file.
  - Unrecognized columns are **reported**, not silently dropped.
  - The whole file commits in one transaction.

Two things in this sheet need explaining, because they look like bugs:

  - **"Paid to Date" of "-" means nothing has been paid**, not that the figure
    is unknown. The sheet's own "Total Owed" column proves it: a row that
    shows a dash for payouts shows its full earnings as owed. So that one
    column reads a blank as zero, and every row is then checked against the
    sheet's Total Owed — a disagreement is reported, never corrected.
  - **A name ending in `*` marks a netting group**: two affiliates sharing one
    company, whose balances are combined and paid once. Within the group the
    row carrying a Total Owed figure is the one we pay, and the rows showing a
    dash are netted into it. That is derived from the figures, not from the
    footnote's prose, and anything ambiguous is held.

Everything past "Total Paid All Time" is ignored on purpose. Those trailing
columns are the spreadsheet's own prior-quarter reconciliation area, their
headers don't line up with their values, and the email that appears there
belongs to a different row.
"""

import argparse
import csv
import math
import os
import re
import sys
from datetime import datetime

import deals
import money

# Normalized header -> what we do with it.
ALIASES = {
    "#": "number",
    "name": "name",
    "email": "email",
    "url": "url",
    "deal term": "deal_term",
    "deal %": "deal_pct",
    "deal percent": "deal_pct",
    "lifetime revenue": "lifetime_revenue",
    "eligible revenue": "eligible_revenue",
    "total earnings": "total_earnings",
    "paid to date": "paid_to_date",
    "total owed": "reported_owed",
    "full onboards": "full_onboards",
    "converted onboards": "converted_onboards",
    "have w9/w8?": "has_tax_form",
    "have w9/w8": "has_tax_form",
    "paid notes": "notes",
}

# Recognized, read for cross-checking or deliberately unused. Listed so they
# aren't reported as unknown columns.
DERIVED = {"conversion", "paid > $2000?", "need w9/w8?", "paid"}

# The last column that belongs to an affiliate's row. Everything after it is
# the sheet's own reconciliation block — see the module docstring.
LAST_REAL_COLUMN = "total paid all time"
TRAILING_IGNORED = {"total paid this quarter", "total paid all time",
                    "total matches prior quarter"}

NETTING_MARK = "*"


def norm(header):
    return re.sub(r"\s+", " ", (header or "").strip().lower())


class Row:
    """One line of the sheet, already parsed but not yet resolved."""

    def __init__(self, line_number, fields):
        self.line = line_number
        self.f = fields

    def __getattr__(self, key):
        return self.f.get(key)


def _where(row):
    """How to refer to a row when reporting it.

    The sheet's own `#` column, because that is the row number Erin sees in
    the spreadsheet. A CSV record index would be off by one here anyway: the
    header cell "Total Paid\nThis Quarter" spans two physical lines.
    """
    number = (row.f.get("number") or "").strip()
    return f"row {number}" if number.isdigit() else f"line {row.line}"


class Plan:
    def __init__(self):
        self.quarter_label = None
        self.as_of = None
        self.source = None
        self.creates = []          # Row
        self.updates = []          # (Row, Affiliate)
        self.holds = []            # (line, name, reason)
        self.unknown_columns = []
        self.ignored_columns = []
        self.netting = []          # (netted Row, carrier Row)
        self.netting_holds = []    # (line, name, reason)
        self.disagreements = []    # (line, name, computed, reported)
        self.footnotes = []
        self.empty_rows = 0        # numbered rows with nothing in them
        self.sheet_totals = {}     # label -> {field: cents}, the TOTAL rows
        self.computed_totals = {}

    @property
    def rows(self):
        return [r for r in self.creates] + [r for r, _ in self.updates]

    @property
    def ok(self):
        return not self.holds and not self.netting_holds


# --- reading ------------------------------------------------------------------

def _quarter_from(lines):
    """("Q3 2026", date(2026, 9, 30)) out of `"Q3 2026, as of Sep 30, 2026"`."""
    for raw in lines[:6]:
        cell = next(iter(csv.reader([raw])), [""])[0].strip()
        m = re.match(r"^(Q[1-4]\s*\d{4})\s*,\s*as of\s+(.+)$", cell, re.I)
        if m:
            label = re.sub(r"\s+", " ", m.group(1)).upper()
            when = m.group(2).strip().rstrip(".")
            for fmt in ("%b %d, %Y", "%B %d, %Y", "%Y-%m-%d"):
                try:
                    return label, datetime.strptime(when, fmt).date()
                except ValueError:
                    continue
            raise ValueError(f"can't read the as-of date in {cell!r}")
    raise ValueError(
        'no quarter line found — expected a cell like "Q3 2026, as of Sep 30, 2026"'
    )


def read(path):
    """Parse the file. Returns a Plan with everything but the database work."""
    plan = Plan()
    plan.source = os.path.basename(path)

    with open(path, newline="", encoding="utf-8-sig") as f:
        lines = f.readlines()

    plan.quarter_label, plan.as_of = _quarter_from(lines)

    rows = list(csv.reader(lines))
    header_index = next(
        (i for i, r in enumerate(rows) if r and norm(r[0]) == "#"), None
    )
    if header_index is None:
        raise ValueError('no header row found — expected one starting with "#"')
    header = rows[header_index]

    # Map column index -> field, and note what we're skipping.
    fields = {}
    cut = len(header)
    for i, h in enumerate(header):
        key = norm(h)
        if key == LAST_REAL_COLUMN:
            cut = i + 1
    for i, h in enumerate(header):
        key = norm(h)
        if not key:
            continue
        if i >= cut or key in TRAILING_IGNORED:
            plan.ignored_columns.append(h.strip())
            continue
        if key in ALIASES:
            fields[i] = ALIASES[key]
        elif key in DERIVED:
            fields[i] = None          # recognized, read below or unused
            if key in ("paid > $2000?", "need w9/w8?"):
                fields[i] = key
        else:
            plan.unknown_columns.append(h.strip())

    def cell(record, index):
        return record[index].strip() if index < len(record) else ""

    parsed, totals = [], {}
    for n, record in enumerate(rows[header_index + 1:], start=header_index + 2):
        if not any(c.strip() for c in record):
            continue
        first = cell(record, 0)

        # The TOTAL rows and the footnote come after the affiliates.
        if first.upper().startswith("TOTAL"):
            label = re.sub(r"\s+", " ", first)
            stated = {}
            for i, field in fields.items():
                if not field or field in ("paid > $2000?", "need w9/w8?"):
                    continue
                value = cell(record, i)
                if not value:
                    continue
                try:
                    stated[field] = money.parse(value)
                except ValueError:
                    continue
            totals[label] = stated
            continue
        if first.startswith(NETTING_MARK):
            plan.footnotes.append(re.sub(r"\s+", " ", first))
            continue
        if not first.isdigit():
            continue

        got = {}
        for i, field in fields.items():
            value = cell(record, i)
            if field in ("paid > $2000?", "need w9/w8?"):
                got[field] = value
            elif field:
                got[field] = value
        parsed.append(Row(n, got))

    plan.sheet_totals = totals
    plan._parsed = parsed
    return plan


# --- resolving ----------------------------------------------------------------

def _figures(row):
    """The money and counts off one row, as cents and ints."""
    out = {
        "lifetime_revenue_cents": money.parse(row.lifetime_revenue),
        "eligible_revenue_cents": money.parse(row.eligible_revenue),
        "total_earnings_cents": money.parse(row.total_earnings),
        "reported_owed_cents": money.parse(row.reported_owed),
        "full_onboards": money.parse_int(row.full_onboards),
        "converted_onboards": money.parse_int(row.converted_onboards),
    }
    # The one column where a blank means zero rather than unknown; see the
    # module docstring. Checked against the sheet's own Total Owed below.
    paid = money.parse(row.paid_to_date)
    out["paid_to_date_cents"] = 0 if paid is None else paid
    return out


def _clean_name(raw):
    """"Jo Example (Studio Co) *" -> "Jo Example (Studio Co)"."""
    return re.sub(r"\s*\*+\s*$", "", (raw or "").strip()).strip()


def plan(session, path, self_invoice_emails=()):
    """What this file would do. Nothing is written."""
    from models import Affiliate

    p = read(path)
    self_invoice = {e.strip().lower() for e in self_invoice_emails if e.strip()}

    seen_emails = {}
    resolved = []
    for row in p._parsed:
        name = _clean_name(row.name)
        email = (row.email or "").strip().lower()

        # The sheet carries a few numbered rows with nothing in them. That is
        # an empty row, not a row we failed to resolve, so it is counted and
        # skipped rather than reported as a problem needing Erin.
        if not any((row.f.get(k) or "").strip()
                   for k in row.f if k != "number"):
            p.empty_rows += 1
            continue
        if not name and not email:
            p.holds.append((_where(row), "(blank)", "no name and no email"))
            continue
        if not email:
            p.holds.append((_where(row), name, "no email address"))
            continue
        if not name:
            p.holds.append((_where(row), email, "no name"))
            continue
        if email in seen_emails:
            p.holds.append(
                (_where(row), name,
                 f"duplicate of {email}, already on {seen_emails[email]}")
            )
            continue
        seen_emails[email] = _where(row)

        row.f["name"] = name
        row.f["email"] = email
        row.f["netted_mark"] = bool(re.search(r"\*+\s*$", (row.f.get("name_raw") or
                                                           row.name or "")))
        resolved.append(row)

    # The `*` marker survives on the raw cell, so re-read it from the source.
    for row in resolved:
        row.f["netted_mark"] = row.line in _starred_lines(path)

    for row in resolved:
        existing = session.query(Affiliate).filter_by(email=row.email).one_or_none()
        if existing is None:
            p.creates.append(row)
        else:
            p.updates.append((row, existing))

        figures = _figures(row)
        row.f["figures"] = figures
        row.f["self_invoices"] = row.email in self_invoice

        computed = deals.owed(
            figures["total_earnings_cents"], figures["paid_to_date_cents"]
        )
        reported = figures["reported_owed_cents"]
        if reported is not None and computed is not None and reported != computed:
            p.disagreements.append((_where(row), row.name, computed, reported))

    _plan_netting(p, resolved)
    _plan_totals(p, resolved)
    return p


def _starred_lines(path):
    """Line numbers whose Name cell ends in `*`. Read from the file so the
    marker can't be lost by name cleaning."""
    if not hasattr(_starred_lines, "_cache"):
        _starred_lines._cache = {}
    if path in _starred_lines._cache:
        return _starred_lines._cache[path]

    out = set()
    with open(path, newline="", encoding="utf-8-sig") as f:
        for n, record in enumerate(csv.reader(f), start=1):
            if len(record) > 1 and record[0].strip().isdigit():
                if re.search(r"\*+\s*$", record[1].strip()):
                    out.add(n)
    _starred_lines._cache[path] = out
    return out


def _plan_netting(p, resolved):
    """Work out who is netted into whom, from the figures rather than prose.

    A netting group is the rows marked `*`. The row carrying a Total Owed
    figure is the one we pay; rows showing a dash are netted into it. Any
    other shape is held for Erin rather than guessed at.
    """
    group = [r for r in resolved if r.f.get("netted_mark")]
    if not group:
        return

    carriers = [r for r in group if r.f["figures"]["reported_owed_cents"] is not None]
    netted = [r for r in group if r.f["figures"]["reported_owed_cents"] is None]

    if len(carriers) != 1 or not netted:
        for r in group:
            p.netting_holds.append(
                (_where(r), r.name,
                 f"marked '{NETTING_MARK}' but the group has {len(carriers)} rows "
                 f"with a balance and {len(netted)} without — can't tell who is paid")
            )
        return

    carrier = carriers[0]
    for r in netted:
        p.netting.append((r, carrier))


def _plan_totals(p, resolved):
    """Our totals beside the sheet's, so a misread column shows up as a sum
    that doesn't match rather than as quietly wrong figures."""
    figures = [r.f["figures"] for r in resolved]
    netted_lines = {r.line for r, _ in p.netting}

    owed = [
        deals.owed(f["total_earnings_cents"], f["paid_to_date_cents"])
        for f in figures
    ]
    # What goes out: positive balances only, and nothing on a netted row,
    # whose balance is already inside its carrier's reported figure.
    payable = []
    for row, f in zip(resolved, figures):
        if row.line in netted_lines:
            continue
        reported = f["reported_owed_cents"]
        balance = reported if reported is not None else deals.owed(
            f["total_earnings_cents"], f["paid_to_date_cents"]
        )
        if deals.payable(balance):
            payable.append(balance)

    from models import sum_known

    p.computed_totals = {
        "rows": len(resolved),
        # The sheet's own Total Owed column, added up. Kept apart from our
        # computed balance so the report can show where the spreadsheet
        # disagrees with itself.
        "sheet column": sum_known(f["reported_owed_cents"] for f in figures),
        "Lifetime Revenue": sum_known(f["lifetime_revenue_cents"] for f in figures),
        "Eligible Revenue": sum_known(f["eligible_revenue_cents"] for f in figures),
        "Total Earnings": sum_known(f["total_earnings_cents"] for f in figures),
        "Paid to Date": sum_known(f["paid_to_date_cents"] for f in figures),
        "Total Owed": sum_known(owed),
        "To be paid": sum_known(payable),
    }


# --- applying -----------------------------------------------------------------

def apply(session, p):
    """Write the plan. One transaction; the caller commits."""
    from models import Affiliate, Quarter, Statement

    if not p.ok:
        raise ValueError("plan has held rows; resolve them before applying")

    quarter = session.query(Quarter).filter_by(label=p.quarter_label).one_or_none()
    if quarter is None:
        quarter = Quarter(label=p.quarter_label, as_of=p.as_of, source=p.source)
        session.add(quarter)
    else:
        quarter.as_of = p.as_of
        quarter.source = p.source
    session.flush()

    by_email = {}

    def write(row, affiliate):
        """Fill an affiliate from a row. A blank cell never overwrites."""
        if row.name:
            affiliate.name = row.name
        if row.url:
            affiliate.url = row.url
        number = money.parse_int(row.number)
        if number is not None:
            affiliate.number = number

        term = deals.term_from(row.deal_term)
        if term != deals.UNKNOWN:
            affiliate.deal_term = term
        pct = money.parse_percent(row.deal_pct)
        if pct is not None:
            affiliate.deal_pct = pct

        have = (row.has_tax_form or "").strip().lower()
        if have in ("yes", "y", "true"):
            affiliate.has_tax_form = True
        elif have in ("no", "n", "false"):
            affiliate.has_tax_form = False

        if row.f.get("self_invoices"):
            affiliate.self_invoices = True
        if (row.notes or "").strip():
            affiliate.notes = row.notes.strip()

    for row in p.creates:
        affiliate = Affiliate(name=row.name, email=row.email)
        session.add(affiliate)
        write(row, affiliate)
        by_email[row.email] = affiliate

    for row, affiliate in p.updates:
        write(row, affiliate)
        by_email[row.email] = affiliate

    session.flush()

    # Netting, in a second pass so both sides exist.
    for netted_row, carrier_row in p.netting:
        netted = by_email[netted_row.email]
        carrier = by_email[carrier_row.email]
        netted.netted_into = carrier

    # One statement per affiliate for this quarter; re-importing the same
    # quarter updates it in place rather than stacking duplicates.
    for row in p.rows:
        affiliate = by_email[row.email]
        statement = (
            session.query(Statement)
            .filter_by(quarter_id=quarter.id, affiliate_id=affiliate.id)
            .one_or_none()
        )
        if statement is None:
            statement = Statement(quarter_id=quarter.id, affiliate_id=affiliate.id)
            session.add(statement)

        statement.deal_term = deals.term_from(row.deal_term)
        statement.deal_pct = money.parse_percent(row.deal_pct)
        for key, value in row.f["figures"].items():
            setattr(statement, key, value)

    session.flush()
    return quarter


# --- CLI ----------------------------------------------------------------------

def _report(p):
    stated = p.sheet_totals.get("TOTAL", {})
    to_be_paid = next(
        (v for k, v in p.sheet_totals.items()
         if "TO BE PAID THIS QUARTER" in k.upper()), {},
    )

    print(f"\n{p.source}")
    print(f"  quarter: {p.quarter_label}, as of {p.as_of}")
    print(f"  rows:    {p.computed_totals.get('rows', 0)}"
          f"  ({len(p.creates)} new, {len(p.updates)} existing)"
          + (f", {p.empty_rows} empty rows skipped" if p.empty_rows else ""))

    if p.unknown_columns:
        print("\n  columns this importer doesn't know "
              "(nothing was read from them):")
        for c in p.unknown_columns:
            print(f"    - {c!r}  → add it to ALIASES if it matters")
    if p.ignored_columns:
        print("\n  ignored the sheet's prior-quarter reconciliation block: "
              + ", ".join(repr(c) for c in p.ignored_columns))

    print("\n  column totals — ours, then the sheet's TOTAL row:")
    # (our label, the field name the sheet's TOTAL row lands under)
    columns = (
        ("Lifetime Revenue", "lifetime_revenue"),
        ("Eligible Revenue", "eligible_revenue"),
        ("Total Earnings", "total_earnings"),
        ("Paid to Date", "paid_to_date"),
    )
    tolerance = _tolerance(p.computed_totals.get("rows", 0))
    for label, field in columns:
        _line(label, p.computed_totals.get(label), stated.get(field), tolerance)

    print("\n  balances:")
    _line("Net balance", p.computed_totals.get("Total Owed"),
          stated.get("reported_owed"), tolerance)
    _line("To be paid", p.computed_totals.get("To be paid"),
          to_be_paid.get("reported_owed"), tolerance)

    # The spreadsheet's own Total Owed column, added up, against the single
    # figure its TOTAL row states. These should be the same number.
    column = p.computed_totals.get("sheet column")
    cell = stated.get("reported_owed")
    if (column is not None and cell is not None
            and abs(column - cell) > tolerance):
        print(f"\n  the sheet disagrees with itself: its Total Owed column adds "
              f"up to {money.dollars(column)}, but its TOTAL row states "
              f"{money.dollars(cell)} "
              f"— a gap of {money.dollars(cell - column)}.")

    if p.netting:
        print("\n  netted (paid once, on the other row):")
        for netted, carrier in p.netting:
            print(f"    {_where(netted)}: {netted.name}  →  {carrier.name}")
    for note in p.footnotes:
        print(f"\n  footnote in the sheet: {note}")

    if p.disagreements:
        print(f"\n  {len(p.disagreements)} row(s) where earnings − payouts isn't "
              f"the sheet's Total Owed (reported, not corrected):")
        for where, name, computed, reported in p.disagreements:
            print(f"    {where}: {name} — ours {money.dollars(computed)}, "
                  f"sheet {money.dollars(reported)}")

    if p.holds or p.netting_holds:
        print(f"\n  HELD — {len(p.holds) + len(p.netting_holds)} row(s) not "
              f"imported:")
        for where, name, reason in p.holds + p.netting_holds:
            print(f"    {where}: {name} — {reason}")
    print()


def _tolerance(rows):
    """How far a total may differ from the sheet's before it means something.

    The sheet displays whole dollars but totals the unrounded values, so our
    sum of its rounded rows drifts. Summing N values each rounded to the
    nearest dollar drifts by about $0.50 x sqrt(N); three times that is the
    line between rounding and a column we've misread.
    """
    return int(round(3 * 0.5 * math.sqrt(max(rows, 1)))) * 100


def _line(label, ours, theirs, tolerance=0):
    """One total, ours beside the sheet's, with the difference if any."""
    flag = ""
    if theirs is not None and ours is not None:
        difference = ours - theirs
        if difference == 0:
            flag = "  ✓"
        elif abs(difference) <= tolerance:
            flag = f"  ✓ {money.dollars(abs(difference))} apart, rounding"
        else:
            direction = "higher" if difference > 0 else "lower"
            flag = f"  ✗ ours is {money.dollars(abs(difference))} {direction}"
    shown = f"sheet {money.dollars(theirs)}" if theirs is not None else ""
    print(f"    {label:18s} {money.dollars(ours):>14s}  {shown:>18s}{flag}")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("csv_path")
    ap.add_argument("--apply", action="store_true",
                    help="write to the database (default is a dry run)")
    ap.add_argument("--self-invoice", action="append", default=[], metavar="EMAIL",
                    help="this affiliate raises their own invoice; repeatable")
    args = ap.parse_args(argv)

    import app as app_module

    with app_module.app.app_context():
        from models import db

        p = plan(db.session, args.csv_path, args.self_invoice)
        _report(p)

        if not args.apply:
            print("  dry run — nothing written. Re-run with --apply.\n")
            db.session.rollback()
            return 0 if p.ok else 1

        if not p.ok:
            print("  refusing to apply with held rows.\n")
            db.session.rollback()
            return 1

        quarter = apply(db.session, p)
        db.session.commit()
        print(f"  applied: {quarter.label}\n")
        return 0


if __name__ == "__main__":
    sys.exit(main())
