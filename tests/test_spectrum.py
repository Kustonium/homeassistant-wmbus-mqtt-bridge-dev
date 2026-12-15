#!/usr/bin/env python3
"""Spectrum analyzer (spectrum.py, esp_books.SpectrumBook): bytes -> dBm,
transmitters found in made-up sweeps, tolerance status, the YAML row equal to
what the board YAML generator writes, and the book keeping 15 minutes."""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / "rootfs" / "usr" / "bin"
os.environ["WMBUS_ESP_COMPONENT_DIR"] = str(ROOT / "rootfs" / "usr" / "share" / "wmbus-webui" / "esp-component")
sys.path.insert(0, str(BIN))

import bridge_ledger as bl  # noqa: E402
import esp_books  # noqa: E402
import esp_yaml  # noqa: E402
import spectrum as sp  # noqa: E402

F0, STEP, N = 868000, 10, 101  # 868.000-869.000 MHz


def sweep(signals=(), noise=-118):
    """dBm per point; signals = [(f_khz, dBm, half-width in points)]."""
    out = [noise] * N
    for f, level, half in signals:
        c = round((f - F0) / STEP)
        for i in range(c - half, c + half + 1):
            if 0 <= i < N:
                out[i] = max(out[i], level - 3 * abs(i - c))
    return out


def frame(t, signals=(), noise=-118):
    s = sweep(signals, noise)
    return {"t": t, "f0_khz": F0, "step_khz": STEP, "n": N, "sweeps": 20,
            "max": sp.encode(s), "avg": sp.encode([noise] * N)}


class CodecTest(unittest.TestCase):
    def test_byte_is_dbm_plus_160(self):
        self.assertEqual(sp.decode(sp.encode([-160, -120, -42, 0])), [-160, -120, -42, 0])
        self.assertEqual(sp.decode(sp.encode([-200])), [-160])  # clipped at 0

    def test_bad_base64_is_empty(self):
        self.assertEqual(sp.decode("!!not base64"), [])

    def test_frame_must_match_its_point_count(self):
        f = frame(1)
        self.assertTrue(sp.valid_frame(f))
        self.assertFalse(sp.valid_frame(dict(f, n=50)))
        self.assertFalse(sp.valid_frame(dict(f, n=500)))


class CommandTest(unittest.TestCase):
    def test_limits_of_the_contract(self):
        self.assertEqual(sp.check_command(868000, 869000, 10, 300), "")
        self.assertTrue(sp.check_command(862000, 869000, 10, 300))   # below 863 MHz
        self.assertTrue(sp.check_command(868000, 869000, 1, 300))    # 1001 points
        self.assertTrue(sp.check_command(868000, 869000, 10, 5))     # too short
        self.assertTrue(sp.check_command(869000, 868000, 10, 300))   # reversed


