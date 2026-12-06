#!/usr/bin/env python3
"""webui.driver_fields for a user's external_* driver ("Show driver fields").

wmbusmeters 3.1.1 (checked 2026-12-06): without --driversdir it answers
"No such driver external_x"; with --driversdir given before --listfields it
lists the fields. It also prints warnings about a driver on stdout (e.g. a
calculated field it cannot parse), which must not end up as fields.
A fake binary reproduces that. Set WMBUS_REAL_BIN to also run the case
against a real binary.
"""

import importlib.util
import os
import stat
import sys
import tempfile
import textwrap
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / "rootfs" / "usr" / "bin"
sys.path.insert(0, str(BIN))

_TMP = tempfile.TemporaryDirectory()
BASE = Path(_TMP.name)
os.environ["WMBUS_BASE"] = str(BASE)
SPEC = importlib.util.spec_from_file_location("wmbus_webui_dfx", BIN / "webui.py")
webui = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(webui)

FAKE = textwrap.dedent("""\
    #!/usr/bin/env python3
    import os, re, sys
    d = None
    drv = None
    for a in sys.argv[1:]:
        if a.startswith("--driversdir="):
            if drv is not None:
                sys.exit(9)  # real wmbusmeters checks the name while reading args
            d = a.split("=", 1)[1]
        elif a.startswith("--listfields="):
            drv = a.split("=", 1)[1]
    known = {"mkradio3": ["total_m3"],
             "evo868": ["consumption_at_history_{storage_counter - 1 counter}_m3",
                        "history_{storage_counter-7counter}_date"]}
    if d:
        for f in sorted(os.listdir(d)):
            t = open(os.path.join(d, f), encoding="utf-8").read()
            m = re.search(r"^\\s*name\\s*=\\s*(\\w+)", t, re.M)
            if m:
                known[m.group(1)] = re.findall(r"^\\s*field\\s*=\\s*(\\w+)", t, re.M)
    if drv not in known:
        print("No such driver " + str(drv))
        sys.exit(1)
    print("Warning! Ignoring calculated field " + drv + " because parse failed:")
    print("No such field found \\"x\\"")
    print("x+y")
    print("^~~~~")
    print("           id  The meter id number.")
    for name in known[drv]:
        print("%13s  Field %s." % (name, name))
    print("-- See the driver source for further information.")
""")


class ExternalDriverFields(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        fake = Path(self.tmp.name) / "wmbusmeters"
        fake.write_text(FAKE, encoding="utf-8")
        fake.chmod(fake.stat().st_mode | stat.S_IXUSR)
        self.old_bin = webui.WMBUSMETERS_BIN
        webui.WMBUSMETERS_BIN = str(fake)
        webui.EXT_DRIVERS_DIR.mkdir(parents=True, exist_ok=True)
        for f in webui.EXT_DRIVERS_DIR.iterdir():
            f.unlink()
        webui.DRIVER_FIELDS_CACHE.clear()

    def tearDown(self):
        webui.WMBUSMETERS_BIN = self.old_bin
        self.tmp.cleanup()

    def write_driver(self, *fields):
        body = "driver {\n    name = external_test\n" + "".join(
            f"    field {{\n        field = {f}\n    }}\n" for f in fields) + "}\n"
        (webui.EXT_DRIVERS_DIR / "external_test.xmq").write_text(body, encoding="utf-8")

    def names(self, driver):
        ok, fields, err = webui.driver_fields(driver)
        self.assertTrue(ok, err)
        return [f["name"] for f in fields]

    def test_external_driver_lists_its_fields(self):
        self.write_driver("total_m3", "flow_m3h")
        self.assertEqual(self.names("external_test"), ["id", "total_m3", "flow_m3h"])

    def test_warnings_on_stdout_are_not_fields(self):
        self.write_driver("total_m3")
        names = self.names("external_test")
        self.assertTrue(all(n.replace("_", "").isalnum() for n in names), names)
        self.assertNotIn("x+y", names)

    def test_builtin_driver_unchanged(self):
        self.assertEqual(self.names("mkradio3"), ["id", "total_m3"])

    def test_templated_names_are_kept_and_notes_dropped(self):
        # Regression of 04d3899: its plain-word filter dropped {…} templates.
        self.assertEqual(self.names("evo868"), [
            "id", "consumption_at_history_{storage_counter - 1 counter}_m3",
            "history_{storage_counter-7counter}_date"])

    def test_discovery_catalog_reads_external_driver(self):
        import wmbus_discovery as wd
        self.write_driver("total_m3")
        cfg = wd.Config({"WMBUSMETERS_BIN": webui.WMBUSMETERS_BIN,
                         "EXT_DRIVERS_DIR": str(webui.EXT_DRIVERS_DIR)})
        disc = wd.Discovery(cfg, seen_avg=lambda mid: 0)
        self.assertEqual(sorted(disc._load_catalog("external_test")), ["id", "total_m3"])
        self.assertEqual(disc._load_catalog("external_absent"), {})
        self.assertEqual(sorted(disc._load_catalog("evo868")), [
            "consumption_at_history_{storage_counter - 1 counter}_m3",
            "history_{storage_counter-7counter}_date", "id"])
        self.assertEqual(disc.field_description("evo868", "history_3_date"),
                         "Field history_{storage_counter-7counter}_date.")

    def test_missing_external_file_is_refused_without_running(self):
        ok, fields, err = webui.driver_fields("external_test")
        self.assertFalse(ok)
        self.assertEqual(fields, [])

    def test_replaced_file_is_read_again(self):
        self.write_driver("total_m3")
        self.assertEqual(self.names("external_test"), ["id", "total_m3"])
        time.sleep(0.01)
        self.write_driver("total_m3", "flow_m3h")
        p = webui.EXT_DRIVERS_DIR / "external_test.xmq"
        st = p.stat()
        os.utime(p, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000))
        self.assertEqual(self.names("external_test"), ["id", "total_m3", "flow_m3h"])

    @unittest.skipUnless(os.environ.get("WMBUS_REAL_BIN"), "WMBUS_REAL_BIN not set")
    def test_real_binary(self):
        src = Path(os.environ["WMBUS_REAL_BIN"]).parents[1] / "drivers" / "src" / "mkradio3.xmq"
        text = src.read_text(encoding="utf-8")
        import re
        text = re.sub(r"^(\s*name\s*=\s*).*$", r"\1external_test", text, count=1, flags=re.M)
        (webui.EXT_DRIVERS_DIR / "external_test.xmq").write_text(text, encoding="utf-8")
        webui.WMBUSMETERS_BIN = os.environ["WMBUS_REAL_BIN"]
        names = self.names("external_test")
        self.assertIn("total_m3", names)
        self.assertIn("target_m3", names)


if __name__ == "__main__":
    unittest.main()
