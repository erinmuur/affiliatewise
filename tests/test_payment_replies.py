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

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from support import AppCase  # noqa: E402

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

    def test_an_iban_written_in_groups_is_masked(self):
        """The old rule only caught a contiguous run of digits, so the first
        European invoice printed its IBAN in full. Invented number."""
        shown = pr.mask("IBAN : FR00 1111 2222 3333 4444 5555 666")
        self.assertNotIn("1111", shown)
        self.assertNotIn("3333", shown)
        self.assertTrue(shown.startswith("IBAN : "), shown)

    def test_a_grouped_account_number_is_masked(self):
        self.assertNotIn("8888", pr.mask("Account: 7777 8888 9999"))

    def test_a_swift_code_stays_readable(self):
        """It names a bank branch, and Erin checks the details against it."""
        self.assertIn("EXAMFRPP123", pr.mask("SWIFT: EXAMFRPP123"))

    def test_a_quarter_label_is_not_mistaken_for_an_account(self):
        self.assertEqual(pr.mask("Q3 2026 Affiliate Revenue"),
                         "Q3 2026 Affiliate Revenue")

    def test_eight_digits_in_groups_is_enough_to_mask(self):
        for shape in ("7777 8888", "11-22-33-44", "FR00 1111 2222"):
            with self.subTest(shape=shape):
                digits = "".join(c for c in shape if c.isdigit())
                self.assertNotIn(digits[:-4], pr.mask(shape))


class FieldOrder(unittest.TestCase):
    """Erin's ask lists name, address and phone first, but people answer in
    their own order. One reply put the numbers at the top and the identity
    fields underneath; reading those only above the block left billing_name
    blank, and a blank billing_name is one field short of an invoice."""

    def test_identity_fields_below_the_block_are_still_found(self):
        fields = pr.parse(
            "Account #: 12345678\n"
            "Routing #: 021000021\n"
            "Bank Name: Example Bank\n"
            "Personal or Business Phone Number: 5551234567\n"
            "Full Name associated with bank account: Jo Example\n"
            "Personal or business address: 1 Example St, Springfield IL 00000\n"
        )
        self.assertEqual(fields["name"], "Jo Example")
        self.assertEqual(fields["phone"], "5551234567")
        self.assertIn("1 Example St", fields["address"])

    def test_those_lines_do_not_also_sit_in_the_bank_details(self):
        """They have columns of their own; duplicating them would print the
        name and address twice on the invoice."""
        fields = pr.parse(
            "Account #: 12345678\n"
            "Full Name associated with bank account: Jo Example\n"
            "Bank Name: Example Bank\n"
        )
        self.assertNotIn("Jo Example", fields["bank_details"])
        self.assertIn("Account #", fields["bank_details"])
        self.assertIn("Bank Name: Example Bank", fields["bank_details"])


class NotAReply(unittest.TestCase):
    """An invoice PDF is not an email, and its layout collides with the
    quoted-original guard."""

    INVOICE = (
        "Invoice # 1\n"
        "From: To:\n"
        "Example Trading LLC\n"
        "Pay To:\n"
        "Example Trading LLC\n"
        "Bank: Example Financial Group\n"
        "Account #: 12345678\n"
        "Account routing: 021000021\n"
    )

    def test_a_from_line_cuts_an_email_but_not_an_invoice(self):
        """"From:" is where a quoted original starts, so stripping is right
        for a reply and wrong for a document that uses it as a label."""
        self.assertEqual(pr.parse(self.INVOICE), {})
        fields = pr.parse(self.INVOICE, strip_reply=False)
        self.assertIn("Account #", fields["bank_details"])
        self.assertIn("Example Financial Group", fields["bank_details"])

    def test_pay_to_is_read_as_the_billing_name(self):
        """On a company's invoice the payee is the company, not the
        affiliate's own name — which is what should go on the payment."""
        fields = pr.parse(self.INVOICE, strip_reply=False)
        self.assertEqual(fields["name"], "Example Trading LLC")

    def test_stripping_still_protects_a_real_reply(self):
        """The guard this flag turns off is load-bearing: our own ask lists
        bare labels, and they must never be read back as the answer."""
        fields = pr.parse(
            "Here you go!\n"
            "Account #: 12345678\n"
            "Bank Name: Example Bank\n"
            "On Mon 1 Dec Erin wrote:\n"
            "> Bank Name\n"
            "> Account #\n"
            "> Routing #\n"
        )
        self.assertIn("Account #: 12345678", fields["bank_details"])
        self.assertNotIn("> ", fields["bank_details"])


class InvoiceIsRecorded(AppCase):
    """Writing the PDF is not enough. draft_emails.py looks an invoice up in
    the database, not on disk, so a PDF with no `Invoice` row behind it is
    invisible: every affiliate whose details arrived by reply would be held
    with "no invoice has been generated yet" while the file sat right there."""

    def test_raising_an_invoice_writes_its_row_and_advances_the_number(self):
        from models import Invoice
        q = self.quarter()
        a = self.affiliate("Row Example", pct=50, term="lifetime")
        self.payout(a, "Row Example")
        self.statement(a, q, earnings=100000, paid=50000)
        self.db.session.flush()

        before = pr.invoices.next_number(a)
        # Raised through the same helper the reply path uses.
        path = pr._make_invoice(a, q)
        self.assertIsNotNone(path, "an affiliate with details gets an invoice")

        rows = Invoice.query.filter_by(affiliate_id=a.id, quarter_id=q.id).all()
        self.assertEqual(len(rows), 1, "exactly one invoice row")
        self.assertEqual(rows[0].number, before)
        self.assertTrue(rows[0].filename)
        self.assertEqual(a.payout.last_invoice_number, before)


if __name__ == "__main__":
    unittest.main()
