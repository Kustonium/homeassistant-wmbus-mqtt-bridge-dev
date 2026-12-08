#!/usr/bin/env python3
"""Board YAML generator (esp_yaml.py): every preset of the vendored manifest
generates, choices outside the manifest are refused, the component is pinned
to the manifest's tag and the health block never duplicates a sensor."""

import os
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / "rootfs" / "usr" / "bin"
COMPONENT = ROOT / "rootfs" / "usr" / "share" / "wmbus-webui" / "esp-component"
os.environ["WMBUS_ESP_COMPONENT_DIR"] = str(COMPONENT)
sys.path.insert(0, str(BIN))

import esp_yaml  # noqa: E402

try:
    import yaml  # noqa: E402

    class _Loader(yaml.SafeLoader):
        pass

    _Loader.add_multi_constructor("!", lambda loader, suffix, node: None)
except ImportError:  # pragma: no cover - PyYAML is optional on the test host
    yaml = None


def _parse(text):
    return yaml.load(text, Loader=_Loader)


class CatalogTest(unittest.TestCase):
    def test_catalog_lists_presets_and_tag(self):
        cat = esp_yaml.catalog()
        tag = (COMPONENT / "tag.txt").read_text(encoding="utf-8").strip()
        self.assertEqual(cat["tag"], tag)
        self.assertGreaterEqual(len(cat["presets"]), 1)
        for name in esp_yaml.OFFERED_OPTIONS:
            self.assertIn(name, cat["options"])
            self.assertTrue(cat["options"][name]["choices"])

    def test_dev_diagnostics_and_legacy_aliases_are_not_offered(self):
        choices = esp_yaml.catalog()["options"]["diagnostic_mode"]["choices"]
        for hidden in ("dev", "medium", "full", "raw"):
            self.assertNotIn(hidden, choices)


class GenerateTest(unittest.TestCase):
    def test_every_preset_generates_pinned_and_with_health(self):
        cat = esp_yaml.catalog()
        for preset in cat["presets"]:
            with self.subTest(preset=preset["id"]):
                r = esp_yaml.generate({
                    "preset": preset["id"], "devicename": "test-board",
                    "friendly_name": 'Test "quoted"', "listen_mode": "both",
                    "diagnostic_mode": "debug", "log_language": "pl",
                })
                text = r["yaml"]
                self.assertIn(f"github://Kustonium/esphome-wmbus-bridge-rawonly@{cat['tag']}", text)
                self.assertNotIn("esphome-wmbus-bridge-rawonly@main", text)
                self.assertEqual(r["filename"], "test-board.yaml")
                self.assertEqual(len(re.findall(r"^debug:", text, re.M)), 1)
                self.assertEqual(text.count("platform: uptime"), 1)
                self.assertEqual(text.count("reset_reason:"), 1)
                self.assertIn("wifi_password", r["secrets"])
                self.assertNotIn("names", r["secrets"])
                if yaml is not None:
                    doc = _parse(text)
                    radio = doc["wmbus_radio"]
                    self.assertEqual(radio["listen_mode"], "both")
                    self.assertEqual(radio["diagnostic_mode"], "debug")
                    self.assertEqual(radio["log_language"], "pl")
                    self.assertEqual(doc["substitutions"]["devicename"], "test-board")
                    self.assertEqual(doc["substitutions"]["friendly_name"], 'Test "quoted"')

    def test_without_health_block_nothing_is_added(self):
        preset = esp_yaml.catalog()["presets"][0]["id"]
        text = esp_yaml.generate({"preset": preset, "health": "0"})["yaml"]
        self.assertNotIn("reset_reason:", text)
        self.assertIsNone(re.search(r"^debug:", text, re.M))

    def test_values_outside_the_manifest_are_refused(self):
        preset = esp_yaml.catalog()["presets"][0]["id"]
        for bad in ({"listen_mode": "x1"}, {"diagnostic_mode": "dev"},
                    {"devicename": "Bad_Name"}, {"devicename": "-x"},
                    {"friendly_name": "a\nb"}):
            with self.subTest(bad=bad):
                with self.assertRaises(esp_yaml.GeneratorError):
                    esp_yaml.generate({"preset": preset, **bad})
        with self.assertRaises(esp_yaml.GeneratorError):
            esp_yaml.generate({"preset": "no-such-board"})

    def test_manifest_and_tag_are_vendored_together(self):
        self.assertTrue((COMPONENT / "manifest.json").is_file())
        tag = (COMPONENT / "tag.txt").read_text(encoding="utf-8").strip()
        self.assertRegex(tag, r"^[0-9]+\.[0-9]+(\.[0-9]+)?$")


