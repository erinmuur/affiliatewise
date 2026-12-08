"""How an invoice lays out an address.

Erin's layout (2026-12-08): street, then the suite or apartment on its own
line if there is one, then city, state and ZIP together.

Every address here is invented. The shapes are the ones that actually
arrive: of the 28 on file, 18 are already written on several lines and 13
are not US addresses at all, so the rule that matters most is the one that
leaves an address alone.
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import invoices  # noqa: E402


class UsAddresses(unittest.TestCase):
    def test_one_line_becomes_street_then_city_state_zip(self):
        self.assertEqual(
            invoices.address_lines("1 Example Ave, Springfield IL 62701"),
            ["1 Example Ave", "Springfield, IL 62701"],
        )

    def test_a_missing_comma_before_the_city_is_supplied(self):
        """"Springfield IL 62701" is written as "Springfield, IL 62701"."""
        self.assertIn(", IL 62701",
                      invoices.address_lines("1 Example Ave, Springfield IL 62701")[-1])

    def test_a_comma_in_the_wrong_place_is_moved(self):
        self.assertEqual(
            invoices.address_lines("1 Example Ave\nSpringfield IL, 62701"),
            ["1 Example Ave", "Springfield, IL 62701"],
        )

    def test_a_city_separated_by_two_spaces_is_still_found(self):
        """A non-greedy match from the left makes the street "1" here."""
        self.assertEqual(
            invoices.address_lines("1 Example Blvd.  Springfield, IL 62701"),
            ["1 Example Blvd.", "Springfield, IL 62701"],
        )

    def test_a_two_word_city_is_not_split(self):
        self.assertEqual(
            invoices.address_lines("2 Example Rd\nSan Example, CA 00000"),
            ["2 Example Rd", "San Example, CA 00000"],
        )

    def test_zip_plus_four_is_joined_with_a_hyphen(self):
        self.assertEqual(
            invoices.address_lines("3 Example Ct\nExampleton, CO, 80544 - 1234")[-1],
            "Exampleton, CO 80544-1234",
        )

    def test_a_country_line_underneath_is_kept(self):
        self.assertEqual(
            invoices.address_lines("4 Example Dr, Exampleton, ID 83709\nUnited States"),
            ["4 Example Dr", "Exampleton, ID 83709", "United States"],
        )

    def test_a_company_line_above_the_street_is_kept(self):
        self.assertEqual(
            invoices.address_lines("Example Reading LLC\n5 Example St\nExampleton, CT 00000"),
            ["Example Reading LLC", "5 Example St", "Exampleton, CT 00000"],
        )


class SecondaryUnit(unittest.TestCase):
    """Erin asked for the suite or apartment on a line of its own."""

    def test_an_apartment_on_the_street_line_is_lifted_out(self):
        self.assertEqual(
            invoices.address_lines("6 Example St. Apt 4\nExampleton, CA 00000"),
            ["6 Example St.", "Apt 4", "Exampleton, CA 00000"],
        )

    def test_a_suite_is_lifted_out_too(self):
        self.assertEqual(
            invoices.address_lines("7 Example Dr. Suite 230\nExampleton TX, 00000"),
            ["7 Example Dr.", "Suite 230", "Exampleton, TX 00000"],
        )

    def test_an_abbreviated_suite_is_lifted_out(self):
        self.assertEqual(
            invoices.address_lines("8 Example St. Ste N\nExampleton, WY 82801"),
            ["8 Example St.", "Ste N", "Exampleton, WY 82801"],
        )

    def test_a_unit_already_on_its_own_line_stays_there(self):
        """The street keeps its comma: it is where somebody put it."""
        self.assertEqual(
            invoices.address_lines("9 Example Blvd,\nApt 123\nExampleton, CA 00000"),
            ["9 Example Blvd,", "Apt 123", "Exampleton, CA 00000"],
        )

    def test_a_comma_before_a_unit_on_one_line_is_consumed(self):
        """That comma is a separator being read, not punctuation printed."""
        self.assertEqual(
            invoices.address_lines("9 Example Blvd, Apt 123\nExampleton, CA 00000"),
            ["9 Example Blvd", "Apt 123", "Exampleton, CA 00000"],
        )

    def test_a_street_with_no_unit_is_not_split(self):
        self.assertEqual(
            invoices.address_lines("10 Example Street\nExampleton, NV 89052"),
            ["10 Example Street", "Exampleton, NV 89052"],
        )


def segments(text):
    """The comma-separated parts of an address, in order, however it is
    broken into lines. Wrapping may move the line breaks; it must never
    move, drop or add a part."""
    joined = ", ".join(text if isinstance(text, list) else [text])
    return [p.strip() for p in joined.split(",") if p.strip()]


class NotReordered(unittest.TestCase):
    """13 of the addresses on file are not US addresses, and none of them has
    a street / unit / city-state-ZIP shape to be rearranged into. A long one
    is broken at its commas to fit the column, but the parts keep their order
    exactly -- a reordered address on an invoice is a wrong address."""

    FOREIGN = [
        "No. 12-3, Example Rd., Example Township, Example County 000000, Taiwan (R.O.C.)",
        "Example BV, Exampleschans 1, 0000XX, Amsterdam, The Netherlands",
        "11 Example Way, North Example EX1 2EX United Kingdom",
        "Chemin d'Example 12, 0000 Le-Mont-sur-Example, Switzerland",
        "Example Mansion, 12 Example Road, Example Hill, Exampleland, 00000",
        "Building 11, Flat 123 Example Street, 00000 Kyiv, Ukraine",
        "1-2-345 Example Li Example Road, Example District  Example, China",
        "12B, F Street, Lot. Example, Santa Example. Example-AL. 00000-000",
    ]

    def test_every_part_survives_in_its_original_order(self):
        for address in self.FOREIGN:
            with self.subTest(address=address[:28]):
                self.assertEqual(segments(invoices.address_lines(address)),
                                 segments(address))

    def test_a_short_foreign_address_is_not_broken_up_at_all(self):
        """Only a line too long for the column is wrapped."""
        for address in ("Example Rd 1, 0000 Exampleton",
                        "11 Example Way, North Example EX1 2EX"):
            with self.subTest(address=address):
                self.assertEqual(invoices.address_lines(address), [address])

    def test_a_long_taiwanese_address_breaks_into_street_city_country(self):
        self.assertEqual(
            invoices.address_lines(
                "No. 123-4, Exampling Rd., Example Township, "
                "Example County 000000, Taiwan (R.O.C.)"),
            ["No. 123-4, Exampling Rd.",
             "Example Township, Example County 000000",
             "Taiwan (R.O.C.)"],
        )

    def test_no_line_is_wider_than_the_column(self):
        for address in self.FOREIGN:
            for line in invoices.address_lines(address):
                with self.subTest(line=line):
                    self.assertLessEqual(len(line), invoices.ADDRESS_WIDTH)

    def test_a_long_line_with_no_comma_is_left_whole(self):
        """There is nowhere to break it that isn't a guess."""
        address = "Flat 123 Example Street Example District Exampleton"
        self.assertEqual(invoices.address_lines(address), [address])

    def test_a_brazilian_state_is_not_read_as_a_us_one(self):
        """Two capitals and five digits look like a state and a ZIP. The full
        stop after it is what gives it away."""
        lines = invoices.address_lines(
            "12B, F Street, Lot. Example, Santa Example. Example-AL. 00000-000")
        self.assertTrue(lines[-1].endswith("00000-000"))
        self.assertNotIn(", AL ", " | ".join(lines))

    def test_an_unknown_two_letter_code_is_not_a_state(self):
        address = "1 Example Street, Example ZZ 12345"
        self.assertEqual(invoices.address_lines(address), [address])

    def test_a_canadian_address_keeps_its_own_shape(self):
        self.assertEqual(
            invoices.address_lines("12 Example HTS NW,\nExampleton, Alberta\nCanada X0X 0X0"),
            ["12 Example HTS NW,", "Exampleton, Alberta", "Canada X0X 0X0"],
        )

    def test_nothing_in_gives_nothing_out(self):
        self.assertEqual(invoices.address_lines(""), [])
        self.assertEqual(invoices.address_lines(None), [])


if __name__ == "__main__":
    unittest.main()
