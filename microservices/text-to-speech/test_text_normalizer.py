# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

import unittest

from components.tts.text_normalizer import normalize_for_speech


class NormalizeForSpeechTests(unittest.TestCase):
    def assert_spoken(self, cases):
        for text, spoken in cases.items():
            with self.subTest(text=text):
                self.assertEqual(normalize_for_speech(text), spoken)

    def test_numbers_touching_letters_are_spoken(self):
        self.assert_spoken({
            "We are open 8AM to 11PM.": "We are open eight AM to eleven PM.",
            "Add 500ml milk and 2kg rice.": "Add five hundred ml milk and two kg rice.",
            "Table A4": "Table A four",
            "MP3 player": "MP three player",
            "H2O": "H two O",
            "order_12": "order twelve",
        })

    def test_times_and_decimals_touching_letters_are_read_whole(self):
        self.assert_spoken({
            "8:30PM": "eight thirty PM",
            "10:00AM": "ten o'clock AM",
            "3.5mm": "three point five mm",
            "1,500kg": "one thousand five hundred kg",
        })

    def test_ordinals_stay_ordinals(self):
        self.assert_spoken({
            "1st": "first",
            "22ND floor": "twenty-second floor",
            "the 3rd of 10": "the third of ten",
        })

    def test_text_that_was_already_correct_is_unchanged(self):
        self.assert_spoken({
            "We are open 8 AM to 11 PM.": "We are open eight AM to eleven PM.",
            "8:30 PM": "eight thirty PM",
            "8-11 PM": "eight to eleven PM",
            "Paneer Tikka Burger (₹159)": "Paneer Tikka Burger (one hundred fifty-nine rupees)",
            "Rs159.50": "one hundred fifty-nine rupees fifty paise",
            "50%": "fifty percent",
            "No numbers here.": "No numbers here.",
        })


if __name__ == "__main__":
    unittest.main()
