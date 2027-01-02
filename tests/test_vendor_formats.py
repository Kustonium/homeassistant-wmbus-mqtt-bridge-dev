#!/usr/bin/env python3
"""vendor_formats.py: manufacturer formats described by data files.

Every shipped format must pass its own test telegrams; the engine must refuse
malformed files; the stage must publish only configured meters and keep the
fields of long and short frames together; a format wmbusmeters already
decodes must hand its meters back to wmbusmeters (wmbus_meters.py refresh).
"""

import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "rootfs" / "usr" / "bin"))

import vendor_formats as vf  # noqa: E402
import wmbus_meters as wm  # noqa: E402

FORMATS = ROOT / "rootfs" / "usr" / "share" / "wmbus-bridge" / "formats"
HC = json.loads((FORMATS / "bmeters_hydroclima_v34.json").read_text(encoding="utf-8"))
LONG_400 = HC["tests"][0]["telegram"]
SHORT_400 = HC["tests"][1]["telegram"]
LONG_445 = HC["tests"][2]["telegram"]
NEW_YEAR_LONG_400 = HC["tests"][4]["telegram"]
NEW_YEAR_SHORT_400 = HC["tests"][5]["telegram"]


class ShippedFormats(unittest.TestCase):
    def test_every_file_passes_its_tests(self):
        errors = []
        formats = vf.load_formats(str(FORMATS), errors)
        self.assertEqual(errors, [])
        self.assertTrue(formats)
        for fmt in formats:
            self.assertEqual(vf.run_tests(fmt), [], fmt.path)

    def test_check_cli(self):
        out = io.StringIO()
        with mock.patch("sys.stdout", out):
            rc = vf.main(["check", f"--formats-dir={FORMATS}"])
        self.assertEqual(rc, 0, out.getvalue())

    def test_long_frame_names_follow_the_wmbusmeters_driver(self):
        # When wmbusmeters takes the format over (driver hydroclimav34), the
        # entities must keep their names: the long-frame fields are its names.
        upstream = {"allocation_hca", "target_hca", "average_ambient_temperature_c",
                    "previous_average_ambient_temperature_c"}
        for ftype in ("13", "12"):
            names = {f["name"] for f in HC["frames"][ftype]["fields"]}
            self.assertEqual(names - {"previous_month_hca"}, upstream, ftype)
        new_year = HC["frames"]["14"]
        self.assertEqual({f["name"] for f in new_year["fields"]} | set(new_year["not_sent"]), upstream)

    def test_a_wrong_expectation_fails(self):
        spec = json.loads(json.dumps(HC))
        spec["tests"][0]["expect"]["allocation_hca"] = 51.8
        self.assertTrue(vf.run_tests(vf.Format(spec)))


