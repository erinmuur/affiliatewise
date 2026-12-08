import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import deals


class Terms(unittest.TestCase):
    def test_the_sheets_wordings(self):
        self.assertEqual(deals.term_from("Lifetime Revenue"), deals.LIFETIME)
        self.assertEqual(deals.term_from("Year 1 Revenue"), deals.YEAR_1)
        self.assertEqual(
            deals.term_from("First 2 Years Revenue"), deals.FIRST_2_YEARS
        )

    def test_an_unknown_term_is_never_guessed(self):
        """13 rows in the Q3 2026 sheet say "NA" and 7 are blank. None of them
        may become a 33% default."""
        self.assertEqual(deals.term_from("NA"), deals.UNKNOWN)
        self.assertEqual(deals.term_from(""), deals.UNKNOWN)
        self.assertEqual(deals.term_from(None), deals.UNKNOWN)
        self.assertEqual(deals.term_from("Some New Deal"), deals.UNKNOWN)

    def test_email_phrasing(self):
        self.assertEqual(
            deals.phrase(deals.LIFETIME), "for the lifetime of the user"
        )
        self.assertEqual(deals.phrase(deals.YEAR_1), "for the first year")
        self.assertEqual(
            deals.phrase(deals.FIRST_2_YEARS), "for the first two years"
        )

    def test_an_unknown_term_has_no_email_phrasing(self):
        self.assertEqual(deals.phrase(deals.UNKNOWN), "")

    def test_describe(self):
        self.assertEqual(deals.describe(deals.YEAR_1, 33), "33% of year 1 revenue")
        self.assertEqual(deals.describe(deals.UNKNOWN, None), "Not recorded")


class Balances(unittest.TestCase):
    def test_owed_is_earnings_less_payouts(self):
        self.assertEqual(deals.owed(19189600, 19132700), 56900)

    def test_overpaid_stays_negative(self):
        self.assertEqual(deals.owed(1790400, 1799100), -8700)

    def test_unknown_earnings_means_no_balance_not_a_zero_balance(self):
        self.assertIsNone(deals.owed(None, 1000))
        self.assertIsNone(deals.owed(1000, None))

    def test_only_a_positive_balance_is_paid(self):
        self.assertTrue(deals.payable(56900))
        self.assertFalse(deals.payable(-8700))
        self.assertFalse(deals.payable(0))
        self.assertFalse(deals.payable(None))

    def test_a_balance_under_the_minimum_is_held(self):
        """$100, confirmed by Erin 2026-12-08. Without it the quarter raises
        a payment for every positive cent — 116 of them at Q3 2026, one for
        $4. The boundary is inclusive: exactly $100 is paid."""
        self.assertEqual(deals.MINIMUM_PAYOUT_CENTS, 10000)
        self.assertFalse(deals.payable(9900))
        self.assertTrue(deals.payable(10000))
        self.assertTrue(deals.payable(10100))

    def test_the_minimum_holds_a_balance_rather_than_writing_it_off(self):
        """A held balance is still owed — `owed` keeps it, and only
        `payable` says it isn't going out this quarter. It carries into the
        next statement the same way a negative one does."""
        self.assertEqual(deals.owed(1009900, 1000000), 9900)
        self.assertFalse(deals.payable(9900))


class Conversion(unittest.TestCase):
    def test_rounded_percentage(self):
        self.assertEqual(deals.conversion(20991, 3881), 18)

    def test_no_signups_is_no_rate_not_zero_percent(self):
        self.assertIsNone(deals.conversion(0, 0))
        self.assertIsNone(deals.conversion(None, 5))


class TaxForms(unittest.TestCase):
    def test_needed_once_past_the_threshold_without_one(self):
        self.assertTrue(deals.needs_tax_form(250000, has_form=False))

    def test_not_needed_if_we_hold_one(self):
        self.assertFalse(deals.needs_tax_form(250000, has_form=True))

    def test_not_needed_below_the_threshold(self):
        self.assertFalse(deals.needs_tax_form(100000, has_form=False))

    def test_this_payout_counts_towards_the_threshold(self):
        """Never paid, owed $2,229 — the form is needed before sending it,
        not after. This is the row the sheet gets right and a payouts-only
        rule gets wrong."""
        self.assertTrue(
            deals.needs_tax_form(0, has_form=False, owed_cents=222900)
        )

    def test_an_overpayment_does_not_count_towards_the_threshold(self):
        self.assertFalse(
            deals.needs_tax_form(100000, has_form=False, owed_cents=-500000)
        )

    def test_unknown_payouts_give_no_answer(self):
        self.assertIsNone(deals.needs_tax_form(None, has_form=False))


if __name__ == "__main__":
    unittest.main()