class PeakTest(unittest.TestCase):
    def test_meter_on_channel_is_in_tolerance(self):
        agg = sp.aggregate([frame(i, [(868950, -70, 2)]) for i in range(5)])
        peaks = sp.find_peaks(agg)
        self.assertEqual(len(peaks), 1)
        p = peaks[0]
        self.assertAlmostEqual(p["f_khz"], 868950, delta=1)
        self.assertEqual(p["channel"], "T1/C1")
        self.assertEqual(p["status"], "ok")
        self.assertEqual(p["flashes"], 5)
        self.assertEqual(p["max_dbm"], -70)

    def test_status_bands(self):
        self.assertEqual(sp.status(52), "ok")
        self.assertEqual(sp.status(-60), "edge")
        self.assertEqual(sp.status(74), "edge")
        self.assertEqual(sp.status(-75), "off")

    def test_meter_600_khz_low_is_off_channel_near_s1(self):
        # The forum case: a T-mode meter heard at 868.35 instead of 868.95.
        agg = sp.aggregate([frame(i, [(868350, -80, 3)] if i % 3 == 0 else ()) for i in range(9)])
        (p,) = sp.find_peaks(agg)
        self.assertEqual(p["channel"], "S1")
        self.assertAlmostEqual(p["offset_khz"], 50, delta=1)
        self.assertEqual(p["flashes"], 3)

    def test_two_transmitters_and_centroid_between_tones(self):
        two_tone = [(868920, -75, 1), (868980, -75, 1)]  # FSK tones +-30 kHz
        agg = sp.aggregate([frame(1, two_tone + [(868400, -90, 1)])])
        peaks = sp.find_peaks(agg)
        self.assertEqual([round(p["f_khz"]) for p in peaks][0], 868400)
        self.assertEqual(len(peaks), 3 if peaks[1]["hi_khz"] < 868980 else 2)

    def test_one_or_two_bursts_are_no_verdict(self):
        for n, want in ((1, "few"), (2, "few"), (3, "off")):
            frames = [frame(100 + k, [(868770, -79, 1)] if k < n else ()) for k in range(9)]
            (p,) = sp.board_view({"frames": frames}, now=110)["peaks"]
            self.assertEqual((p["flashes"], p["status"], "yaml" in p), (n, want, want == "off"))

    def test_two_tones_caught_apart_are_one_meter_on_its_channel(self):
        # Only the tones were caught, the upper one 15 dB weaker.
        agg = sp.aggregate([frame(k, [(868890, -75, 1)] if k % 2 else [(868990, -90, 1)]) for k in range(6)])
        (p,) = sp.find_peaks(agg)
        self.assertAlmostEqual(p["f_khz"], 868940, delta=10)
        self.assertEqual((p["status"], p["flashes"]), ("ok", 6))

    def test_lower_tone_joins_the_signal_around_the_channel(self):
        # As scanned on 15.12.2026: a strong signal from 868.93 to 869.00 and
        # a separate run at 868.89, shown as a second meter "at the limit".
        wide = [(868940, -56, 1), (868970, -90, 1), (868990, -81, 1)]
        agg = sp.aggregate([frame(k, wide if k % 2 else [(868890, -82, 1)]) for k in range(8)])
        (p,) = sp.find_peaks(agg)
        self.assertEqual(p["status"], "ok")
        self.assertEqual(p["lo_khz"], 868880)

    def test_a_meter_off_its_channel_stays_beside_one_on_it(self):
        agg = sp.aggregate([frame(k, [(868950, -60, 2), (868770, -80, 1)]) for k in range(5)])
        self.assertEqual([p["status"] for p in sp.find_peaks(agg)], ["off", "ok"])

    def test_only_the_latest_scan_settings_count(self):
        old = dict(frame(1, [(868300, -60, 1)]), f0_khz=868700)
        agg = sp.aggregate([old, frame(2)])
        self.assertEqual(agg["frames"], 1)
        self.assertEqual(sp.find_peaks(agg), [])

    def test_quiet_band_has_no_peaks(self):
        self.assertEqual(sp.find_peaks(sp.aggregate([frame(i) for i in range(3)])), [])


class YamlTest(unittest.TestCase):
    def _generator_line(self, freq):
        preset = next(p for p in esp_yaml.catalog()["presets"] if p["radio_type"] == "SX1262")
        text = esp_yaml.generate({"preset": preset["id"], "listen_mode": "t1", "frequency": freq})["yaml"]
        return [l.split("#")[0].rstrip() for l in text.splitlines()
                if l.startswith("  frequency:") or l.startswith("  listen_mode:")]

    def test_yaml_row_equals_the_generator(self):
        for f_khz in (868352.4, 868347.0, 868300.0, 869010.0):
            with self.subTest(f=f_khz):
                block = [l.split("#")[0].rstrip() for l in sp.yaml_block(f_khz).splitlines()
                         if l.startswith("  frequency:") or l.startswith("  listen_mode:")]
                gen = self._generator_line(sp.yaml_frequency(f_khz))
                self.assertEqual(sorted(block), sorted(gen))

    def test_rounded_to_10_khz_with_a_dot(self):
        self.assertEqual(sp.yaml_frequency(868352.4), "868.35")
        self.assertEqual(sp.yaml_frequency(868347.0), "868.35")
        self.assertIn("measured 868.352 MHz", sp.yaml_block(868352.4))

    def test_board_view_gives_yaml_only_off_tolerance(self):
        entry = {"state": {"available": True},
                 "frames": [frame(100 + k, [(868950, -70, 1), (868650, -80, 1), (868350, -85, 1)]) for k in range(3)]}
        view = sp.board_view(entry, now=103)
        by = {round(p["f_khz"] / 10): p for p in view["peaks"]}
        self.assertEqual(by[86895]["status"], "ok")
        self.assertNotIn("yaml", by[86895])                     # T1 on its channel
        self.assertEqual(by[86865]["status"], "off")
        self.assertIn("frequency: 868.65", by[86865]["yaml"])   # between the channels
        self.assertEqual((by[86835]["channel"], by[86835]["status"]), ("S1", "ok"))
        self.assertIn("frequency: 868.35", by[86835]["yaml"])   # S1, or T1 far off

    def test_board_view_drops_frames_older_than_15_minutes(self):
        entry = {"frames": [frame(0, [(868950, -70, 1)])]}
        self.assertEqual(sp.board_view(entry, now=sp.KEEP_S + 1)["peaks"], [])


