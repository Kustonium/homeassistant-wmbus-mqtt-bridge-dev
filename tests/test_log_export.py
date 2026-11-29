#!/usr/bin/env python3
"""Log export with identifiers masked (GET /api/log-export).

A user attaches the file to an issue or a forum post, so meter numbers must
go, each meter keeping its own stand-in, also inside frame hex. Other 8-hex
tokens that are not meters (boot_id, frame_crc32) must stay, or the log is
useless for debugging. All numbers here are made up.
"""

import importlib.util
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / "rootfs" / "usr" / "bin"
APP_JS = ROOT / "rootfs" / "usr" / "share" / "wmbus-webui" / "assets" / "app.js"
sys.path.insert(0, str(BIN))

_TMP = tempfile.TemporaryDirectory()
BASE = Path(_TMP.name)
os.environ["WMBUS_BASE"] = str(BASE)
SPEC = importlib.util.spec_from_file_location("wmbus_webui_log_export", BIN / "webui.py")
webui = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(webui)

CONFIGURED = "03264950"   # configured meter -> 99000001
CANDIDATE = "70707070"    # candidate not in the log: no stand-in, not counted
NAMED = "55667788"        # named in the log -> 99000002
FRAMED = "12345678"       # only in a frame  -> 99000003
FRAME = "2f44685078563412" + "7462a2069f33b308a01790010000060a"  # A-field 78563412


class LogExport(unittest.TestCase):
    def setUp(self):
        webui.RUNTIME.mkdir(parents=True, exist_ok=True)
        webui.OPTIONS_JSON.write_text(json.dumps({"meters": [{"id": "Water", "meter_id": CONFIGURED}]}),
                                      encoding="utf-8")
        webui.CANDIDATES_TSV.write_text(f"{CANDIDATE}\tauto\tWater meter\tNOW\t3\t30\t1\t2\n", encoding="utf-8")
        webui.WMBUSMETERS_LOG_FILE.write_text(
            f'2026-11-28 17:00:01 {{"id":"{CONFIGURED}","hex":"2f44b009{"50492603"}3408780f"}}\n'
            f"2026-11-28 17:00:02 (wmbus) meter id={NAMED} driver=kamwater boot_id=A1B2C3D4\n"
            f"2026-11-28 17:00:03 telegram {FRAME} frame_crc32=DEADBEEF\n"
            "2026-11-28 17:00:04 key: 00112233445566778899AABBCCDDEEFF serial_number: 777 from 192.168.100.6\n"
            "2026-11-28 17:00:05 wifi SSID: 'HomeNet' bssid=AA:BB:CC:DD:EE:FF\n",
            encoding="utf-8")

    def export(self):
        return webui.log_export_text("wmbusmeters")

    def test_each_meter_gets_its_own_stand_in(self):
        out = self.export()
        for mid in (CONFIGURED, CANDIDATE, NAMED, FRAMED):
            self.assertNotIn(mid, out.upper())
        self.assertIn('"id":"99000001"', out)
        self.assertIn("id=99000002", out)
        self.assertIn("3 meter number(s) replaced", out)
        self.assertNotIn("99000004", out)

    def test_frame_hex_keeps_a_consistent_header(self):
        out = self.export()
        self.assertNotIn("50492603", out)          # little-endian of the configured meter
        self.assertIn("2f44b009" + "01000099", out)  # ... now the stand-in 99000001
        self.assertIn("2f446850" + "03000099", out)  # A-field of the frame-only meter
        self.assertEqual(webui._log_frame_meter_id("2f446850" + "03000099" + "7462a2069f33b308"), "99000003")
        self.assertEqual(webui._log_frame_meter_id("DEADBEEF" * 4), "")  # not a frame

    def test_debug_tokens_stay(self):
        out = self.export()
        self.assertIn("boot_id=A1B2C3D4", out)
        self.assertIn("frame_crc32=DEADBEEF", out)

    def test_keys_serials_and_network_masked(self):
        out = self.export()
        self.assertNotIn("00112233445566778899AABBCCDDEEFF", out)
        self.assertNotIn("777", out)
        self.assertNotIn("192.168.100.6", out)
        self.assertNotIn("HomeNet", out)
        self.assertNotIn("AA:BB:CC:DD:EE:FF", out)
        self.assertIn("x.x.x.x", out)

    def test_plain_export_is_untouched(self):
        out = webui.log_export_text("wmbusmeters", anonymize=False)
        self.assertIn(FRAME, out)
        self.assertNotIn("Anonymised", out)

    def test_every_source_exports(self):
        for source in webui.LOG_EXPORT_SOURCES:
            self.assertIn(f"log: {source}", webui.log_export_text(source))

    def test_webui_links_and_translations(self):
        js = APP_JS.read_text(encoding="utf-8")
        for source in ("events", "wmbusmeters", "esp", "esp-events"):
            self.assertIn(f'logExportLink("{source}")', js)
        i18n = (BIN / "i18n.py").read_text(encoding="utf-8")
        for key in ("log_export_btn", "log_export_hint"):
            self.assertEqual(i18n.count(f'"{key}"'), 5, key)


if __name__ == "__main__":
    unittest.main()
