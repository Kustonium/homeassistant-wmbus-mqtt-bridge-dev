#!/usr/bin/env python3
"""Board YAML generator (esp_yaml.py): every preset of the vendored manifest
generates, choices outside the manifest are refused, the component is pinned
to the manifest's tag and the health block never duplicates a sensor."""

import json
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / "rootfs" / "usr" / "bin"
COMPONENT = ROOT / "rootfs" / "usr" / "share" / "wmbus-webui" / "esp-component"
os.environ["WMBUS_ESP_COMPONENT_DIR"] = str(COMPONENT)
os.environ["WMBUS_ESP_BOARDS_DIR"] = str(COMPONENT.parent / "esp-boards")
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


def _radio_line(text, key):
    m = re.search(r"^wmbus_radio:\n((?:[ #].*\n|\n)*)", text, re.M)
    block = m.group(1) if m else ""
    found = re.findall(rf"^  {key}:\s*([^#\n]*?)\s*(?:#.*)?$", block, re.M)
    return found[-1] if found else None


def _preset_of(chip):
    return next(p for p in esp_yaml.catalog()["presets"] if p["radio_type"] == chip)


class ValueOptionTest(unittest.TestCase):
    """frequency and long_gfsk_packets: typed values from the manifest."""

    def test_catalog_offers_frequency_with_range_and_long_frames_for_sx1262(self):
        q = esp_yaml.catalog()["options"]
        self.assertEqual(q["frequency"]["type"], "float")
        self.assertLess(q["frequency"]["min"], 868)
        self.assertGreater(q["frequency"]["max"], 869)
        self.assertEqual(q["long_gfsk_packets"]["chips"], ["SX1262"])

    def test_frequency_with_comma_is_written_with_a_dot(self):
        for raw, want in (("868,35", "868.35"), ("868.3", "868.3"), ("868.950", "868.95"), ("868", "868.0")):
            with self.subTest(raw=raw):
                r = esp_yaml.generate({"preset": _preset_of("SX1262")["id"], "frequency": raw})
                self.assertEqual(_radio_line(r["yaml"], "frequency"), want)
                if yaml is not None:
                    self.assertAlmostEqual(_parse(r["yaml"])["wmbus_radio"]["frequency"], float(want))

    def test_empty_frequency_leaves_the_preset_as_it_is(self):
        pid = _preset_of("SX1276")["id"]
        a = esp_yaml.generate({"preset": pid})["yaml"]
        b = esp_yaml.generate({"preset": pid, "frequency": ""})["yaml"]
        self.assertEqual(a, b)
        self.assertIsNone(_radio_line(a, "frequency"))

    def test_bad_frequency_is_refused(self):
        pid = _preset_of("SX1262")["id"]
        for raw in ("1000", "100", "abc", "868.3.5"):
            with self.subTest(raw=raw), self.assertRaises(esp_yaml.GeneratorError):
                esp_yaml.generate({"preset": pid, "frequency": raw})

    def test_long_frames_only_on_sx1262(self):
        r = esp_yaml.generate({"preset": _preset_of("SX1262")["id"], "long_gfsk_packets": "true"})
        self.assertEqual(_radio_line(r["yaml"], "long_gfsk_packets"), "true")
        for chip in ("SX1276", "CC1101", "LR1121"):
            with self.subTest(chip=chip), self.assertRaises(esp_yaml.GeneratorError):
                esp_yaml.generate({"preset": _preset_of(chip)["id"], "long_gfsk_packets": "true"})

    def test_own_board_snippet_takes_the_frequency_too(self):
        c = esp_yaml.catalog()["custom"]["SX1262"]
        pins = {p["name"]: p["example"] for p in c["spi_pins"] + c["pins"] if p["required"]}
        r = esp_yaml.generate({"preset": "custom", "radio_type": "SX1262", "frequency": "868,3", **pins})
        self.assertEqual(_radio_line(r["yaml"], "frequency"), "868.3")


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
                for top in ("esphome", "esp32", "wifi", "api", "ota", "substitutions", "button"):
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


