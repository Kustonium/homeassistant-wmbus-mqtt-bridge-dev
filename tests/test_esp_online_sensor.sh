#!/usr/bin/env bash
# Regression test: per-board "online" binary sensor from the /health pulse.
#
# A board that hung for a day left no trace in HA: its diagnostic sensors just
# kept their last value. These assertions pin down the rule (OFF after
# ESP_SILENT_S without a pulse), the discovery contract (connectivity,
# expire_after so a stopped add-on reads unavailable) and the publish budget
# (no resend while the state is unchanged, until the refresh interval).
set -euo pipefail

SCRIPT_PATH="${BASH_SOURCE[0]}"
SCRIPT_DIR="${SCRIPT_PATH%/*}"
[[ "${SCRIPT_DIR}" == "${SCRIPT_PATH}" ]] && SCRIPT_DIR="."
SCRIPT_DIR="$(cd "${SCRIPT_DIR}" && pwd)"
ROOT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
LIB="${ROOT_DIR}/rootfs/usr/bin/bridge-lib/09-discovery.sh"

fail() { echo "FAIL: $*" >&2; exit 1; }

command -v jq >/dev/null 2>&1 || { echo "SKIP: jq not available"; exit 0; }

TMP="$(mktemp -d)"
trap 'rm -rf "${TMP}"' EXIT

# ── stubs ───────────────────────────────────────────────────────────────────
PUBLISHED="${TMP}/published.txt"
: > "${PUBLISHED}"
mqtt_pub() { printf '%s\t%s\n' "$1" "$2" >> "${PUBLISHED}"; return 0; }
epoch_now() { echo "${FAKE_NOW:-1000000}"; }
log() { :; }
warn() { :; }

DISCOVERY_ENABLED=true
DISCOVERY_PREFIX="homeassistant"
DISCOVERY_RETAIN="true"
STATE_PREFIX="wmbusmeters"
STATUS_ESP_HEALTH_FILE="${TMP}/status_esp_health.json"

# shellcheck source=rootfs/usr/bin/bridge-lib/09-discovery.sh
source "${LIB}"

state_of() {
  awk -F '\t' -v t="wmbusmeters/bridge/online/$1/state" '$1==t {v=$2} END{print v}' "${PUBLISHED}"
}
count_state() {
  awk -F '\t' -v t="wmbusmeters/bridge/online/$1/state" '$1==t {n++} END{print n+0}' "${PUBLISHED}"
}

# ── fixture: lilygo pulsed 30 s ago, tbeam 25 h ago, a junk name is ignored ──
FAKE_NOW=1000000
cat > "${STATUS_ESP_HEALTH_FILE}" <<EOF
{"lilygo": {"_bridge_rx_epoch": $(( FAKE_NOW - 30 ))},
 "tbeam":  {"_bridge_rx_epoch": $(( FAKE_NOW - 90000 ))},
 "bad name": {"_bridge_rx_epoch": $(( FAKE_NOW - 30 ))}}
EOF
ESP_ONLINE_LAST_S=0
publish_esp_online || fail "publish_esp_online returned non-zero"

[[ "$(state_of lilygo)" == "ON" ]] || fail "lilygo pulsed 30 s ago, expected ON, got '$(state_of lilygo)'"
[[ "$(state_of tbeam)" == "OFF" ]] || fail "tbeam silent 25 h, expected OFF, got '$(state_of tbeam)'"
grep -q "bad name" "${PUBLISHED}" && fail "a board name with a space must not become a topic"

cfg="$(awk -F '\t' '$1=="homeassistant/binary_sensor/wmbus_tbeam_online/config" {print $2}' "${PUBLISHED}")"
[[ -n "${cfg}" ]] || fail "no discovery config for tbeam"
[[ "$(jq -r '.device_class' <<<"${cfg}")" == "connectivity" ]] || fail "device_class must be connectivity"
[[ "$(jq -r '.object_id' <<<"${cfg}")" == "wmbus_tbeam_online" ]] || fail "object_id must pin binary_sensor.wmbus_tbeam_online"
exp="$(jq -r '.expire_after' <<<"${cfg}")"
(( exp > ESP_COVERAGE_REFRESH_S )) || fail "expire_after ${exp} must outlast the refresh interval ${ESP_COVERAGE_REFRESH_S}"

# ── throttle: a second call within the interval publishes nothing ───────────
before="$(wc -l < "${PUBLISHED}")"
FAKE_NOW=$(( 1000000 + 10 ))
publish_esp_online
[[ "$(wc -l < "${PUBLISHED}")" == "${before}" ]] || fail "second call within the interval must not publish"

# ── unchanged state is not resent before the refresh interval ───────────────
FAKE_NOW=$(( 1000000 + 120 ))
cat > "${STATUS_ESP_HEALTH_FILE}" <<EOF
{"lilygo": {"_bridge_rx_epoch": $(( FAKE_NOW - 20 ))},
 "tbeam":  {"_bridge_rx_epoch": $(( 1000000 - 90000 ))}}
EOF
publish_esp_online
[[ "$(count_state lilygo)" == "1" ]] || fail "unchanged lilygo state must not be resent, sent $(count_state lilygo)x"

# ── a change goes out at once: tbeam comes back ─────────────────────────────
FAKE_NOW=$(( 1000000 + 240 ))
cat > "${STATUS_ESP_HEALTH_FILE}" <<EOF
{"lilygo": {"_bridge_rx_epoch": $(( FAKE_NOW - 20 ))},
 "tbeam":  {"_bridge_rx_epoch": $(( FAKE_NOW - 5 ))}}
EOF
publish_esp_online
[[ "$(state_of tbeam)" == "ON" ]] || fail "tbeam is back, expected ON, got '$(state_of tbeam)'"

# ── a board removed in the Boards tab: not announced until it pulses again ──
REMOVED_BOARDS_FILE="${TMP}/removed_boards.tsv"
printf 'tbeam\t%s\n' "$(( FAKE_NOW + 100 ))" > "${REMOVED_BOARDS_FILE}"
before="$(grep -c tbeam "${PUBLISHED}")"
FAKE_NOW=$(( FAKE_NOW + 2000 ))
publish_esp_online
[[ "$(grep -c tbeam "${PUBLISHED}")" == "${before}" ]] || fail "a removed board was published again"
[[ "$(state_of lilygo)" == "OFF" ]] || fail "other boards must still be published"

FAKE_NOW=$(( FAKE_NOW + 120 ))
printf '{"tbeam": {"_bridge_rx_epoch": %s}}' "$(( FAKE_NOW - 5 ))" > "${STATUS_ESP_HEALTH_FILE}"
publish_esp_online
[[ "$(grep -c 'binary_sensor/wmbus_tbeam_online/config' "${PUBLISHED}")" == "2" ]] \
  || fail "a board that came back must be announced again"
[[ "$(state_of tbeam)" == "ON" ]] || fail "a board that came back should be ON"

echo "OK: esp online sensor"
