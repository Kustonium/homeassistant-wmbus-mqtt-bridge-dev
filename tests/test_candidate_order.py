#!/usr/bin/env python3
"""Discover, list of heard meters: the ones marked on a board (highlight_meters)
come first as one block, then the media groups, the silent ones last. Runs the
real candidateTable() from app.js in node."""

import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

APP = Path(__file__).resolve().parents[1] / "rootfs/usr/share/wmbus-webui/assets/app.js"

STUBS = """
const state = {data: {}, candidateSort: SORT, expandedActions: new Set()};
const t = (k, d) => k.startsWith("candidates_") ? "[" + k + "]" : k.startsWith("media_") ? "[" + k + "]" : d;
const escapeHtml = (s) => String(s);
const mediaIcon = (type) => ({icon: "", mc: type});
const compactManufacturer = (s) => s;
const mediaIconHtml = () => "", seenWindowHint = () => "", receptionLegendInfo = () => "",
  unitFromKey = () => "", reportedIdNote = () => "", xdrvMatchPill = () => "",
  bandSecurityBadges = () => "", encBadge = () => "", fmtTime = () => "",
  fmtInterval = () => "", espReceptionBadges = () => "";
"""


def _row(mid, media, flagged=False, silent=False, seen=1):
    return {"id": mid, "type": media, "esp_flagged": "true" if flagged else "false",
            "recent_silent": "true" if silent else "false", "seen_60m": seen}


# Fake numbers, in the order the backend sends them (silent last, by medium).
ROWS = [_row("10000001", "water", seen=5), _row("10000002", "water", flagged=True, seen=9),
        _row("10000003", "electricity"), _row("10000004", "electricity", flagged=True, seen=3),
        _row("10000005", "water", flagged=True, silent=True, seen=0),
        _row("10000006", "water", silent=True, seen=0)]


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class CandidateOrderTest(unittest.TestCase):
    def _order(self, rows, key="id", direction=1):
        src = APP.read_text(encoding="utf-8")
        body = re.search(r"^  function candidateTable\(.*?^  }$", src, re.S | re.M).group(0)
        js = (STUBS.replace("SORT", json.dumps({"key": key, "dir": direction})) + body
              + f"\nprocess.stdout.write(candidateTable({json.dumps(rows)}));")
        html = subprocess.run(["node", "-"], input=js, capture_output=True, text=True,
                              encoding="utf-8", check=True).stdout
        return re.findall(r'<tr data-value="[^"]*" data-id="(\d+)"|(\[candidates_\w+\]|\[media_\w+\])(?=</td></tr>)', html)

    def _flat(self, *a, **k):
        return [i or g for i, g in self._order(*a, **k)]

    def test_marked_meters_first_then_media_then_silent(self):
        self.assertEqual(self._flat(ROWS), [
            "[candidates_mine_group]", "10000002", "10000004", "10000005",
            "[media_water]", "10000001", "[media_electricity]", "10000003",
            "[candidates_silent_group]", "10000006"])

    def test_sorting_by_a_column_keeps_the_block_on_top(self):
        self.assertEqual(self._flat(ROWS, "seen_60m", 1)[:4],
                         ["[candidates_mine_group]", "10000004", "10000002", "10000005"])

    def test_nothing_marked_looks_as_before(self):
        rows = [dict(r, esp_flagged="false") for r in ROWS]
        self.assertEqual(self._flat(rows), [
            "[media_water]", "10000001", "10000002", "[media_electricity]", "10000003", "10000004",
            "[candidates_silent_group]", "10000005", "10000006"])

    def test_only_marked_and_silent(self):
        self.assertEqual(self._flat([ROWS[4], ROWS[5]]),
                         ["[candidates_mine_group]", "10000005", "[candidates_silent_group]", "10000006"])


if __name__ == "__main__":
    unittest.main()