class PinCheckTest(unittest.TestCase):
    """Own board: advice on the pins for the chosen ESP32 type."""

    def _codes(self, esp, **pins):
        return [(w["key"], w["code"], w["bad"]) for w in
                esp_yaml.check_pins(esp, {k: f"GPIO{v}" for k, v in pins.items()})]

    def test_pins_that_cannot_work(self):
        for esp, gpio, code in (("esp32", 6, "flash"), ("esp32", 11, "flash"), ("esp32", 24, "missing"),
                                ("esp32", 40, "missing"), ("esp32s3", 22, "missing"), ("esp32s3", 26, "flash"),
                                ("esp32s3", 32, "flash"), ("esp32c3", 22, "missing"), ("esp32c3", 11, "flash"),
                                ("esp32c3", 17, "flash")):
            with self.subTest(esp=esp, gpio=gpio):
                self.assertEqual(self._codes(esp, cs_pin=gpio), [("cs_pin", code, True)])

    def test_input_only_matters_for_outputs(self):
        self.assertEqual(self._codes("esp32", reset_pin=34), [("reset_pin", "input", True)])
        self.assertEqual(self._codes("esp32", irq_pin=35, miso_pin=36, busy_pin=39, gdo0_pin=34), [])

    def test_care_and_order(self):
        self.assertEqual(self._codes("esp32", irq_pin=12, clk_pin=6),
                         [("clk_pin", "flash", True), ("irq_pin", "boot", False)])
        self.assertEqual(self._codes("esp32c3", irq_pin=18), [("irq_pin", "usb", False)])
        self.assertEqual(self._codes("esp32", cs_pin=1), [("cs_pin", "uart", False)])
        self.assertEqual(self._codes("esp32s3", cs_pin=35), [("cs_pin", "psram", False)])

    def test_no_working_preset_is_called_broken(self):
        manifest, _ = esp_yaml._load(None)
        checked = 0
        for p in manifest["presets"]:
            esp = str(p.get("variant") or "").lower().replace("-", "")
            self.assertIn(esp, esp_yaml.ESP_TYPES, p["id"])
            pins = {k: esp_yaml._normalize_gpio(k, esp_yaml._pin_value(p["yaml"], b, k))
                    for b in ("spi", "wmbus_radio") for k in esp_yaml._pin_keys(p["yaml"], b)}
            checked += len(pins)
            self.assertEqual([w for w in esp_yaml.check_pins(esp, pins) if w["bad"]], [], p["id"])
        self.assertGreater(checked, 30)

    def test_result_and_catalog(self):
        chip = esp_yaml.catalog()["custom"]["CC1101"]
        pins = {p["name"]: p["example"] for p in chip["spi_pins"] + chip["pins"]}
        base = {"preset": "custom", "radio_type": "CC1101", **pins}
        plain = esp_yaml.generate(base)
        self.assertIsNone(plain["pin_check"])
        bad = esp_yaml.generate({**base, "esp_type": "esp32c3", "cs_pin": "GPIO12"})
        self.assertEqual(bad["pin_check"]["warnings"][0]["code"], "flash")
        self.assertIn("GPIO12", bad["yaml"])  # advice, not a refusal
        with self.assertRaises(esp_yaml.GeneratorError):
            esp_yaml.generate({**base, "esp_type": "esp8266"})
        self.assertEqual([e["id"] for e in esp_yaml.catalog()["esp_types"]], list(esp_yaml.ESP_TYPES))

    def test_texts_exist_in_every_language(self):
        import i18n
        js = (ROOT / "rootfs/usr/share/wmbus-webui/assets/app.js").read_text(encoding="utf-8")
        keys = set(re.findall(r't\("(ey_(?:pins?|esp)_[a-z_]+)"', js))
        self.assertGreaterEqual(len(keys), 14)
        for lang in ("en", "pl", "de", "cs", "sk"):
            self.assertEqual(keys - set(i18n.I18N[lang]), set(), lang)


