import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import unittest

from support import AppCase, TEST_ROUTING

import outreach


class Rendering(AppCase):
    def setUp(self):
        super().setUp()
        self.q = self.quarter()

    def test_have_details_asks_to_confirm_the_invoice(self):
        a = self.affiliate("Kim Confirm", pct=50, term="lifetime")
        self.payout(a, "Kim Confirm")
        self.statement(a, self.q, revenue=561700, earnings=280800,
                       paid=226700, signups=162, converted=43)
        self.db.session.flush()

        subject, body = outreach.render(a, self.q)
        self.assertEqual(subject, "Readwise Q3 affiliate payout")
        self.assertTrue(body.startswith(
            "Hey Kim, hope everything is going well in your world :)"))
        self.assertIn("162 sign-ups", body)
        self.assertIn("43 have converted to customers (27%)", body)
        self.assertIn("$5,617 in revenue to date", body)
        self.assertIn("50% affiliate share for the lifetime of the user", body)
        self.assertIn("you've earned $2,808 so far", body)
        self.assertIn("Deducting previous payouts of $2,267", body)
        self.assertIn("we owe you $541 this payout period", body)
        self.assertIn("confirm the payment details on the attached invoice", body)
        self.assertIn("Warmly,\nErin", body)

    def test_need_details_introduces_erin_and_asks_for_banking(self):
        a = self.affiliate("Lee Newcomer", pct=30, term="year_1")
        self.statement(a, self.q, revenue=49800, earnings=14900, paid=0,
                       signups=181, converted=6)
        self.db.session.flush()

        _, body = outreach.render(a, self.q)
        self.assertTrue(body.startswith(
            "Hey Lee, this is Erin here at Readwise!"))
        self.assertIn("30% affiliate share for the first year", body)
        self.assertIn("can you please send back your banking information?", body)
        self.assertIn("\nRouting #", body)

    def test_no_prior_payouts_means_no_deduction_sentence(self):
        a = self.affiliate("Lee Newcomer", pct=30)
        self.statement(a, self.q, earnings=14900, paid=0)
        self.db.session.flush()
        _, body = outreach.render(a, self.q)
        self.assertNotIn("Deducting previous payouts", body)

    def test_self_invoicer_is_asked_for_an_invoice_for_the_exact_amount(self):
        a = self.affiliate("Max Own", pct=40, term="first_2_years",
                           self_invoices=True)
        self.statement(a, self.q, earnings=19189600, paid=19132700)
        self.db.session.flush()
        _, body = outreach.render(a, self.q)
        self.assertIn("40% affiliate share for the first two years", body)
        self.assertIn("can you pass along an invoice for $569?", body)

    def test_a_missing_figure_refuses_rather_than_writing_zero(self):
        a = self.affiliate("Nia Blank")
        self.statement(a, self.q, earnings=None)
        self.db.session.flush()
        with self.assertRaises(ValueError) as caught:
            outreach.render(a, self.q)
        self.assertIn("total earnings", str(caught.exception))

    def test_an_unrecorded_deal_term_refuses(self):
        a = self.affiliate("Omar Nodeal", term="unknown", pct=33)
        self.statement(a, self.q)
        self.db.session.flush()
        with self.assertRaises(ValueError) as caught:
            outreach.render(a, self.q)
        self.assertIn("deal term not recorded", str(caught.exception))

    def test_first_name_only_from_a_company_suffixed_name(self):
        self.assertEqual(outreach.first_name("Steph Example (Studio Co)"), "Steph")


class NoSecretsInEmails(AppCase):
    """An email body must never carry payment details. They reach the
    affiliate on the attached invoice, nowhere else."""

    def test_no_account_or_routing_number_reaches_an_email_body(self):
        q = self.quarter()
        a = self.affiliate("Pat Private", pct=50, term="lifetime")
        self.payout(a, "Pat Private")
        self.statement(a, q, earnings=100000, paid=50000)
        self.db.session.flush()

        _, body = outreach.render(a, q)
        self.assertNotIn("1234567890", body)
        self.assertNotIn(TEST_ROUTING, body)
        self.assertNotIn("Test Bank", body)
        self.assertNotIn("1 Test Street", body)

    def test_only_the_confirm_email_carries_an_invoice(self):
        self.assertTrue(outreach.wants_invoice_attached("have_payment_details"))
        self.assertFalse(outreach.wants_invoice_attached("need_payment_details"))
        self.assertFalse(outreach.wants_invoice_attached("generates_own_invoice"))

    def test_the_thank_you_reply_carries_no_payment_details_either(self):
        """It is sent precisely because the details just arrived, so this is
        the easiest place to leak them."""
        a = self.affiliate("Pat Private", pct=50, term="lifetime")
        self.payout(a, "Pat Private")
        self.db.session.flush()

        body, _ = outreach.thanks(a)
        self.assertNotIn("1234567890", body)
        self.assertNotIn(TEST_ROUTING, body)
        self.assertNotIn("Test Bank", body)


