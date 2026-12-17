#!/usr/bin/env python3
"""Remove board (Boards tab): a board that is gone leaves every list, and the
broker forgets what it kept for it; one that sends again comes back."""

import importlib.util
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / "rootfs" / "usr" / "bin"
sys.path.insert(0, str(BIN))

_TMP = tempfile.TemporaryDirectory()
os.environ["WMBUS_BASE"] = _TMP.name
os.environ["WMBUS_RUNTIME"] = _TMP.name
SPEC = importlib.util.spec_from_file_location("wmbus_webui_board_remove", BIN / "webui.py")
webui = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(webui)


class RemoveBoard(unittest.TestCase):
    def setUp(self):
        self.now = int(time.time())
        self.health({"xiao": 20, "cc1101": 3600})
        self.configs({"xiao": 3600, "cc1101": 3600})
        self.sent = []
        self.ok = (True, "sent")

        def send(topic, payload, retain=False):
            self.sent.append((topic, payload, retain))
            return self.ok

        for name, value in (("_mqtt_send", send),
                            ("read_options", lambda: {"meters": [{"meter_id": "12345678"}]})):
            p = mock.patch.object(webui, name, value)
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(lambda: webui.REMOVED_BOARDS_FILE.unlink(missing_ok=True))

    def health(self, ages):
        webui.STATUS_ESP_HEALTH_JSON.write_text(json.dumps(
            {k: {"_bridge_rx_epoch": self.now - v, "chip": "X"} for k, v in ages.items()}))

    def configs(self, ages):
        webui.STATUS_ESP_CONFIG_FILE.write_text(json.dumps(
            {k: {"radio": "X", "lines": [], "_bridge_rx_epoch": self.now - v} for k, v in ages.items()}))

    def devices(self):
        return {d["name"]: d for d in webui._esp_diag_payload()["devices"]}

    def test_only_a_quiet_board_can_be_removed(self):
        self.assertEqual({k: d["removable"] for k, d in self.devices().items()},
                         {"xiao": False, "cc1101": True})
        self.assertEqual(self.devices()["cc1101"]["last_alive"], self.now - 3600)
        self.assertIn("still sending", webui.board_remove("xiao")[1])
        self.assertEqual(webui.board_remove("../x")[1], "invalid board")
        self.assertEqual(webui.board_remove("nobody")[1], "unknown board")
        self.assertEqual(self.sent, [])

    def test_removed_board_leaves_the_lists_and_the_broker(self):
        self.assertEqual(webui.board_remove("cc1101"), (True, "removed"))
        self.assertEqual(sorted(self.devices()), ["xiao"])
        self.assertEqual([b["name"] for b in webui.spectrum_payload()["boards"]], ["xiao"])
        topics = {t for t, _, _ in self.sent}
        for t in ("wmbus/cc1101/diag/config", "wmbus/cc1101/diag/settings", "wmbus/cc1101/diag/boot",
                  "wmbus/cc1101/rssi/12345678",
                  "homeassistant/binary_sensor/wmbus_cc1101_online/config",
                  "homeassistant/sensor/wmbus_cc1101_meters_heard/config"):
            self.assertIn(t, topics)
        self.assertTrue(all(p == "" and r for _, p, r in self.sent))
        self.assertFalse([t for t in topics if "xiao" in t])

    def test_a_board_that_sends_again_comes_back(self):
        webui.board_remove("cc1101")
        self.health({"xiao": 20, "cc1101": -5})
        self.assertEqual(sorted(self.devices()), ["cc1101", "xiao"])

    def test_after_a_restart_the_first_pulse_is_waited_for(self):
        self.health({})
        self.configs({"xiao": 10, "cc1101": 400})
        self.assertEqual({k: d["removable"] for k, d in self.devices().items()},
                         {"xiao": False, "cc1101": True})

        # What the broker keeps is no sign of life.
        self.assertEqual(self.devices()["cc1101"]["last_alive"], 0)

    def test_nothing_is_hidden_when_the_broker_cannot_be_reached(self):
        self.ok = (False, "the MQTT publisher is not running")
        self.assertFalse(webui.board_remove("cc1101")[0])
        self.assertIn("cc1101", self.devices())


class Publisher(unittest.TestCase):
    def test_empty_retained_message_passes_the_publisher(self):
        import mqtt_publisher
        msg, rest = mqtt_publisher.parse_frame(b"PUB 1 0 wmbus/cc1101/diag/config\n\n")
        self.assertEqual((msg, rest), ((b"wmbus/cc1101/diag/config", b"", True), b""))


if __name__ == "__main__":
    unittest.main()