class BoardListTest(unittest.TestCase):
    """Own board with a board from ESPHome's list: a whole configuration."""

    def _generate(self, chip="CC1101", board="esp32-devkit-v1", **extra):
        return esp_yaml.generate({"preset": "custom", "radio_type": chip, "esp_board": board,
                                  **_required_pins(chip), **extra})

    def test_list_is_sane_and_credited(self):
        boards = esp_yaml.esp_boards()
        self.assertGreater(len(boards), 300)
        self.assertEqual(len({b[0] for b in boards}), len(boards))
        self.assertEqual({b[2] for b in boards}, set(esp_yaml.ESP_TYPES))
        raw = json.loads((esp_yaml.BOARDS_DIR / "boards.json").read_text(encoding="utf-8"))
        self.assertEqual(len(raw["boards"]), len(boards))  # nothing dropped when read
        self.assertIn("Apache License", (esp_yaml.BOARDS_DIR / "LICENSE").read_text(encoding="utf-8"))
        self.assertIn("esphome/device-builder", (ROOT / "THIRD_PARTY_NOTICES.md").read_text(encoding="utf-8"))

    def test_the_board_field_tells_about_the_list(self):
        sys.path.insert(0, str(ROOT / "rootfs/usr/bin"))
        import i18n
        for lang in i18n.I18N:
            for key in ("ey_custom_list", "ey_board_missing"):
                self.assertIn("{n}", i18n.I18N[lang][key], f"{lang} {key}")
            # The docs name the entry the way the page does.
            entry = i18n.I18N[lang]["ey_custom_list"].split(" - ")[0]
            docs = (ROOT / f"docs/README.{lang}.md").read_text(encoding="utf-8")
            self.assertIn(f"**{entry}**", " ".join(docs.split()), lang)

    def test_every_chip_gives_a_whole_configuration(self):
        for chip in esp_yaml.catalog()["custom"]:
            with self.subTest(chip=chip):
                r = self._generate(chip, devicename="my-board", friendly_name="My board")
                keys = re.findall(r"^([a-z0-9_]+):", r["yaml"], re.M)
                self.assertEqual(len(keys), len(set(keys)))
                self.assertTrue({"substitutions", "esphome", "esp32", "logger", "wifi", "api", "ota",
                                 "external_components", "mqtt", "spi", "wmbus_radio"} <= set(keys))
                # Nothing that belongs to the template's own board.
                self.assertNotIn("switch", keys)
                self.assertIn('\nbutton:\n  - platform: restart\n    name: "Restart"\n', r["yaml"])
                self.assertNotIn("hardware_uart", r["yaml"])
                self.assertIn("  board: esp32dev\n  variant: esp32\n", r["yaml"])
                self.assertIn("  devicename: my-board\n", r["yaml"])
                self.assertEqual((r["filename"], r["snippet"]), ("my-board.yaml", False))
                self.assertIn("wifi_password", r["secrets"])
                self.assertEqual(r["pin_check"]["esp"], "ESP32")

    def test_every_board_generates(self):
        for b in esp_yaml.esp_boards():
            self.assertIn(f"  board: {b[3]}\n  variant: {b[2]}\n", self._generate(board=b[0])["yaml"])

    def test_unknown_board_is_refused(self):
        for bad in ("no-such-board", "x\n  evil: 1"):
            with self.assertRaises(esp_yaml.GeneratorError):
                self._generate(board=bad)

    def test_without_the_list_the_radio_part_still_works(self):
        with mock.patch.object(esp_yaml, "BOARDS_DIR", ROOT / "no-such-dir"):
            self.assertEqual(esp_yaml.catalog()["esp_boards"], [])
            self.assertTrue(esp_yaml.generate({"preset": "custom", "radio_type": "CC1101",
                                               **_required_pins("CC1101")})["snippet"])

    def test_it_can_be_saved(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "esphome").mkdir()
            r = esp_yaml.save({"preset": "custom", "radio_type": "CC1101", "esp_board": "esp32-devkit-v1",
                               "devicename": "my-board", **_required_pins("CC1101")}, ha_config=Path(tmp))
            self.assertEqual(r["filename"], "my-board.yaml")
            self.assertTrue((Path(tmp) / "esphome" / "my-board.yaml").is_file())


