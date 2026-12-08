import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import money


class ParseMoney(unittest.TestCase):
    def test_thousands_separator(self):
        self.assertEqual(money.parse("851,678"), 85167800)

    def test_accounting_parentheses_are_negative(self):
        self.assertEqual(money.parse("(87)"), -8700)

    def test_dollar_sign_and_cents(self):
        self.assertEqual(money.parse("$41,437.50"), 4143750)

    def test_a_dash_is_not_zero(self):
        """The distinction the whole model rests on."""
        self.assertIsNone(money.parse("-"))
        self.assertIsNone(money.parse(""))
        self.assertIsNone(money.parse("NA"))
        self.assertEqual(money.parse("0"), 0)

    def test_nonsense_is_refused_not_guessed(self):
        with self.assertRaises(ValueError):
            money.parse("about twenty")

    def test_counts(self):
        self.assertEqual(money.parse_int("20,991"), 20991)
        self.assertIsNone(money.parse_int("-"))

    def test_percentages(self):
        self.assertEqual(money.parse_percent("40%"), 40)
        self.assertEqual(money.parse_percent("33"), 33)
        self.assertIsNone(money.parse_percent("NA"))


class FormatMoney(unittest.TestCase):
    def test_dollars(self):
        self.assertEqual(money.dollars(85167800), "$851,678")
        self.assertEqual(money.dollars(0), "$0")

    def test_negative_uses_parentheses_like_the_sheet(self):
        self.assertEqual(money.dollars(-8700), "($87)")

    def test_unknown_is_a_dash_never_zero(self):
        self.assertEqual(money.dollars(None), "—")

    def test_cents_are_shown_when_present(self):
        self.assertEqual(money.dollars(4143750), "$41,437.50")


if __name__ == "__main__":
    unittest.main()