def _required_pins(chip):
    """The chip's required pins, filled with the catalog's own example values."""
    c = esp_yaml.catalog()["custom"][chip]
    return {p["name"]: p["example"] for p in c["spi_pins"] + c["pins"] if p["required"]}


class SnippetTest(unittest.TestCase):
    def test_every_chip_generates_a_radio_only_snippet(self):
        cat = esp_yaml.catalog()
        self.assertTrue(cat["custom"])
        for chip in cat["custom"]:
            with self.subTest(chip=chip):
                pins = _required_pins(chip)
                r = esp_yaml.generate({"preset": "custom", "radio_type": chip, **pins})
                text = r["yaml"]
                self.assertTrue(r["snippet"])
                self.assertEqual(r["filename"], f"wmbus-{chip.lower()}-snippet.yaml")
                self.assertIn(f"github://Kustonium/esphome-wmbus-bridge-rawonly@{cat['tag']}", text)
                for top in ("esphome", "esp32", "wifi", "api", "ota", "substitutions"):
                    self.assertIsNone(re.search(rf"^{top}:", text, re.M), top)
                self.assertEqual(len(re.findall(r"^debug:", text, re.M)), 1)
                if yaml is not None:
                    doc = _parse(text)
                    radio = doc["wmbus_radio"]
                    self.assertEqual(radio["radio_type"], chip)
                    for name, value in pins.items():
                        block = doc["spi"] if name in esp_yaml.SPI_PINS else radio
                        got = block[name]
                        got = got["number"] if isinstance(got, dict) else got
                        self.assertEqual(str(got).upper(), value.upper(), name)

    def test_empty_optional_pin_is_left_out_and_bare_number_accepted(self):
        cat = esp_yaml.catalog()["custom"]
        chip = next((c for c, v in cat.items() if any(not p["required"] for p in v["pins"])), None)
        if chip is None:
            self.skipTest("no chip with optional pins")
        optional = [p["name"] for p in cat[chip]["pins"] if not p["required"]]
        r = esp_yaml.generate({"preset": "custom", "radio_type": chip, **_required_pins(chip),
                               **{name: "" for name in optional}})
        for name in optional:
            self.assertNotIn(f"  {name}:", r["yaml"])
        pins = _required_pins(chip)
        pins["cs_pin"] = pins["cs_pin"].upper().replace("GPIO", "")
        text = esp_yaml.generate({"preset": "custom", "radio_type": chip, **pins})["yaml"]
        self.assertRegex(text, r"cs_pin: GPIO[0-9]+")

    def test_sx1262_without_tcxo_turns_the_error_clearing_off(self):
        if "SX1262" not in esp_yaml.catalog()["custom"]:
            self.skipTest("no SX1262 preset")
        text = esp_yaml.generate({"preset": "custom", "radio_type": "SX1262",
                                  **_required_pins("SX1262"), "has_tcxo": "false"})["yaml"]
        self.assertIn("  has_tcxo: false", text)
        self.assertNotRegex(text, r"clear_device_errors_on_boot: true")

    def test_bad_snippet_input_is_refused(self):
        chip = next(iter(esp_yaml.catalog()["custom"]))
        pins = _required_pins(chip)
        names = list(pins)
        cases = [{"radio_type": "XX"}, {names[0]: "x"}, {names[0]: "GPIO49"}, {names[-1]: ""},
                 {names[0]: pins[names[1]]}]
        for bad in cases:
            with self.subTest(bad=bad):
                with self.assertRaises(esp_yaml.GeneratorError):
                    esp_yaml.generate({"preset": "custom", "radio_type": chip, **pins, **bad})


if __name__ == "__main__":
    unittest.main()