class Engine(unittest.TestCase):
    def test_expression(self):
        f = vf.compile_expr("((id0 ^ id3) << 8) | (id1 ^ id2)")
        self.assertEqual(f([0x99, 0x03, 0x24, 0x78]), 0xE127)
        self.assertEqual(vf.compile_expr("0x10 + 3 - 1")([0, 0, 0, 0]), 18)

    def test_expression_refuses_anything_else(self):
        for bad in ("__import__('os')", "id4", "id0 ** 2", "open", "id0 +", "(id0", "1; 2"):
            with self.assertRaises(vf.FormatError, msg=bad):
                vf.compile_expr(bad)

    def test_word_round_trip(self):
        fmt = vf.Format(HC)
        env = {"A": 0x7820, "X": 0x7ADE, "D": 0xCE9A}
        for seed in range(16):
            for p in (0, 1, 517, 0x0800, 0xFFFF):
                c = fmt._encode_upto(p, seed, env, len(fmt.steps))
                self.assertEqual(fmt.decode_word(c, seed, env), p)

    def test_short_frame_needs_a_long_frame_first(self):
        fmt = vf.Format(HC)
        cache = {}
        self.assertIsNone(fmt.decode(bytes.fromhex(SHORT_400), cache))
        fmt.decode(bytes.fromhex(LONG_400), cache)
        mid, fields = fmt.decode(bytes.fromhex(SHORT_400), cache)
        self.assertEqual(mid, "78240400")
        self.assertEqual(fields["previous_month_10_hca"], 23.6)

    @staticmethod
    def other_series(d, seed=9, xor=0x1234):
        """A made-up long frame of an allocator with the XOR constant xor."""
        spec = json.loads(json.dumps(HC))
        spec["vars"]["X"]["try"] = [xor]
        enc = vf.Format(spec)
        raw = bytearray.fromhex(LONG_400)
        raw[4:8] = bytes.fromhex("78563412")
        raw[12] = (raw[12] & 0xF0) | seed
        env = {"A": enc.vars_expr["A"](list(raw[4:8])), "X": xor, "D": d}
        words = {9: 938, 11: 1942, 13: 517, 15: 1866, 17: 446, 25: 0, 27: 0, 29: 0, 31: 0x1F, 33: 0x0800}
        for off, plain in words.items():
            raw[11 + off:13 + off] = enc._encode_upto(plain, seed, env, len(enc.steps)).to_bytes(2, "little")
        return bytes(raw)

    def test_a_series_with_another_constant_is_not_decoded(self):
        fmt = vf.Format(HC)
        for d in (0xCE9A, 0x923F):
            for seed in range(16):
                cache, rejected = {}, set()
                self.assertIsNone(fmt.decode(self.other_series(d, seed), cache, rejected), (hex(d), seed))
                self.assertEqual((cache, rejected), ({}, {"12345678"}))
                # the same made-up frame with each known constant decodes
                for xor in (0x7ADE, 0x7B28):
                    got = fmt.decode(self.other_series(d, seed, xor), cache, rejected)
                    self.assertEqual(got[1]["allocation_hca"], 51.7)
                    self.assertEqual(cache, {"12345678:X": xor, "12345678:D": d})

    def test_short_frame_uses_the_series_of_the_long_one(self):
        spec = json.loads(json.dumps(HC))
        spec["vars"]["X"]["try"] = ["0x7B28"]
        enc = vf.Format(spec)
        fmt, cache = vf.Format(HC), {}
        fmt.decode(self.other_series(0x923F, xor=0x7B28), cache)
        raw = bytearray.fromhex(SHORT_400)
        raw[4:8] = bytes.fromhex("78563412")
        env = {"A": enc.vars_expr["A"](list(raw[4:8])), "X": 0x7B28, "D": 0x923F}
        for i in range(12):
            raw[14 + 2 * i:16 + 2 * i] = enc._encode_upto(400 - i, raw[12] & 15, env, 5).to_bytes(2, "little")
        fields = fmt.decode(bytes(raw), cache)[1]
        self.assertEqual(list(fields.values()), [round((400 - i) * 0.1, 6) for i in range(12)])

    def test_no_word_fits_both_series(self):
        # One frame must tell the series: for every cipher word at most one of
        # the constants gives a known D, whatever the plain value is.
        known = {0xCE9A, 0x923F}
        for x in range(0x10000):
            diff = ((x ^ 0x7ADE) - (x ^ 0x7B28)) & 0xFFFF
            self.assertFalse({(d + diff) & 0xFFFF for d in known} & known)

    def test_new_year_frame_of_a_series_with_another_constant_is_not_decoded(self):
        # Frame 0x14 has no 0x0800 and 0x001F: the known D alone must tell.
        spec = json.loads(json.dumps(HC))
        for xor, decodes in ((0x1234, False), (0x7B28, True), (0x7ADE, True)):
            spec["vars"]["X"]["try"] = [xor]
            enc = vf.Format(spec)
            for d in (0xCE9A, 0x923F):
                for seed in range(16):
                    raw = bytearray.fromhex(NEW_YEAR_LONG_400)
                    raw[12] = (raw[12] & 0xF0) | seed
                    env = {"A": enc.vars_expr["A"](list(raw[4:8])), "X": xor, "D": d}
                    for off, plain in {9: 813, 11: 1891, 29: 0}.items():
                        raw[11 + off:13 + off] = enc._encode_upto(plain, seed, env, 5).to_bytes(2, "little")
                    got = vf.Format(HC).decode(bytes(raw), {})
                    self.assertEqual(got and got[1].get("target_hca"), 81.3 if decodes else None, (xor, hex(d), seed))

    def test_bad_solve_and_not_sent_are_refused(self):
        spec = json.loads(json.dumps(HC))
        del spec["vars"]["D"]["solve"]["one_of"]  # nothing would tell the series
        self.assertRaises(vf.FormatError, vf.Format, spec)
        spec = json.loads(json.dumps(HC))
        del spec["vars"]["D"]["solve"]["plain"]["14"]
        self.assertRaises(vf.FormatError, vf.Format, spec)
        spec = json.loads(json.dumps(HC))
        spec["frames"]["14"]["not_sent"].append("target_hca")
        self.assertRaises(vf.FormatError, vf.Format, spec)

    def test_each_check_alone_refuses(self):
        # An unknown D with the known constant: only one_of can tell.
        self.assertIsNone(vf.Format(HC).decode(self.other_series(0x1234, xor=0x7ADE), {}))
        # A damaged constant word with a known D: only check can tell.
        for off in (29, 31):
            raw = bytearray.fromhex(LONG_400)
            raw[11 + off] ^= 1
            self.assertIsNone(vf.Format(HC).decode(bytes(raw), {}), off)

    def test_a_refused_frame_keeps_the_solved_value(self):
        fmt, cache = vf.Format(HC), {}
        fmt.decode(bytes.fromhex(LONG_400), cache)
        before = dict(cache)
        raw = bytearray.fromhex(LONG_400)
        raw[11 + 33] ^= 1
        self.assertIsNone(fmt.decode(bytes(raw), cache))
        self.assertEqual(cache, before)
        self.assertEqual(fmt.decode(bytes.fromhex(SHORT_400), cache)[1]["previous_month_10_hca"], 23.6)

    def test_other_frames_do_not_match(self):
        fmt = vf.Format(HC)
        # izar-like frame of another manufacturer, and a Hydroclima of version 0x53
        self.assertIsNone(fmt.decode(bytes.fromhex("1944304C72242421D401A2013D4013DD8B46A4999C1293E582CC"), {}))
        other_version = LONG_400[:16] + "53" + LONG_400[18:]
        self.assertIsNone(fmt.decode(bytes.fromhex(other_version), {}))

    def test_malformed_files_are_refused(self):
        def broken(**changes):
            spec = json.loads(json.dumps(HC))
            spec.update(changes)
            return spec
        cases = [
            broken(schema=2),
            broken(name="Bad-Name"),
            broken(tests=[]),
            broken(transform=[{"op": "mul", "const": 3}]),
            broken(transform=[{"op": "add", "var": "D"}, {"op": "add", "var": "A"}]),  # D not last
            broken(vars={"A": {"expr": "id0 ** 2"}}),
            broken(frames={}),
        ]
        for spec in cases:
            with self.assertRaises(vf.FormatError):
                vf.Format(spec)


