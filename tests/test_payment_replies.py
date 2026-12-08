"""The parser that turns an emailed reply into payment details.

Every number here is invented. A wrong field in this file is money sent to
the wrong account, so the cases are the shapes that actually arrive: the 32
rows on file came in 29 different layouts.
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))), "tools"))

import payment_replies as pr  # noqa: E402

TEST_ROUTING = "021000021"


class StripQuoted(unittest.TestCase):
    def test_the_quoted_original_is_dropped(self):
        body = (
            "Here you go:\n"
            "Bank Name: Example Savings\n"
            "Account #: 12345678901\n"
            "\n"
            "On Mon, Dec 8, 2026 at 9:00 AM Erin Moore <erin@readwise.io> wrote:\n"
            "> Bank Name\n"
            "> Account #\n"
            "> Routing #\n"
        )
        kept = pr.strip_quoted(body)
        self.assertIn("Example Savings", kept)
        self.assertNotIn(">", kept)

    def test_our_own_asked_for_labels_dont_become_the_answer(self):
        """The ask lists "Bank Name" and "Account #" with no values. If the
        quoted original leaked through, those empty labels would be stored as
        the details."""
        body = (
            "Will send Monday!\n\n"
            "On Mon, Dec 8, 2026, Erin Moore wrote:\n"
            "> Bank Name\n> Account #\n> Routing #\n"
        )
        self.assertEqual(pr.parse(body), {})


class Parse(unittest.TestCase):
    def test_a_labelled_us_block(self):
        got = pr.parse(
            "Hi Erin, here you go:\n\n"
            "Full Name associated with bank account: Jo Example\n"
            "Personal or business address: 1 Example Road, Springfield IL\n"
            "Personal or Business Phone Number: +1 555 0100\n"
            "Bank Name: Example Savings\n"
            "Account #: 12345678901\n"
            f"Routing #: {TEST_ROUTING}\n\n"
            "Thanks!\nJo\n"
        )
        self.assertEqual(got["name"], "Jo Example")
        self.assertEqual(got["address"], "1 Example Road, Springfield IL")
        self.assertEqual(got["phone"], "+1 555 0100")
        self.assertIn("Example Savings", got["bank_details"])
        self.assertIn("12345678901", got["bank_details"])
        self.assertIn(TEST_ROUTING, got["bank_details"])
        # the sign-off is not part of the banking block
        self.assertNotIn("Thanks!", got["bank_details"])
        self.assertNotIn("Jo\n", got["bank_details"])

    def test_an_international_block_keeps_iban_and_bic_verbatim(self):
        """No column ever holds an IBAN, so nothing can put it in the wrong
        one — the block is stored as written and printed as written."""
        got = pr.parse(
            "Hello Erin,\n\n"
            "Name: Ana Example\n"
            "Bank: Example Bank\n"
            "IBAN: PT50000201231234567890154\n"
            "BIC/SWIFT: EXMPPTPL\n"
        )
        self.assertIn("IBAN: PT50000201231234567890154", got["bank_details"])
        self.assertIn("BIC/SWIFT: EXMPPTPL", got["bank_details"])

    def test_a_uk_sort_code_and_account_number(self):
        got = pr.parse(
            "Bank: Example UK\n"
            "Sort code: 09-01-28\n"
            "Account number: 12345678\n"
        )
        self.assertIn("Sort code: 09-01-28", got["bank_details"])

    def test_paypal_written_into_a_sentence(self):
        got = pr.parse("Hey Erin! Easiest is PayPal: jo@example.com\n\nCheers\n")
        self.assertEqual(got["bank_details"], "PayPal: jo@example.com")

    def test_a_paypal_link_rather_than_an_address(self):
        got = pr.parse("Use https://www.paypal.com/ncp/payment/ABC123 please\n")
        self.assertIn("paypal.com/ncp/payment/ABC123", got["bank_details"])

    def test_mentioning_paypal_without_an_address_is_not_details(self):
        self.assertEqual(
            pr.parse("I don't use PayPal I'm afraid, bank details Monday.\n"), {}
        )

    def test_an_acknowledgement_is_held_not_guessed_at(self):
        self.assertEqual(pr.parse("Thanks Erin! Will send Monday.\n"), {})
        self.assertEqual(pr.parse(""), {})

    def test_a_label_on_its_own_line_takes_the_next_line_as_its_value(self):
        got = pr.parse(
            "Full Name associated with bank account\n"
            "Jo Example\n"
            "Bank Name: Example Savings\n"
            "Account #: 12345678901\n"
        )
        self.assertEqual(got["name"], "Jo Example")


class Mask(unittest.TestCase):
    def test_long_digit_runs_are_masked_to_their_last_four(self):
        self.assertEqual(pr.mask("Account #: 12345678901"),
                         "Account #: ••••8901")

    def test_short_runs_survive_so_a_sort_code_stays_readable(self):
        self.assertEqual(pr.mask("Sort code: 09-01-28"), "Sort code: 09-01-28")

    def test_masking_never_returns_the_whole_number(self):
        self.assertNotIn("12345678901", pr.mask("Account: 12345678901"))


if __name__ == "__main__":
    unittest.main()
