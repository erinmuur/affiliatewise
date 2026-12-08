"""Filling Erin's Word template.

The template writes some labels itself, so a blank value would print the
label with nothing after it. Every affiliate here is invented.
"""

import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))

import generate_invoices as gen  # noqa: E402


def text_of(document):
    """Every non-empty line of the document, paragraphs and tables alike."""
    out = []
    for para in document.paragraphs:
        out.append("".join(r.text for r in para.runs))
    for table in document.tables:
        for row in table.rows:
            for cell in row.cells:
                for para in cell.paragraphs:
                    out.append("".join(r.text for r in para.runs))
    return [l for l in out if l.strip()]


def filled(**overrides):
    from docx import Document
    spec = {
        "{Last Invoice #}": "1",
        "{Date}": "December 8, 2026",
        "{Billing Name}": "Jo Example",
        "{Address}": "1 Example Ave\nSpringfield, IL 62701",
        "{Phone}": "555-0100",
        "{Quarter}": "Q3 2026",
        "{Total Owed}": "100",
        "{Payee}": "Jo Example",
        "{Bank Details}": "Bank: Example Savings",
    }
    spec.update(overrides)
    document = Document(gen.TEMPLATE)
    gen.fill(document, spec)
    return text_of(document)


class PhoneLine(unittest.TestCase):
    def test_a_phone_is_printed_with_its_label(self):
        self.assertIn("Phone: 555-0100", filled())

    def test_no_phone_drops_the_whole_line(self):
        """Not "Phone:" with nothing after it (Erin, 2026-12-08)."""
        lines = filled(**{"{Phone}": ""})
        self.assertFalse([l for l in lines if "Phone" in l],
                         "the Phone line should be gone entirely")

    def test_whitespace_counts_as_no_phone(self):
        self.assertFalse([l for l in filled(**{"{Phone}": "   "})
                          if "Phone" in l])

    def test_dropping_the_phone_keeps_the_rest_of_the_block(self):
        lines = filled(**{"{Phone}": ""})
        self.assertIn("Jo Example", lines)
        self.assertIn("1 Example Ave", "\n".join(lines))
        self.assertIn("Springfield, IL 62701", "\n".join(lines))

    def test_an_empty_address_still_prints_the_name(self):
        """{Address} is not a drop-the-line placeholder: it shares its block
        with the billing name, and two affiliates have no address."""
        lines = filled(**{"{Address}": ""})
        self.assertIn("Jo Example", lines)

    def test_no_placeholder_survives_a_fill(self):
        for line in filled(**{"{Phone}": "", "{Address}": ""}):
            self.assertNotIn("{", line, f"unfilled placeholder in {line!r}")


if __name__ == "__main__":
    unittest.main()
