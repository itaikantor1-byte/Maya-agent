"""Offline regression tests; no service state, model calls, email or delivery."""
import unittest
from extract import restore_split_percentages

class SplitPercentageTests(unittest.TestCase):
    def test_corroborated_split_decimals(self):
        self.assertEqual(restore_split_percentages("%7854242.", "2.785424%"), "2.785424%")
        self.assertEqual(restore_split_percentages("%40750.,", "0.4075%"), "0.4075%,")
    def test_ambiguous_or_missing_layout_is_unchanged(self):
        for layout in ("1234% 4.123%", "8.123%", "", "4.1 23%"):
            self.assertEqual(restore_split_percentages("%1234.", layout), "%1234.")
    def test_well_formed_numbers_are_unchanged(self):
        for value in ("2.785424%", "%20", "%1234.56"):
            self.assertEqual(restore_split_percentages(value, "4.123% 2.785424%"), value)
    def test_does_not_match_suffix_of_layout_number(self):
        self.assertEqual(restore_split_percentages("%1234.", "14.123%"), "%1234.")

if __name__ == "__main__":
    unittest.main()
