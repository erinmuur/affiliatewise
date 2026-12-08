import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import unittest

from support import AppCase

import importer

# A miniature of the real export: a title row, the quarter line, a blank, the
# header, then rows. All invented. Deliberately includes the shapes that have
# to be handled — a dash for "never paid", accounting parentheses for an
# overpayment, a `*` netting pair, a numbered-but-empty row, a row with no
# email, a duplicate address, and the trailing reconciliation block whose
# headers don't line up with its values.
SHEET = '''Affiliates,,,,,,,,,,,,,,,,,,,,,
"Q3 2026, as of Sep 30, 2026",,,,,,,,,,,,,,,,,,,,,
,,,,,,,,,,,,,,,,,,,,,
#,Name,Email,URL,Deal Term,Deal %,Lifetime Revenue,Eligible Revenue,Total Earnings,Paid to Date,Total Owed,Full Onboards,Converted Onboards,Conversion,Have W9/W8?,Paid > $2000?,Need W9/W8?,Paid,Paid Notes,"Total Paid
This Quarter",Total Paid All Time,Total Matches Prior Quarter
1,Ada Lead,ada@example.com,/ada,"First 2 Years Revenue",40%,"851,678","479,740","191,896","191,327",569,"20,991","3,881",18%,Yes,Yes,No,,,-,"191,327",FALSE
2,Ben Never,ben@example.com,/ben,Year 1 Revenue,50%,"12,296","4,457","2,229",-,"2,229",169,52,31%,No,Yes,Yes,,,-,-,FALSE
3,Cleo Over,cleo@example.com,/cleo,Year 1 Revenue,33%,"149,423","54,256","17,904","17,991",(87),"1,717",639,37%,Yes,Yes,No,,,-,"17,991",TRUE
4,Dee Carrier *,dee@example.com,/dee,Year 1 Revenue,33%,"3,042","1,142",377,"1,085",(510),80,13,16%,No,No,No,,,-,"1,085",FALSE
5,Eli Netted (Shared Co) *,eli@example.com,/eli,Year 1 Revenue,50%,"2,138",880,440,242,-,64,10,16%,No,No,No,,,-,242,FALSE
6,Fay Noemail,,/fay,Year 1 Revenue,33%,"1,000",500,165,0,165,50,10,20%,No,No,No,,,-,-,FALSE
7,Gus Dup,ada@example.com,/gus,Year 1 Revenue,33%,"1,000",500,165,0,165,50,10,20%,No,No,No,,,-,-,FALSE
8,,,,,,,,,,,,,,,,,,,,,
TOTAL,,,,,,"1,019,577","540,975","213,011","210,645","2,366",,,,,,,,,,,
,,,,,,,,,,,,,,,,,,,,,
TOTAL TO BE PAID THIS QUARTER,,,,,,,,,,"$2,963",,,,,,,,,,,
,,,,,,,,,,,,,,,,,,,,,
* Dee Carrier and Eli Netted share Shared Co. Their balances are netted and shown on Dee's row.,,,,,,,,,,,,,,,,,,,,,
'''


class Reading(AppCase):
    def setUp(self):
        super().setUp()
        handle, self.path = tempfile.mkstemp(suffix=".csv")
        with os.fdopen(handle, "w", encoding="utf-8") as f:
            f.write(SHEET)

    def tearDown(self):
        os.remove(self.path)
        super().tearDown()

    def plan(self, **kwargs):
        return importer.plan(self.db.session, self.path, **kwargs)

    def test_quarter_and_date(self):
        p = self.plan()
        self.assertEqual(p.quarter_label, "Q3 2026")
        self.assertEqual(p.as_of.isoformat(), "2026-09-30")

    def test_a_numbered_but_empty_row_is_skipped_not_held(self):
        p = self.plan()
        self.assertEqual(p.empty_rows, 1)
        self.assertNotIn("(blank)", [name for _, name, _ in p.holds])

    def test_a_row_with_no_email_is_held_with_its_line_number(self):
        p = self.plan()
        held = {name: (line, reason) for line, name, reason in p.holds}
        self.assertIn("Fay Noemail", held)
        self.assertEqual(held["Fay Noemail"][1], "no email address")
        # The sheet's own row number, which is what Erin sees.
        self.assertEqual(held["Fay Noemail"][0], "row 6")

    def test_a_duplicate_address_in_the_file_is_held_not_merged(self):
        p = self.plan()
        held = {name: reason for _, name, reason in p.holds}
        self.assertIn("Gus Dup", held)
        self.assertIn("duplicate of ada@example.com", held["Gus Dup"])

    def test_a_dash_in_paid_to_date_means_nothing_paid(self):
        """Proved by the sheet's own Total Owed column agreeing."""
        p = self.plan()
        ben = next(r for r in p.rows if r.email == "ben@example.com")
        self.assertEqual(ben.f["figures"]["paid_to_date_cents"], 0)
        self.assertEqual(ben.f["figures"]["reported_owed_cents"], 222900)
        # Ben's reading agrees with the sheet, which is what proves it. The
        # only disagreement is the netted carrier, whose reported balance
        # already has the other row folded into it.
        self.assertEqual([name for _, name, _, _ in p.disagreements],
                         ["Dee Carrier"])

    def test_an_overpayment_is_kept_negative(self):
        p = self.plan()
        cleo = next(r for r in p.rows if r.email == "cleo@example.com")
        self.assertEqual(cleo.f["figures"]["reported_owed_cents"], -8700)

    def test_netting_is_derived_from_the_figures_not_the_footnote(self):
        p = self.plan()
        self.assertEqual(len(p.netting), 1)
        netted, carrier = p.netting[0]
        self.assertEqual(netted.email, "eli@example.com")
        self.assertEqual(carrier.email, "dee@example.com")
        self.assertEqual(p.netting_holds, [])

    def test_the_footnote_is_reported_for_a_human_to_read(self):
        p = self.plan()
        self.assertEqual(len(p.footnotes), 1)
        self.assertIn("share Shared Co", p.footnotes[0])

    def test_the_trailing_reconciliation_block_is_ignored(self):
        p = self.plan()
        self.assertIn("Total Matches Prior Quarter", p.ignored_columns)
        self.assertEqual(p.unknown_columns, [])

    def test_a_netted_row_is_left_out_of_the_payout_total(self):
        p = self.plan()
        # Ada 569 + Ben 2,229 = 2,798. Cleo is overpaid, Dee's combined
        # balance is negative, Eli is netted into Dee.
        self.assertEqual(p.computed_totals["To be paid"], 279800)