class Stage(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        (self.dir / "meter-0001").write_text("name=radiator\nid=78240400\ndriver=vendor_bmeters_hydroclima_v34\n")

    def tearDown(self):
        self.tmp.cleanup()

    def stage(self, lines, status=None, formats=FORMATS, err=None):
        args = ["stage", f"--meter-dir={self.dir}", f"--formats-dir={formats}"]
        if status is not None:
            p = self.dir / "status.json"
            p.write_text(json.dumps(status))
            args.append(f"--status={p}")
        out = io.StringIO()
        with mock.patch("sys.stdin", io.StringIO("".join(x + "\n" for x in lines))), \
                mock.patch("sys.stdout", out), mock.patch("sys.stderr", err or io.StringIO()):
            self.assertEqual(vf.main(args), 0)
        return [json.loads(x) for x in out.getvalue().splitlines()]

    def test_configured_meter_long_then_short(self):
        rows = self.stage([SHORT_400, LONG_400, SHORT_400, "not hex", LONG_445])
        self.assertEqual(len(rows), 2)  # short before long: skipped; 445 not configured
        first, second = rows
        self.assertEqual(first["_"], "telegram")
        self.assertEqual(first["id"], "78240400")
        self.assertEqual(first["name"], "radiator")
        self.assertEqual(first["driver"], "vendor_bmeters_hydroclima_v34")
        self.assertEqual(first["allocation_hca"], 51.7)
        self.assertNotIn("previous_month_10_hca", first)
        # the short frame adds the history and keeps the long frame's values
        self.assertEqual(second["previous_month_10_hca"], 23.6)
        self.assertEqual(second["allocation_hca"], 51.7)
        self.assertIn("timestamp", second)

    def test_new_year_withdraws_the_current_reading(self):
        # December's reading stayed on as the current one (discussion 209).
        rows = self.stage([LONG_400, SHORT_400, NEW_YEAR_LONG_400, NEW_YEAR_SHORT_400, LONG_400])
        self.assertEqual([r.get("allocation_hca") for r in rows], [51.7, 51.7, None, None, 51.7])
        for r in rows[2:4]:
            self.assertNotIn("allocation_hca", r)  # not null either
            self.assertNotIn("average_ambient_temperature_c", r)
            self.assertEqual(r["target_hca"], 81.3)
        self.assertEqual(rows[1]["target_hca"], 93.8)
        self.assertEqual(rows[3]["previous_month_11_hca"], 40.5)
        # Alone, as after a restart in January.
        rows = self.stage([NEW_YEAR_LONG_400, NEW_YEAR_SHORT_400])
        self.assertEqual([r["target_hca"] for r in rows], [81.3, 81.3])

    def test_unknown_series_is_reported_once_and_publishes_nothing(self):
        (self.dir / "meter-0002").write_text("name=other\nid=12345678\ndriver=vendor_bmeters_hydroclima_v34\n")
        frame = Engine.other_series(0xCE9A).hex()
        err = io.StringIO()
        rows = self.stage([frame, frame, LONG_400], err=err)
        self.assertEqual([r["id"] for r in rows], ["78240400"])
        self.assertEqual(err.getvalue().count("meter 12345678"), 1)

    def test_upstream_or_failed_format_is_not_used(self):
        for row in ({"name": HC["name"], "ok": True, "upstream_driver": "hydroclima"},
                    {"name": HC["name"], "ok": False, "upstream_driver": ""}):
            self.assertEqual(self.stage([LONG_400], status={"formats": [row]}), [])

    def test_broken_formats_dir_still_reads_to_the_end(self):
        bad = self.dir / "formats"
        bad.mkdir()
        (bad / "x.json").write_text("{not json")
        self.assertEqual(self.stage([LONG_400] * 3, formats=bad), [])


class Upstream(unittest.TestCase):
    def fake(self, stdout):
        return mock.patch("subprocess.run", return_value=subprocess.CompletedProcess([], 0, stdout, ""))

    def test_probe_with_the_values_means_handled_upstream(self):
        fmt = vf.Format(HC)
        line = json.dumps({"_": "telegram", "driver": "hydroclima", "id": "78240400",
                           "target_hca": 81.3, "previous_average_ambient_temperature_c": 18.91})
        with self.fake("noise\n" + line + "\n"):
            self.assertEqual(vf.probe_upstream(fmt, "wmbusmeters"), "hydroclima")

    def test_null_or_partial_values_are_not_enough(self):
        fmt = vf.Format(HC)
        for obj in ({"_": "telegram", "driver": "hydroclima", "allocation_hca": None},
                    {"_": "telegram", "driver": "hydroclima", "target_hca": 81.3}):
            with self.fake(json.dumps(obj) + "\n"):
                self.assertEqual(vf.probe_upstream(fmt, "wmbusmeters"), "")

    def test_missing_wmbusmeters(self):
        with mock.patch("subprocess.run", side_effect=FileNotFoundError):
            self.assertEqual(vf.probe_upstream(vf.Format(HC), "/nowhere"), "")

    def test_status_file(self):
        with tempfile.TemporaryDirectory() as d:
            status = os.path.join(d, "s.json")
            with self.fake(""), mock.patch("sys.stderr", io.StringIO()):
                vf.main(["upstream", f"--status={status}", f"--formats-dir={FORMATS}", "--wmbusmeters=x"])
            rows = vf.read_status(status)
            self.assertTrue(rows[HC["name"]]["ok"])
            self.assertEqual(rows[HC["name"]]["upstream_driver"], "")


class MeterRouting(unittest.TestCase):
    METERS = [
        {"id": "water", "meter_id": "03264950", "type": "hydrodigit"},
        {"id": "radiator", "meter_id": "78240400", "type": "other", "type_other": "vendor_bmeters_hydroclima_v34"},
        {"id": "nope", "meter_id": "12345678", "type": "other", "type_other": "vendor_unknown_format"},
    ]

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = Path(self.tmp.name)
        self.main = d / "etc" / "wmbusmeters.d"
        self.vendor = d / "vendor" / "meters.d"
        self.main.mkdir(parents=True)
        self.vendor.mkdir(parents=True)
        (self.vendor / "meter-0009").write_text("stale\n")
        self.options = d / "options.json"
        self.options.write_text(json.dumps({"meters": self.METERS}))
        self.status = d / "status_vendor_formats.json"

    def tearDown(self):
        self.tmp.cleanup()

    def refresh(self, upstream=""):
        self.status.write_text(json.dumps({"formats": [
            {"name": HC["name"], "ok": True, "reason": "", "upstream_driver": upstream}]}))
        out, err = io.StringIO(), io.StringIO()
        with mock.patch("sys.stdout", out), mock.patch("sys.stderr", err):
            wm.main(["refresh", f"--options={self.options}", f"--meter-dir={self.main}",
                     "--search-candidates-file=", f"--vendor-meter-dir={self.vendor}",
                     f"--vendor-status={self.status}", f"--vendor-formats-dir={FORMATS}"])
        sets = dict(ln.split("\x1f")[1:3] for ln in out.getvalue().splitlines() if ln.startswith("set\x1f"))
        return sets, err.getvalue()

    def files(self, d):
        return {p.name: p.read_text() for p in sorted(d.glob("meter-*"))}

    def test_vendor_meter_goes_to_its_own_directory(self):
        sets, err = self.refresh()
        self.assertEqual(sets["VENDOR_METERS_COUNT"], "1")
        self.assertEqual(sets["OFFICIAL_METERS_COUNT"], "2")
        main, vendor = self.files(self.main), self.files(self.vendor)
        self.assertEqual(list(vendor), ["meter-0001"])
        self.assertIn("driver=vendor_bmeters_hydroclima_v34", vendor["meter-0001"])
        self.assertEqual(len(main), 1)
        self.assertNotIn("vendor_", "".join(main.values()))
        self.assertIn("vendor_unknown_format", err)  # skipped with a warning
        self.assertEqual(vf.read_meters(str(self.vendor)), {"78240400": ("radiator", "vendor_bmeters_hydroclima_v34")})

    def test_upstream_driver_takes_over(self):
        sets, err = self.refresh(upstream="hydroclima")
        self.assertEqual(sets["VENDOR_METERS_COUNT"], "0")
        self.assertEqual(self.files(self.vendor), {})
        main = "".join(self.files(self.main).values())
        self.assertIn("id=78240400\ndriver=hydroclima\n", main)
        self.assertIn("wmbusmeters now decodes", err)


if __name__ == "__main__":
    unittest.main()
