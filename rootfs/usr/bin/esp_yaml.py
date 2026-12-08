#!/usr/bin/env python3
"""Board YAML generator for the esphome-wmbus-bridge-rawonly component.

The add-on keeps no option list of its own. Everything offered here - boards,
allowed values, defaults - comes from the component's `examples/manifest.json`,
vendored under /usr/share/wmbus-webui/esp-component/ together with the release
tag it was taken from (`tag.txt`). The generated YAML pins the component to that
same tag, so the options offered and the component that compiles them always
come from one release. .github/workflows/esp-component-pin-bump.yml replaces
both files when the component publishes a new tag.

Generation edits the preset text line by line instead of parsing and dumping
YAML: a round trip through a YAML library would drop the comments, reorder keys
and break ESPHome tags such as !secret.

Nothing is written to disk and no secret value is ever filled in: Wi-Fi and MQTT
stay `!secret` references, listed in the response so the user knows which
entries their ESPHome secrets.yaml needs.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

COMPONENT_DIR = Path(os.environ.get(
    "WMBUS_ESP_COMPONENT_DIR", "/usr/share/wmbus-webui/esp-component"))

# Options the generator lets a user choose. Allowed values and defaults come
# from the manifest; this only says which options are worth a question.
OFFERED_OPTIONS = ("listen_mode", "diagnostic_mode", "log_language")

# diagnostic_mode accepts more than a beginner should see: `dev` is the bench
# instrument set, and medium/full/raw are legacy spellings the schema maps to
# normal/dev. Offered: whatever of these the manifest still allows.
DIAGNOSTIC_OFFERED = ("off", "low", "normal", "debug")

NAME_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,29}[a-z0-9])?$")
SECRET_RE = re.compile(r"!secret\s+([A-Za-z0-9_]+)")
TOP_KEY_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*):")

# Health entities every board should have, so a restart can be explained from
# Home Assistant: why it restarted, how long it had run, how much memory was
# left. ESPHome `debug` and `uptime` platforms.
HEALTH_TEXT_SENSOR = [
    "  - platform: debug",
    "    reset_reason:",
    '      name: "Reset reason"',
]
HEALTH_SENSOR_DEBUG = [
    "  - platform: debug",
    "    free:",
    '      name: "Heap free"',
    "    block:",
    '      name: "Heap max block"',
]
HEALTH_SENSOR_UPTIME = [
    "  - platform: uptime",
    '    name: "Uptime"',
]


class GeneratorError(ValueError):
    """A choice the manifest does not allow; the message is shown to the user."""


def _load(component_dir: Path | None = None) -> tuple[dict, str]:
    base = component_dir or COMPONENT_DIR
    manifest = json.loads((base / "manifest.json").read_text(encoding="utf-8"))
    tag = (base / "tag.txt").read_text(encoding="utf-8").strip()
    if manifest.get("format") != 1:
        raise GeneratorError(f"unsupported manifest format {manifest.get('format')!r}")
    return manifest, tag


def _options_by_name(manifest: dict) -> dict[str, dict]:
    return {o["name"]: o for o in manifest.get("options", [])}


def _offered_choices(option: dict) -> list:
    choices = list(option.get("choices") or [])
    if option["name"] == "diagnostic_mode":
        choices = [c for c in DIAGNOSTIC_OFFERED if c in choices]
    return choices


def _preset_label(preset: dict) -> str:
    """Folder name of the example, e.g. 'SX1262 · Heltec V4-R8'."""
    # examples/<CHIP>/<Board folder>/<file>; CC1101 has no board folder.
    parts = preset.get("path", "").split("/")
    board = parts[2] if len(parts) > 3 else ""
    radio = preset.get("radio_type") or ""
    if radio and board:
        return f"{radio} · {board}"
    return radio or board or preset.get("id", "")


def _preset_value(text: str, option: str):
    m = re.search(rf"^  {re.escape(option)}:\s*([^#\n]*?)\s*(?:#.*)?$", _block(text, "wmbus_radio"), re.M)
    return m.group(1).strip().strip("\"'") if m else None


def catalog(component_dir: Path | None = None) -> dict:
    """What the form needs: boards, the questions, their allowed values."""
    manifest, tag = _load(component_dir)
    options = _options_by_name(manifest)
    presets = []
    for p in manifest.get("presets", []):
        defaults = {}
        for name in OFFERED_OPTIONS:
            value = _preset_value(p["yaml"], name)
            if value is None:
                value = options.get(name, {}).get("default")
            defaults[name] = value
        devicename = re.search(r"^  devicename:\s*(\S+)", p["yaml"], re.M)
        friendly = re.search(r'^  friendly_name:\s*"?([^"\n]*)"?\s*$', p["yaml"], re.M)
        presets.append({
            "id": p["id"],
            "label": _preset_label(p),
            "radio_type": p.get("radio_type"),
            "variant": p.get("variant"),
            "path": p.get("path"),
            "devicename": devicename.group(1) if devicename else "",
            "friendly_name": friendly.group(1) if friendly else "",
            "defaults": defaults,
        })
    questions = {}
    for name in OFFERED_OPTIONS:
        if name in options:
            questions[name] = {
                "choices": _offered_choices(options[name]),
                "default": options[name].get("default"),
            }
    return {"ok": True, "tag": tag, "source": manifest.get("source"),
            "presets": presets, "options": questions}


# ── text editing helpers ────────────────────────────────────────────────────

def _block(text: str, key: str) -> str:
    """The lines of one top-level block, key line included."""
    lines = text.splitlines()
    start = _top_key_index(lines, key)
    if start is None:
        return ""
    end = _block_end(lines, start)
    return "\n".join(lines[start:end])


def _top_key_index(lines: list[str], key: str) -> int | None:
    for i, line in enumerate(lines):
        m = TOP_KEY_RE.match(line)
        if m and m.group(1) == key:
            return i
    return None


def _block_end(lines: list[str], start: int) -> int:
    """Index after the last line belonging to the block that starts at `start`."""
    end = start + 1
    last = start
    while end < len(lines):
        line = lines[end]
        if line and not line[0].isspace() and not line.startswith("#"):
            break
        if line.strip() and not line.lstrip().startswith("#"):
            last = end
        end += 1
    return last + 1


def _set_in_block(lines: list[str], block: str, key: str, value: str) -> None:
    start = _top_key_index(lines, block)
    if start is None:
        raise GeneratorError(f"the preset has no {block}: block")
    end = _block_end(lines, start)
    pattern = re.compile(rf"^  {re.escape(key)}:(\s*)([^#\n]*?)(\s*#.*)?$")
    for i in range(start + 1, end):
        m = pattern.match(lines[i])
        if m:
            lines[i] = f"  {key}: {value}{m.group(3) or ''}"
            return
    lines.insert(end, f"  {key}: {value}")


def _append_list_items(lines: list[str], block: str, items: list[str]) -> None:
    """Add list entries to a top-level list block, creating the block if needed."""
    start = _top_key_index(lines, block)
    if start is None:
        if lines and lines[-1].strip():
            lines.append("")
        lines.append(f"{block}:")
        lines.extend(items)
        return
    end = _block_end(lines, start)
    lines[end:end] = items


def _yaml_string(value: str) -> str:
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


# ── generation ──────────────────────────────────────────────────────────────

def generate(choices: dict, component_dir: Path | None = None) -> dict:
    manifest, tag = _load(component_dir)
    options = _options_by_name(manifest)
    preset_id = str(choices.get("preset") or "").strip()
    preset = next((p for p in manifest.get("presets", []) if p["id"] == preset_id), None)
    if preset is None:
        raise GeneratorError(f"unknown board preset {preset_id!r}")

    lines = preset["yaml"].splitlines()

    name = str(choices.get("devicename") or "").strip()
    if name:
        if not NAME_RE.match(name):
            raise GeneratorError(
                "device name: lowercase letters, digits and '-', 1-31 characters, "
                "not starting or ending with '-'")
        _set_in_block(lines, "substitutions", "devicename", name)
    friendly = str(choices.get("friendly_name") or "").strip()
    if friendly:
        if len(friendly) > 120 or any(c in friendly for c in "\r\n"):
            raise GeneratorError("friendly name: one line, at most 120 characters")
        _set_in_block(lines, "substitutions", "friendly_name", _yaml_string(friendly))

    for option in OFFERED_OPTIONS:
        if option not in choices or choices[option] in (None, ""):
            continue
        value = str(choices[option]).strip().lower()
        meta = options.get(option)
        if meta is None:
            raise GeneratorError(f"{option} is not an option of this component release")
        allowed = [str(c) for c in _offered_choices(meta)]
        if value not in allowed:
            raise GeneratorError(f"{option}: {value!r} is not one of {', '.join(allowed)}")
        _set_in_block(lines, "wmbus_radio", option, value)

    # Pin the component to the release the manifest came from.
    pinned = False
    for i, line in enumerate(lines):
        new = re.sub(r"(github://Kustonium/esphome-wmbus-bridge-rawonly)@[A-Za-z0-9._/-]+",
                     rf"\1@{tag}", line)
        if new != line:
            lines[i] = new
            pinned = True
    if not pinned:
        raise GeneratorError("the preset does not reference the component source")

    if choices.get("health", True) not in (False, "false", "0", 0, "off", "no"):
        text = "\n".join(lines)
        if _top_key_index(lines, "debug") is None:
            insert_at = _top_key_index(lines, "wmbus_radio")
            block = ["debug:", "  update_interval: 60s", ""]
            if insert_at is None:
                lines.extend([""] + block)
            else:
                lines[insert_at:insert_at] = block
        if "platform: debug" not in _block(text, "text_sensor"):
            _append_list_items(lines, "text_sensor", HEALTH_TEXT_SENSOR)
        sensor_items = []
        if "platform: debug" not in _block(text, "sensor"):
            sensor_items += HEALTH_SENSOR_DEBUG
        if "platform: uptime" not in _block(text, "sensor"):
            sensor_items += HEALTH_SENSOR_UPTIME
        if sensor_items:
            _append_list_items(lines, "sensor", sensor_items)

    header = [
        f"# Generated by the wMBus MQTT Bridge add-on from board preset {preset['path']}",
        f"# of esphome-wmbus-bridge-rawonly {tag}. Wi-Fi and MQTT come from your",
        "# ESPHome secrets.yaml (the !secret names are listed in the add-on).",
        "",
    ]
    text = "\n".join(header + lines).rstrip("\n") + "\n"
    # From the preset lines only: the header mentions "!secret" in prose.
    secrets = list(dict.fromkeys(
        m for line in lines if not line.lstrip().startswith("#")
        for m in SECRET_RE.findall(line)))
    devicename = re.search(r"^  devicename:\s*(\S+)", text, re.M)
    filename = f"{devicename.group(1) if devicename else preset_id}.yaml"
    return {"ok": True, "tag": tag, "yaml": text, "secrets": secrets,
            "filename": filename, "preset": preset_id}