class NameTest(unittest.TestCase):
    """Meter numbers from frames other boards received at the flash seconds
    (made-up ids 99000001...)."""

    def _peaks(self, every, n=30):
        frames = [frame(100 + k, [(868950, -70, 1)] if k % every == 0 else ()) for k in range(n)]
        return sp.board_view({"frames": frames}, now=100 + n, events=self.events)["peaks"]

    def test_meter_matching_every_flash_is_named(self):
        self.events = [(100 + k, "99000001", "T1") for k in range(0, 30, 5)]
        self.events += [(100 + k, "99000002", "T1") for k in (2, 13)]       # unrelated
        (p,) = self._peaks(5)
        self.assertEqual(p["meter"], {"id": "99000001", "hits": 6, "flashes": 6})

    def test_one_second_of_clock_difference_still_matches(self):
        self.events = [(101 + k, "99000001", "C1") for k in range(0, 30, 5)]
        self.assertEqual(self._peaks(5)[0]["meter"]["id"], "99000001")

    def test_too_few_hits_gives_candidates_only(self):
        self.events = [(100, "99000001", "T1"), (105, "99000003", "T1")]
        (p,) = self._peaks(5)
        self.assertNotIn("meter", p)
        self.assertEqual({c["id"] for c in p["meter_candidates"]}, {"99000001", "99000003"})

    def test_s1_frames_do_not_name_a_t1_transmitter(self):
        self.events = [(100 + k, "99000004", "S1") for k in range(0, 30, 5)]
        (p,) = self._peaks(5)
        self.assertNotIn("meter", p)
        self.assertNotIn("meter_candidates", p)

    def test_received_at_is_preferred_over_the_add_on_time(self):
        self.assertEqual(sp.rx_epoch({"received_at": "2026-12-13T18:00:05Z", "bridge_rx_time": 1}),
                         1797184805)
        self.assertEqual(sp.rx_epoch({"received_at": "", "bridge_rx_time": 42}), 42)


class BookTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "status_esp_spectrum.json")
        self.clock = [1000.0]
        self._now = bl.now
        bl.now = lambda: self.clock[0]

    def tearDown(self):
        bl.now = self._now
        self.tmp.cleanup()

    def _read(self):
        with open(self.path, encoding="utf-8") as fh:
            return json.load(fh)

    def test_state_and_frames_per_board(self):
        book = esp_books.SpectrumBook(self.path)
        book.deliver(b"wmbus/tbeam/spectrum/state", b'{"available":true,"state":"idle"}', True)
        self.clock[0] += book.FULL_EVERY_S
        book.deliver(b"wmbus/tbeam/spectrum", json.dumps(frame(1000)).encode())
        book.deliver(b"wmbus/tbeam/spectrum/cmd", b'{"action":"stop"}')   # our own command: ignored
        book.deliver(b"wmbus/tbeam/rx", b"{}")
        data = self._read()
        self.assertEqual(list(data), ["tbeam"])
        self.assertTrue(data["tbeam"]["state"]["available"])
        self.assertEqual(len(data["tbeam"]["frames"]), 1)

    def test_keeps_15_minutes(self):
        book = esp_books.SpectrumBook(self.path)
        for i in range(3):
            self.clock[0] = 1000.0 + i * 500
            book.deliver(b"wmbus/b/spectrum", json.dumps(frame(self.clock[0])).encode())
        self.assertEqual(len(self._read()["b"]["frames"]), 2)  # 1000 dropped at 2000

    def test_cleared_retained_state(self):
        book = esp_books.SpectrumBook(self.path)
        book.deliver(b"wmbus/b/spectrum/state", b'{"available":true}', True)
        book.deliver(b"wmbus/b/spectrum/state", b"", True)
        self.assertEqual(self._read()["b"]["state"], {})

    def test_spectrum_file_is_not_saved_in_the_runtime_snapshot(self):
        self.assertIn("status_esp_spectrum.json", bl.RUNTIME_LOGS)
        self.assertIn(os.path.basename(esp_books.live_path(self.path)), bl.RUNTIME_LOGS)

    def test_frames_get_rising_ids_and_the_live_file_the_newest(self):
        book = esp_books.SpectrumBook(self.path)
        for k in range(40):  # ten seconds of 250 ms frames
            self.clock[0] = 1000.0 + k * 0.25
            book.deliver(b"wmbus/b/spectrum", json.dumps(dict(frame(1000 + k // 4), ms=250 * (k % 4), seq=k)).encode())
        book.deliver(b"wmbus/b/spectrum/state", b'{"available":true,"state":"scanning"}', True)
        full = self._read()["b"]["frames"]
        self.assertEqual([f["_id"] for f in full], list(range(1, 41)))
        with open(esp_books.live_path(self.path), encoding="utf-8") as fh:
            live = json.load(fh)["b"]
        self.assertEqual([f["_id"] for f in live["frames"]], list(range(41 - book.LIVE_FRAMES, 41)))
        self.assertEqual(live["state"]["state"], "scanning")
        rows = sp.frame_rows(live, 38)
        self.assertEqual([r["id"] for r in rows["rows"]], [39, 40])
        self.assertEqual(rows["grid"], [F0, STEP, N])
        self.assertAlmostEqual(rows["rows"][-1]["t"], 1009.75)


class QuarterSecondTest(unittest.TestCase):
    """Firmware with 250 ms frames: four rows a second, flashes still in seconds."""

    def _frames(self):
        out = []
        for k in range(40):
            sig = [(868950, -70, 1)] if k in (8, 9, 10, 21) else ()   # seconds 1002, 1005
            out.append(dict(frame(1000 + k // 4, sig), ms=250 * (k % 4), seq=k, _id=k + 1))
        return out

    def test_frame_time_has_the_milliseconds(self):
        self.assertEqual(sp.frame_time({"t": 1000, "ms": 750}), 1000.75)
        self.assertEqual(sp.frame_time({"t": 1000}), 1000.0)            # first firmware: whole seconds
        self.assertEqual(sp.frame_time({"t": 0, "_rx": 5.5}), 5.5)      # clock not set yet

    def test_one_burst_over_three_frames_is_one_flash(self):
        (p,) = sp.find_peaks(sp.aggregate(self._frames()))
        self.assertEqual(p["flashes"], 2)

    def test_waterfall_rows_are_base64_with_ids(self):
        view = sp.board_view({"frames": self._frames()}, now=1010)
        self.assertEqual(len(view["rows"]), 40)
        self.assertEqual(sp.decode(view["rows"][0])[0], -118)
        self.assertEqual(view["row_ids"][-1], 40)
        self.assertEqual(view["last_id"], 40)
        self.assertEqual((view["frames"], view["seconds"]), (40, 10))


class PayloadTest(unittest.TestCase):
    """api/spectrum lists every board that sends its health pulse, with its chip."""

    def test_boards_from_health_pulse_and_config(self):
        import importlib.util
        with tempfile.TemporaryDirectory() as d:
            os.environ["WMBUS_BASE"] = d
            os.environ["WMBUS_RUNTIME"] = d
            spec = importlib.util.spec_from_file_location("wmbus_webui_spectrum", BIN / "webui.py")
            webui = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(webui)
            Path(d, "status_esp_health.json").write_text(json.dumps({
                "board-a": {"chip": "sx1262", "_bridge_rx_epoch": 1},
                "board-b": {"chip": "CC1101", "_bridge_rx_epoch": 1}}), encoding="utf-8")
            Path(d, "status_esp_spectrum.json").write_text(json.dumps({
                "board-a": {"state": {"available": True, "state": "idle"}, "frames": []}}), encoding="utf-8")
            out = webui.spectrum_payload()
            by = {b["name"]: b for b in out["boards"]}
            self.assertEqual(set(by), {"board-a", "board-b"})
            self.assertEqual(by["board-a"]["radio"], "SX1262")
            self.assertTrue(by["board-a"]["available"])
            self.assertEqual(by["board-b"]["radio"], "CC1101")
            self.assertFalse(by["board-b"]["available"])
            self.assertEqual(out["board"], "board-a")

            # Naming from the /rx history: frames of board-b (not the scanner's own).
            import time as _t
            now = int(_t.time())
            frames = [dict(frame(now - 30 + k, [(868950, -70, 1)] if k % 5 == 0 else ()), _rx=now - 30 + k)
                      for k in range(30)]
            Path(d, "status_esp_spectrum.json").write_text(json.dumps({
                "board-a": {"state": {"available": True, "state": "scanning"}, "frames": frames}}), encoding="utf-8")
            hist = [{"meter_id": "99000001", "mode": "T1", "source": "board-b", "bridge_rx_time": now - 30 + k,
                     "received_at": ""} for k in range(0, 30, 5)]
            hist += [{"meter_id": "99000009", "mode": "T1", "source": "board-a", "bridge_rx_time": now - 30 + k,
                      "received_at": ""} for k in range(0, 30, 5)]
            Path(d, "esp_rf_rx_history.jsonl").write_text("\n" + "\n".join(json.dumps(h) for h in hist) + "\n",
                                                          encoding="utf-8")
            (p,) = webui.spectrum_payload("board-a")["scan"]["peaks"]
            self.assertEqual(p["meter"]["id"], "99000001")


if __name__ == "__main__":
    unittest.main()
