import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import unittest

from support import AppCase, TEST_ROUTING


class Netting(AppCase):
    """Two affiliates sharing one company are paid once, on one row."""

    def setUp(self):
        super().setUp()
        self.q = self.quarter()
        self.carrier = self.affiliate("Robin Carrier")
        self.other = self.affiliate("Sam Shared")
        self.other.netted_into = self.carrier
        # Carrier is $708 overpaid; the other is $198 up.
        self.statement(self.carrier, self.q, earnings=37700, paid=108500)
        self.statement(self.other, self.q, earnings=44000, paid=24200)
        self.db.session.flush()

    def test_the_combined_balance_lands_on_the_carrier(self):
        self.assertEqual(self.carrier.owed_cents, -70800)
        self.assertEqual(self.other.owed_cents, 19800)
        self.assertEqual(self.carrier.combined_owed_cents, -51000)

    def test_a_negative_combined_balance_pays_nobody(self):
        self.assertFalse(self.carrier.payable)
        self.assertIsNone(self.carrier.payable_cents)

    def test_the_netted_affiliate_is_never_paid_directly(self):
        self.assertTrue(self.other.is_netted_away)
        self.assertIsNone(self.other.payable_cents)
        self.assertIn("do not pay separately", " ".join(self.other.blockers))

    def test_a_positive_combined_balance_is_paid_on_the_carrier_only(self):
        self.carrier.statements[0].paid_to_date_cents = 0
        self.db.session.flush()
        self.assertEqual(self.carrier.combined_owed_cents, 57500)
        self.assertEqual(self.carrier.payable_cents, 57500)
        self.assertIsNone(self.other.payable_cents)

    def test_quarter_total_counts_the_pair_once(self):
        self.carrier.statements[0].paid_to_date_cents = 0
        self.db.session.flush()
        # 37700 + 19800, not 37700 + 19800 + 19800.
        self.assertEqual(self.q.to_be_paid_cents, 57500)


class QuarterTotals(AppCase):
    def test_overpaid_affiliates_lower_the_net_but_not_the_payout(self):
        q = self.quarter()
        up = self.affiliate("Alex Up")
        down = self.affiliate("Blake Down")
        self.statement(up, q, earnings=50000, paid=0)        # +$500
        self.statement(down, q, earnings=1000, paid=9700)    # -$87
        self.db.session.flush()

        self.assertEqual(q.total_owed_cents, 50000 - 8700)   # net $413
        self.assertEqual(q.to_be_paid_cents, 50000)          # we send $500

    def test_totals_skip_unknown_figures_rather_than_calling_them_zero(self):
        q = self.quarter()
        known = self.affiliate("Known Person")
        unknown = self.affiliate("Unknown Person")
        self.statement(known, q, revenue=100000)
        self.statement(unknown, q, revenue=None)
        self.db.session.flush()
        self.assertEqual(q.lifetime_revenue_cents, 100000)


class EmailKind(AppCase):
    def test_self_invoicer_gets_their_own_email_even_with_details_on_file(self):
        a = self.affiliate("Casey Big", self_invoices=True)
        self.payout(a, "Casey Big")
        self.db.session.flush()
        self.assertEqual(a.email_kind, "generates_own_invoice")

    def test_details_on_file_asks_for_confirmation(self):
        a = self.affiliate("Dana Example")
        self.payout(a)
        self.db.session.flush()
        self.assertEqual(a.email_kind, "have_payment_details")

    def test_no_details_asks_for_them(self):
        a = self.affiliate("Eli Nodetails")
        self.assertEqual(a.email_kind, "need_payment_details")

    def test_details_without_bank_numbers_are_not_complete(self):
        a = self.affiliate("Fran Partial")
        self.payout(a, "Fran Partial", bank_details="")
        self.db.session.flush()
        self.assertFalse(a.payout_ready)
        self.assertEqual(a.email_kind, "need_payment_details")


class Masking(AppCase):
    def test_long_digit_runs_are_masked_to_their_last_four(self):
        a = self.affiliate("Gale Masked")
        d = self.payout(a, "Gale Masked")
        self.db.session.flush()
        shown = d.masked_bank_details
        self.assertNotIn("1234567890", shown)
        self.assertNotIn(TEST_ROUTING, shown)
        self.assertIn("7890", shown)
        self.assertIn("Test Bank", shown)


class Blockers(AppCase):
    def test_a_missing_deal_term_blocks(self):
        a = self.affiliate("Hana Nodeal", term="unknown", pct=None)
        self.assertIn("deal term not recorded", a.blockers)

    def test_a_needed_tax_form_blocks(self):
        q = self.quarter()
        a = self.affiliate("Ira Taxform")
        self.payout(a, "Ira Taxform")
        self.statement(a, q, earnings=500000, paid=300000)
        self.db.session.flush()
        self.assertIn("needs a W-9/W-8", a.blockers)

    def test_a_clean_affiliate_has_no_blockers(self):
        q = self.quarter()
        a = self.affiliate("Jo Clean", has_tax_form=True)
        self.payout(a, "Jo Clean")
        self.statement(a, q, earnings=50000, paid=0)
        self.db.session.flush()
        self.assertEqual(a.blockers, [])


if __name__ == "__main__":
    unittest.main()
