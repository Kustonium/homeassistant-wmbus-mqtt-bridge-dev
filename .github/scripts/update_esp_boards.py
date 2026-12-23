#!/usr/bin/env python3
"""Build the ESP32 board list of the Board YAML tab from ESPHome's own catalog.

Source: esphome/device-builder (Apache-2.0), definitions/boards.index.json, at
the newest stable release. Kept from every board: id, name, chip variant and the
`board:` value; only chips with their own Wi-Fi that the generator has pin rules
for (ESP_TYPES in esp_yaml.py). Pins are not taken: the catalog does not know
where a radio is wired, and lists some pins the chip does not have.

    python3 .github/scripts/update_esp_boards.py [--tag X.Y.Z]

Prints "changed" or "unchanged". The file is one board per line, so the diff of
a bump PR reads as a list of added and removed boards. Run by esp-boards-bump.yml.
"""
import argparse
import json
import re
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "rootfs/usr/bin"))
from esp_yaml import BOARD_TOKEN_RE, ESP_TYPES  # noqa: E402

REPO = "esphome/device-builder"
INDEX = "esphome_device_builder/definitions/boards.index.json"
OUT = ROOT / "rootfs/usr/share/wmbus-webui/esp-boards"
MIN_BOARDS = 300  # fewer means the format changed, not that ESPHome lost boards


def get(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "wmbus-addon-board-list"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return resp.read()


def pick(index: dict) -> list[list[str]]:
    rows = {}
    for b in index["boards"]:
        esp = b.get("esphome") or {}
        variant = str(esp.get("variant") or "").lower()
        row = [str(b.get("id") or ""), " ".join(str(b.get("name") or "").split()),
               variant, str(esp.get("board") or "")]
        if esp.get("platform") != "esp32" or variant not in ESP_TYPES:
            continue
        # Text from another project that ends up in a page and in YAML.
        if not (BOARD_TOKEN_RE.match(row[0]) and BOARD_TOKEN_RE.match(row[3])
                and 0 < len(row[1]) <= 120 and re.fullmatch(r"[^\x00-\x1f<>`]+", row[1])):
            print(f"skipped: {row!r}", file=sys.stderr)
            continue
        rows[row[0]] = row
    return sorted(rows.values(), key=lambda r: (r[1].lower(), r[0]))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tag")
    tag = ap.parse_args().tag or json.loads(
        get(f"https://api.github.com/repos/{REPO}/releases/latest"))["tag_name"]
    if not re.fullmatch(r"[A-Za-z0-9._-]+", tag):
        sys.exit(f"ERROR: unexpected tag {tag!r}")
    base = f"https://raw.githubusercontent.com/{REPO}/{tag}"
    boards = pick(json.loads(get(f"{base}/{INDEX}")))
    if len(boards) < MIN_BOARDS:
        sys.exit(f"ERROR: only {len(boards)} boards - has the catalog format changed?")
    out = OUT / "boards.json"
    old = json.loads(out.read_text(encoding="utf-8"))["boards"] if out.exists() else []
    if boards == old:
        print("unchanged")
        return 0
    OUT.mkdir(parents=True, exist_ok=True)
    lines = ",\n".join(json.dumps(b, ensure_ascii=False) for b in boards)
    out.write_text(f'{{"source": "{REPO}", "tag": "{tag}", "boards": [\n{lines}\n]}}\n',
                   encoding="utf-8", newline="\n")
    (OUT / "LICENSE").write_bytes(get(f"{base}/LICENSE"))
    print("changed")
    print(f"{tag}: {len(old)} -> {len(boards)} boards", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