class Applying(AppCase):
    def setUp(self):
        super().setUp()
        handle, self.path = tempfile.mkstemp(suffix=".csv")
        with os.fdopen(handle, "w", encoding="utf-8") as f:
            f.write(SHEET)

    def tearDown(self):
        os.remove(self.path)
        super().tearDown()

    def test_the_dry_run_counts_equal_what_apply_writes(self):
        """This has gone wrong twice in the sister project. Held rows carry
        figures that are never imported, so the plan's counts and the rows in
        the database must agree exactly."""
        from models import Affiliate, Statement

        p = importer.plan(self.db.session, self.path)
        planned = len(p.creates) + len(p.updates)
        self.assertEqual(planned, p.computed_totals["rows"])

        p.holds = []            # the two held rows are expected; accept the rest
        importer.apply(self.db.session, p)
        self.db.session.commit()

        self.assertEqual(Affiliate.query.count(), planned)
        self.assertEqual(Statement.query.count(), planned)

    def test_applying_refuses_while_rows_are_held(self):
        p = importer.plan(self.db.session, self.path)
        self.assertTrue(p.holds)
        with self.assertRaises(ValueError):
            importer.apply(self.db.session, p)

    def test_netting_is_written_as_a_link_between_two_affiliates(self):
        from models import Affiliate

        p = importer.plan(self.db.session, self.path)
        p.holds = []
        importer.apply(self.db.session, p)
        self.db.session.commit()

        eli = Affiliate.query.filter_by(email="eli@example.com").one()
        dee = Affiliate.query.filter_by(email="dee@example.com").one()
        self.assertEqual(eli.netted_into_id, dee.id)
        self.assertTrue(eli.is_netted_away)
        self.assertEqual([a.id for a in dee.nets_in], [eli.id])

    def test_a_blank_cell_never_overwrites_existing_data(self):
        from models import Affiliate

        p = importer.plan(self.db.session, self.path)
        p.holds = []
        importer.apply(self.db.session, p)
        self.db.session.commit()

        ada = Affiliate.query.filter_by(email="ada@example.com").one()
        ada.notes = "keep me"
        ada.url = "/custom"
        self.db.session.commit()

        # Re-import the same file: neither column is stated for Ada, so both
        # must survive. (`url` IS stated, so it comes back from the sheet.)
        p2 = importer.plan(self.db.session, self.path)
        p2.holds = []
        importer.apply(self.db.session, p2)
        self.db.session.commit()

        ada = Affiliate.query.filter_by(email="ada@example.com").one()
        self.assertEqual(ada.notes, "keep me")
        self.assertEqual(ada.url, "/ada")

    def test_reimporting_a_quarter_updates_rather_than_duplicates(self):
        from models import Quarter, Statement

        for _ in range(2):
            p = importer.plan(self.db.session, self.path)
            p.holds = []
            importer.apply(self.db.session, p)
            self.db.session.commit()

        self.assertEqual(Quarter.query.count(), 1)
        # Seven numbered rows with content, two of them held.
        self.assertEqual(Statement.query.count(), 5)

    def test_self_invoice_flag_is_set_from_the_command_line(self):
        from models import Affiliate

        p = importer.plan(self.db.session, self.path,
                          self_invoice_emails=["ada@example.com"])
        p.holds = []
        importer.apply(self.db.session, p)
        self.db.session.commit()

        self.assertTrue(
            Affiliate.query.filter_by(email="ada@example.com").one().self_invoices
        )
        self.assertFalse(
            Affiliate.query.filter_by(email="ben@example.com").one().self_invoices
        )


if __name__ == "__main__":
    unittest.main()