class FirstPayment(AppCase):
    """Template 3's wording is only true for someone who has never been paid.
    Three of the ten who need details at Q3 2026 have been paid before."""

    def test_a_first_timer_gets_the_first_payment_subject(self):
        q = self.quarter()
        a = self.affiliate("New Person", pct=50, term="year_1")
        self.statement(a, q, earnings=20000, paid=0)
        self.db.session.flush()

        subject, body = outreach.render(a, q)
        self.assertEqual(subject, "Your first Readwise affiliate payment")
        self.assertIn("this is Erin here at Readwise!", body)
        self.assertIn("reached the $100 threshold", body)
        self.assertNotIn("Deducting previous payouts", body)

    def test_someone_paid_before_is_not_told_it_is_their_first(self):
        q = self.quarter()
        a = self.affiliate("Known Person", pct=50, term="year_1")
        self.statement(a, q, earnings=20000, paid=15000)
        self.db.session.flush()

        subject, body = outreach.render(a, q)
        self.assertEqual(subject, "Readwise Q3 affiliate payout")
        self.assertNotIn("first", subject.lower())
        self.assertNotIn("threshold", body)
        self.assertIn("Deducting previous payouts", body)
        # still the ask that gets their details
        self.assertIn("send back your banking information", body)

    def test_the_quarterly_subject_is_the_short_quarter(self):
        q = self.quarter(label="Q3 2026")
        a = self.affiliate("Paid Person", pct=50, term="lifetime")
        self.payout(a, "Paid Person")
        self.statement(a, q, earnings=20000, paid=15000)
        self.db.session.flush()
        self.assertEqual(outreach.render(a, q)[0],
                         "Readwise Q3 affiliate payout")


class ThankYouReply(AppCase):
    def test_paypal_payee_is_told_so(self):
        a = self.affiliate("Pay Pal", pct=50, term="lifetime")
        self.payout(a, "Pay Pal", bank_details="PayPal: pay@example.com")
        self.db.session.flush()

        body, _ = outreach.thanks(a)
        self.assertIn("processed for you via PayPal ASAP", body)

    def test_bank_payee_gets_the_sentence_unqualified(self):
        a = self.affiliate("Bank Person", pct=50, term="lifetime")
        self.payout(a, "Bank Person")
        self.db.session.flush()

        body, _ = outreach.thanks(a)
        self.assertIn("processed for you ASAP", body)
        self.assertNotIn("PayPal", body)

    def test_paypal_is_matched_however_it_is_spelled(self):
        """The Q3 file has PAYPAL:, Paypal: and PayPal:, and one paypal.me
        link rather than an address."""
        for spelling in ("PAYPAL: a@example.com", "Paypal: b@example.com",
                         "PayPal: c@example.com",
                         "https://www.paypal.com/ncp/payment/XYZ"):
            with self.subTest(spelling=spelling):
                a = self.affiliate(f"Person {spelling[:6]}",
                                   email=f"{abs(hash(spelling))}@example.com",
                                   pct=50, term="lifetime")
                self.payout(a, "Someone", bank_details=spelling)
                self.db.session.flush()
                self.assertTrue(a.payout.is_paypal)

    def test_finance_team_is_copied(self):
        a = self.affiliate("Anyone", pct=50, term="lifetime")
        self.payout(a, "Anyone")
        self.db.session.flush()

        _, cc = outreach.thanks(a)
        self.assertEqual(cc, ["meghan@readwise.io", "eric@undeferred.io",
                              "readwise@bill.com"])


if __name__ == "__main__":
    unittest.main()
