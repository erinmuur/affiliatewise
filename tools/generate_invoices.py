"""Generate this quarter's invoice PDFs, on Erin's Mac.

    ./venv/bin/python tools/generate_invoices.py
    ./venv/bin/python tools/generate_invoices.py --apply
    ./venv/bin/python tools/generate_invoices.py --apply --only dana@example.com

Dry run unless `--apply`. Files land in `data/invoices/` — gitignored, and
never synced to the server: `tools/push_data.py` sends the database only.

It fills Erin's own Word template (`invoice_template.docx`) and converts it
with LibreOffice, so the invoices look exactly like the ones she has been
sending. Placeholders are listed in `invoices.spec`.

Who gets one is `invoices.can_issue`: a positive balance, payment details on
file, no outstanding W-9/W-8, not netted into someone else's row, and not one
of the affiliates who raise their own invoice. Everyone else is reported with
the reason, never skipped silently.

**Nothing here prints an invoice's contents.** The amount is shown so a dry
run can be checked; the bank details on the page are not, in the terminal or
in the log. This is local-only tooling — `requirements-invoices.txt`, not
`requirements.txt`.
"""

import argparse
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

TEMPLATE = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "invoice_template.docx",
)
SOFFICE = "/Applications/LibreOffice.app/Contents/MacOS/soffice"


def _replace_in_paragraph(para, replacements):
    """Replace placeholders in one paragraph, across split runs and breaks.

    Word splits a typed placeholder across several runs, so the text has to be
    joined, substituted and written back rather than edited run by run.
    """
    full = "".join(r.text for r in para.runs)
    for key, value in replacements.items():
        if key not in full:
            continue
        full = full.replace(key, value or "")
        if not para.runs:
            break
        segments = full.replace(" ", "\n").split("\n")
        if len(segments) == 1:
            para.runs[0].text = full
            for run in para.runs[1:]:
                run.text = ""
        else:
            for run in list(para.runs):
                para._p.remove(run._r)
            for i, segment in enumerate(segments):
                run = para.add_run(segment)
                if i < len(segments) - 1:
                    run.add_break()
        break


# Placeholders whose line is dropped entirely when there is no value.
# The template writes the label itself ("Phone: {Phone}"), so an empty value
# would otherwise print a bare "Phone:" with nothing after it (Erin,
# 2026-12-08). Four of the twelve Q3 invoices have no phone on file.
#
# Only for a placeholder that sits on a line of its own with its own label.
# {Address} is not one: it shares the block with the billing name, and an
# affiliate with no address should still have their name printed.
DROP_LINE_IF_EMPTY = ("{Phone}",)


def _drop_empty_line(para, replacements, keys=DROP_LINE_IF_EMPTY):
    """Remove this paragraph if it is a label whose value is empty.

    Returns True once the paragraph is gone, so the caller skips it.
    """
    full = "".join(r.text for r in para.runs)
    for key in keys:
        if key in full and not (replacements.get(key) or "").strip():
            para._element.getparent().remove(para._element)
            return True
    return False


def fill(document, replacements):
    for para in list(document.paragraphs):
        if _drop_empty_line(para, replacements):
            continue
        _replace_in_paragraph(para, replacements)
    for table in document.tables:
        for row in table.rows:
            for cell in row.cells:
                for para in list(cell.paragraphs):
                    if _drop_empty_line(para, replacements):
                        continue
                    _replace_in_paragraph(para, replacements)


def render(spec, out_dir, name):
    """Write one invoice. Returns its path."""
    from docx import Document

    os.makedirs(out_dir, exist_ok=True)
    document = Document(TEMPLATE)
    fill(document, spec)

    docx_path = os.path.join(out_dir, name.replace(".pdf", ".docx"))
    pdf_path = os.path.join(out_dir, name)
    document.save(docx_path)

    if not os.path.exists(SOFFICE):
        return docx_path

    subprocess.run(
        [SOFFICE, "--headless", "--convert-to", "pdf", "--outdir", out_dir,
         docx_path],
        capture_output=True, text=True, timeout=120,
    )
    if os.path.exists(pdf_path):
        os.remove(docx_path)
        return pdf_path
    return docx_path


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--apply", action="store_true",
                    help="write the files and record the invoice numbers")
    ap.add_argument("--only", action="append", default=[], metavar="EMAIL",
                    help="just this affiliate; repeatable")
    ap.add_argument("--quarter", help="quarter label; the latest by default")
    args = ap.parse_args(argv)

    import app as app_module
    import invoices as invoices_lib
    import money

    with app_module.app.app_context():
        from models import Affiliate, Invoice, Quarter, db

        if args.quarter:
            quarter = Quarter.query.filter_by(label=args.quarter).one_or_none()
            if quarter is None:
                print(f"no quarter called {args.quarter!r}")
                return 1
        else:
            quarter = Quarter.query.order_by(Quarter.as_of.desc()).first()
            if quarter is None:
                print("no quarter imported yet")
                return 1

        only = {e.strip().lower() for e in args.only if e.strip()}
        out_dir = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            "data", "invoices", quarter.label.replace(" ", "-"),
        )

        issuing, skipped = [], []
        for affiliate in Affiliate.query.order_by(Affiliate.name).all():
            if only and affiliate.email not in only:
                continue
            ok, reason = invoices_lib.can_issue(affiliate)
            if not ok:
                skipped.append((affiliate, reason))
                continue
            issuing.append(affiliate)

        print(f"\n{quarter.label} — {len(issuing)} invoice(s) to raise, "
              f"{len(skipped)} skipped")
        print(f"  into {out_dir}\n")
        for affiliate in issuing:
            print(f"    #{invoices_lib.next_number(affiliate):<4} "
                  f"{affiliate.name[:30]:32s} "
                  f"{money.dollars(affiliate.payable_cents):>12s}")

        if skipped:
            print("\n  skipped:")
            for affiliate, reason in skipped:
                print(f"    {affiliate.name[:30]:32s} {reason}")

        if not args.apply:
            print("\n  dry run — nothing written. Re-run with --apply.\n")
            return 0

        if not os.path.exists(TEMPLATE):
            print(f"\n  missing template: {TEMPLATE}\n")
            return 1
        if not os.path.exists(SOFFICE):
            print(f"\n  LibreOffice not found at {SOFFICE} — "
                  f"writing .docx files instead of PDFs.\n")

        written = 0
        for affiliate in issuing:
            number = invoices_lib.next_number(affiliate)
            spec = invoices_lib.spec(affiliate, quarter, number=number)
            name = invoices_lib.filename(affiliate, quarter)
            path = render(spec, out_dir, name)

            db.session.add(Invoice(
                affiliate_id=affiliate.id,
                quarter_id=quarter.id,
                number=number,
                amount_cents=affiliate.payable_cents,
                filename=os.path.basename(path),
            ))
            affiliate.payout.last_invoice_number = number
            written += 1
            # The file name, never the contents.
            print(f"    wrote {os.path.basename(path)}")

        db.session.commit()
        print(f"\n  {written} invoice(s) written; "
              f"each affiliate's last invoice number advanced.\n")
        return 0


if __name__ == "__main__":
    sys.exit(main())
