import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import unittest

from support import AppCase, TEST_ROUTING

import invoices


class Numbering(AppCase):
    def test_sequences_are_per_affiliate_and_continue(self):
        a = self.affiliate("Quinn Seq")
        self.payout(a, "Quinn Seq", last_invoice_number=13)
        self.db.session.flush()
        self.assertEqual(invoices.next_number(a), 14)

    def test_a_first_invoice_starts_at_one(self):
        a = self.affiliate("Rene First")
        self.assertEqual(invoices.next_number(a), 1)
        self.payout(a, "Rene First", last_invoice_number=None)
        self.db.session.flush()
        self.assertEqual(invoices.next_number(a), 1)

    def test_two_affiliates_keep_separate_sequences(self):
        a = self.affiliate("Sasha One")
        b = self.affiliate("Toby Two")
        self.payout(a, "Sasha One", last_invoice_number=9)
        self.payout(b, "Toby Two", last_invoice_number=2)
        self.db.session.flush()
        self.assertEqual(invoices.next_number(a), 10)
        self.assertEqual(invoices.next_number(b), 3)


class Gating(AppCase):
    def setUp(self):
        super().setUp()
        self.q = self.quarter()

    def test_a_ready_affiliate_can_be_invoiced(self):
        a = self.affiliate("Uma Ready", has_tax_form=True)
        self.payout(a, "Uma Ready")
        self.statement(a, self.q, earnings=50000, paid=0)
        self.db.session.flush()
        self.assertEqual(invoices.can_issue(a), (True, None))

    def test_we_never_raise_one_for_a_self_invoicer(self):
        a = self.affiliate("Vic Own", self_invoices=True)
        self.payout(a, "Vic Own")
        self.statement(a, self.q, earnings=50000, paid=0)
        self.db.session.flush()
        ok, reason = invoices.can_issue(a)
        self.assertFalse(ok)
        self.assertEqual(reason, "raises their own invoice")

    def test_nothing_owed_means_no_invoice(self):
        a = self.affiliate("Wes Square")
        self.payout(a, "Wes Square")
        self.statement(a, self.q, earnings=50000, paid=50000)
        self.db.session.flush()
        self.assertEqual(invoices.can_issue(a)[1], "nothing owed this quarter")

    def test_missing_details_means_no_invoice(self):
        a = self.affiliate("Xan Nodetails")
        self.statement(a, self.q, earnings=50000, paid=0)
        self.db.session.flush()
        self.assertEqual(invoices.can_issue(a)[1], "no payment details on file")

    def test_a_needed_tax_form_blocks_the_invoice(self):
        a = self.affiliate("Yara Taxform")
        self.payout(a, "Yara Taxform")
        self.statement(a, self.q, earnings=500000, paid=300000)
        self.db.session.flush()
        self.assertEqual(invoices.can_issue(a)[1], "needs a W-9/W-8 first")

    def test_a_netted_affiliate_is_never_invoiced(self):
        carrier = self.affiliate("Zed Carrier")
        other = self.affiliate("Ana Netted")
        other.netted_into = carrier
        self.payout(other, "Ana Netted")
        self.statement(other, self.q, earnings=50000, paid=0)
        self.db.session.flush()
        self.assertIn("netted into", invoices.can_issue(other)[1])


class Spec(AppCase):
    def test_placeholders_match_the_word_template(self):
        q = self.quarter()
        a = self.affiliate("Bo Invoice", has_tax_form=True)
        self.payout(a, "Bo Invoice", last_invoice_number=4)
        self.statement(a, q, earnings=56900, paid=0)
        self.db.session.flush()

        spec = invoices.spec(a, q)
        self.assertEqual(
            set(spec),
            {"{Last Invoice #}", "{Date}", "{Billing Name}", "{Address}",
             "{Phone}", "{Quarter}", "{Total Owed}", "{Payee}",
             "{Bank Details}"},
        )
        self.assertEqual(spec["{Last Invoice #}"], "5")
        self.assertEqual(spec["{Quarter}"], "Q3 2026")
        # No dollar sign and no parentheses — the template prints the symbol.
        self.assertEqual(spec["{Total Owed}"], "569")

    def test_the_invoice_carries_the_real_bank_details(self):
        """Masking is for the screen. An invoice is the one place the full
        value is meant to appear."""
        q = self.quarter()
        a = self.affiliate("Cleo Real", has_tax_form=True)
        self.payout(a, "Cleo Real")
        self.statement(a, q, earnings=50000, paid=0)
        self.db.session.flush()
        self.assertIn(TEST_ROUTING, invoices.spec(a, q)["{Bank Details}"])

    def test_it_refuses_rather_than_invoicing_someone_ineligible(self):
        q = self.quarter()
        a = self.affiliate("Dax Blocked")
        self.statement(a, q, earnings=50000, paid=0)
        self.db.session.flush()
        with self.assertRaises(ValueError):
            invoices.spec(a, q)

    def test_filename(self):
        q = self.quarter()
        a = self.affiliate("Eve Named")
        self.assertEqual(invoices.filename(a, q), "Eve Named - 2026 - Q3 Invoice.pdf")


if __name__ == "__main__":
    unittest.main()
