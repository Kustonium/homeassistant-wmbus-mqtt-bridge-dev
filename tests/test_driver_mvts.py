#!/usr/bin/env python3
"""Detect lines of an external driver, in every form wmbusmeters accepts.

The Drivers tab matches meters on air against the mvt triples of the
driver's detect block. A driver that wmbusmeters loads and decodes with but
whose detect block the tab could not read showed "No meter with this data is
heard now ()" (discussion 35): the regex wanted one "mvt = AAA,hh,hh" per
line. wmbusmeters' XMQ parser also takes several on one line, quoted values,
a four-hex-digit manufacturer and * for any version or type.
"""

import importlib.util
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / "rootfs" / "usr" / "bin"
sys.path.insert(0, str(BIN))

_TMP = tempfile.TemporaryDirectory()
os.environ["WMBUS_BASE"] = _TMP.name
SPEC = importlib.util.spec_from_file_location("wmbus_webui_mvts", BIN / "webui.py")
webui = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(webui)


def mvts(text: str) -> set:
    path = Path(_TMP.name) / "d.xmq"
    path.write_text(text, encoding="utf-8")
    return webui.driver_mvts(path)


class DriverMvts(unittest.TestCase):
    def test_one_per_line(self):
        self.assertEqual(mvts("driver {\n    detect {\n        mvt = KAW,30,16\n        mvt = KAW,3a,16\n    }\n}\n"),
                         {("KAW", 0x30, 0x16), ("KAW", 0x3A, 0x16)})

    def test_several_on_one_line(self):
        self.assertEqual(mvts("driver { name = external_x detect { mvt = KAW,30,16 mvt = KAW,3a,16 } }"),
                         {("KAW", 0x30, 0x16), ("KAW", 0x3A, 0x16)})

    def test_quoted_and_crlf(self):
        self.assertEqual(mvts("detect {\r\n    mvt = 'KAW,1b,16'\r\n    mvt = \"KAW,1c,16\"\r\n}\r\n"),
                         {("KAW", 0x1B, 0x16), ("KAW", 0x1C, 0x16)})

    def test_hex_manufacturer_and_wildcard(self):
        # 2c37 is KAW; * matches any version.
        self.assertEqual(mvts("detect { mvt = 2c37,*,16 }"), {("KAW", None, 0x16)})

    def test_bad_triples_are_skipped(self):
        self.assertEqual(mvts("detect { mvt = KAW,30 mvt = kaw,30,16 mvt = KAW,300,16 mvt = SAP,*,07 }"),
                         {("SAP", None, 0x07)})

    def test_matching_and_text(self):
        found = {("KAW", None, 0x16), ("SAP", 0x15, 0x07)}
        self.assertTrue(webui.mvt_matches(found, "KAW", 0x3A, 0x16))
        self.assertFalse(webui.mvt_matches(found, "KAW", 0x3A, 0x17))
        self.assertTrue(webui.mvt_matches(found, "SAP", 0x15, 0x07))
        self.assertFalse(webui.mvt_matches(found, "SAP", 0x16, 0x07))
        self.assertEqual(sorted(webui.mvt_text(m) for m in found), ["KAW,*,16", "SAP,15,07"])


if __name__ == "__main__":
    unittest.main()
