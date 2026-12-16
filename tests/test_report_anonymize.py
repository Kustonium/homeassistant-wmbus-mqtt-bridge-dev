#!/usr/bin/env python3
"""The "hide the meter number" report must not leave another identifier behind.

A frame can carry the fabrication number in a record of its own (0C78...). With
no driver the analysis prints it unlabelled: the field name is on the line
before the value. All numbers here are made up."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "rootfs/usr/bin"))
import webui  # noqa: E402

MID = "12345678"
FRAME = "1f4465b27856341251077a52000000" + "0c1354991500" + "426c3f3c" + "0c7821436587"
HEAD = """004   : 78563412 dll-id (12345678)
008   : 51 dll-version
015   : 0C dif (8 digit BCD Instantaneous value)
016   : 13 vif (Volume l)
017 C?: 54991500
021   : 42 dif (16 Bit Integer/Binary Instantaneous value storagenr=1)
022   : 6C vif (Date type G)
023 C?: 3F3C
025   : 0C dif (8 digit BCD Instantaneous value)
026   : 78 vif (Fabrication no)
"""


def report(frame, analysis):
    return f"telegram=|{frame}|\nmanufacturer: LSE\n```\n{analysis}\n```"


class AnonymizeReport(unittest.TestCase):
    def test_fabrication_number_without_a_driver(self):
        out = webui._anonymize_report(report(FRAME, HEAD + "027 C?: 21436587"), MID)
        self.assertNotIn("21436587", out)
        self.assertNotIn("12345678", out)
        self.assertIn("027 C?: 99999999", out)
        self.assertIn("telegram=|1f4465b29999999951077a52000000"
                      "0c1354991500426c3f3c0c7899999999|", out)

    def test_the_rest_is_kept(self):
        out = webui._anonymize_report(report(FRAME, HEAD + "027 C?: 21436587"), MID)
        for line in ("017 C?: 54991500", "023 C?: 3F3C", "026   : 78 vif (Fabrication no)"):
            self.assertIn(line, out)

    def test_decoded_number_and_its_bytes(self):
        out = webui._anonymize_report(report(FRAME, HEAD +
            '027 C!: 21436587 ("fabrication_no":"87654321")\n'
            '{\n    "serial": "87654321",\n    "fabrication_no":"87654321"\n}'), MID)
        self.assertNotIn("21436587", out)
        self.assertNotIn("87654321", out)

    def test_value_length_byte_between_vif_and_value(self):
        frame = "0d78084142434445464748"
        out = webui._anonymize_report(report(frame,
            "000   : 0D dif (variable length Instantaneous value)\n"
            "001   : 78 vif (Fabrication no)\n"
            "002   : 08 varlen=8 (8 chars text string)\n"
            "003 C?: 4142434445464748"), MID)
        self.assertIn("telegram=|0d7808" + "99" * 8 + "|", out)
        self.assertNotIn("41424344", out)

    def test_second_header_with_another_id(self):
        frame = "004465b27856341251077221436587b2655107520000"
        out = webui._anonymize_report(report(frame,
            "004   : 78563412 dll-id (12345678)\n011   : 21436587 tpl-id (87654321)"), MID)
        self.assertNotIn("21436587", out)
        self.assertNotIn("87654321", out)

    def test_ciphertext_stays(self):
        frame = FRAME[:-8] + "deadbeef"
        out = webui._anonymize_report(report(frame, HEAD + "027 C?: 21436587"), MID)
        self.assertIn("0c78deadbeef|", out)
        self.assertNotIn("21436587", out)

    def test_number_not_set_is_left(self):
        for empty in ("00000000", "FFFFFFFF"):
            out = webui._anonymize_report(report(FRAME[:-8] + empty, HEAD + "027 C?: " + empty), MID)
            self.assertIn("027 C?: " + empty, out)


if __name__ == "__main__":
    unittest.main()