class SaveTest(unittest.TestCase):
    """"Save to ESPHome": creates a new file only, never touches an existing one."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.ha = Path(self.tmp.name)
        self.esphome = self.ha / "esphome"
        self.preset = esp_yaml.catalog()["presets"][0]["id"]

    def _save(self, **extra):
        return esp_yaml.save({"preset": self.preset, "devicename": "new-board", **extra},
                             ha_config=self.ha)

    def _code(self, **extra):
        with self.assertRaises(esp_yaml.SaveError) as ctx:
            self._save(**extra)
        return ctx.exception

    def test_state_and_missing_folders(self):
        self.assertEqual(esp_yaml.save_state(self.ha / "none"), "no_access")
        self.assertEqual(esp_yaml.save_state(self.ha), "no_esphome")
        self.assertEqual(self._code().code, "no_esphome")
        self.assertFalse(self.esphome.exists())  # never created by the add-on
        self.esphome.mkdir()
        self.assertEqual(esp_yaml.save_state(self.ha), "ok")

    def test_writes_exactly_the_generated_yaml(self):
        self.esphome.mkdir()
        r = self._save()
        self.assertEqual(r["filename"], "new-board.yaml")
        want = esp_yaml.generate({"preset": self.preset, "devicename": "new-board"})["yaml"]
        self.assertEqual((self.esphome / "new-board.yaml").read_bytes(), want.encode("utf-8"))
        self.assertEqual([p.name for p in self.esphome.iterdir()], ["new-board.yaml"])

    def test_existing_file_is_untouched_and_a_free_name_offered(self):
        self.esphome.mkdir()
        mine = self.esphome / "new-board.yaml"
        mine.write_text("mine", encoding="utf-8")
        (self.esphome / "new-board-2.yml").write_text("mine too", encoding="utf-8")
        err = self._code()
        self.assertEqual((err.code, err.extra["suggest"]), ("exists", "new-board-3"))
        self.assertEqual(mine.read_text(encoding="utf-8"), "mine")
        self.assertEqual(self._save(devicename=err.extra["suggest"])["filename"], "new-board-3.yaml")

    def test_a_file_appearing_after_the_check_is_not_overwritten(self):
        self.esphome.mkdir()
        mine = self.esphome / "new-board.yaml"
        mine.write_text("mine", encoding="utf-8")
        with mock.patch.object(esp_yaml, "_taken", side_effect=[False, False]):
            self.assertEqual(self._code().code, "exists")
        self.assertEqual(mine.read_text(encoding="utf-8"), "mine")

    def test_the_longest_name_gets_a_valid_suggestion(self):
        self.esphome.mkdir()
        name = "a" * 31
        self._save(devicename=name)
        self.assertRegex(self._code(devicename=name).extra["suggest"], esp_yaml.NAME_RE)

    def test_a_name_cannot_leave_the_folder(self):
        self.esphome.mkdir()
        for bad in ("../configuration", "a/b", "..", "secrets.yaml"):
            with self.subTest(bad=bad), self.assertRaises(esp_yaml.GeneratorError):
                self._save(devicename=bad)
        self.assertEqual(list(self.esphome.iterdir()), [])

    def test_own_board_snippet_is_not_saved(self):
        self.esphome.mkdir()
        self.assertEqual(self._code(preset="custom", radio_type="CC1101",
                                    **_required_pins("CC1101")).code, "custom")

    def test_missing_secrets_by_name_without_values(self):
        self.esphome.mkdir()
        needed = self._save()["missing_secrets"]
        self.assertTrue(needed)
        lines = "".join(f'{n}: "hidden-value"\n' for n in needed[1:])
        (self.esphome / "secrets.yaml").write_text(lines + f"# {needed[0]}: x\n", encoding="utf-8")
        r = self._save(devicename="second")
        self.assertEqual(r["missing_secrets"], needed[:1])
        self.assertNotIn("hidden-value", repr(r))

    def test_secrets_included_from_home_assistant(self):
        self.esphome.mkdir()
        needed = self._save()["missing_secrets"]
        (self.esphome / "secrets.yaml").write_text("<<: !include ../secrets.yaml\n", encoding="utf-8")
        (self.ha / "secrets.yaml").write_text("".join(f"{n}: x\n" for n in needed), encoding="utf-8")
        self.assertEqual(self._save(devicename="second")["missing_secrets"], [])


class SaveOptionTest(unittest.TestCase):
    """The option gates the endpoint and is off by default."""

    def test_off_by_default_and_declared(self):
        cfg = (ROOT / "config.yaml").read_text(encoding="utf-8")
        self.assertIn("  esp_yaml_save_enabled: false", cfg)
        self.assertIn("  esp_yaml_save_enabled: bool", cfg)

    def test_endpoint_writes_nothing_while_off(self):
        import webui
        for opts in ({}, {"esp_yaml_save_enabled": False}, {"esp_yaml_save_enabled": "false"}):
            with self.subTest(opts=opts), mock.patch.object(webui, "read_options", return_value=opts), \
                    mock.patch.object(webui._ey, "save") as save:
                code, payload = webui.esp_yaml_save({"preset": "x"})
                self.assertEqual((code, payload["code"]), (403, "disabled"))
                save.assert_not_called()

    def test_the_option_is_advertised_only_where_saving_can_work(self):
        js = (ROOT / "rootfs/usr/share/wmbus-webui/assets/app.js").read_text(encoding="utf-8")
        self.assertIn('const off = !eySave().enabled && eySave().state === "ok";', js)
        self.assertIn('${!save.enabled && save.state === "ok" ?', js)

    def test_texts_exist_in_every_language(self):
        import i18n
        js = (ROOT / "rootfs/usr/share/wmbus-webui/assets/app.js").read_text(encoding="utf-8")
        keys = set(re.findall(r't\("((?:ey_sav|cfg_eysave|bs_new_board)[a-z_]*)"', js))
        keys.add("cfg_desc_esp_yaml_save_enabled")
        self.assertGreater(len(keys), 12)
        for lang in ("en", "pl", "de", "cs", "sk"):
            self.assertEqual(keys - set(i18n.I18N[lang]), set(), lang)
            self.assertIn("  esp_yaml_save_enabled:",
                          (ROOT / "translations" / f"{lang}.yaml").read_text(encoding="utf-8"))


class SaveMessageTest(unittest.TestCase):
    """The Settings form asks for a restart only when the change needs one."""

    def _needs(self, **changes):
        import webui
        with mock.patch.object(webui, "read_options", return_value={}), \
                mock.patch.object(webui, "CONFIG_YAML_PATH", ROOT / "config.yaml"):
            values = {s["key"]: str(s["value"]) for s in webui.config_options_spec()}
            self.assertTrue(webui.LIVE_OPTIONS <= set(values))
            return webui.config_restart_needed({**values, **changes})

    def test_only_a_real_change_of_a_core_option_asks_for_a_restart(self):
        self.assertFalse(self._needs())  # the form sends every option back
        for key in ("esp_yaml_save_enabled", "esp_rx_api_enabled", "mbus_tab_visible"):
            self.assertFalse(self._needs(**{key: "true"}), key)
        self.assertTrue(self._needs(raw_topic="other/+/telegram"))
        self.assertTrue(self._needs(external_mqtt_password="x"))
        self.assertTrue(self._needs(esp_yaml_save_enabled="true", loglevel="debug"))

    def test_live_options_are_not_read_by_the_bridge(self):
        import webui
        scripts = [p for p in (ROOT / "rootfs/usr/bin").rglob("*.sh")]
        self.assertTrue(scripts)
        for p in scripts:
            text = p.read_text(encoding="utf-8")
            for key in webui.LIVE_OPTIONS:
                self.assertNotIn(f"'.{key}'", text, p.name)


if __name__ == "__main__":
    unittest.main()
