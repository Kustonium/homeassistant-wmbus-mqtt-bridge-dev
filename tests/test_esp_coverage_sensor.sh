#!/usr/bin/env bash
# Regression test: per-board meter coverage published as an HA sensor.
#
# The number this guards is the one the project actually reasons with - distinct
# meters heard per board. It used to exist only in a session-scoped TSV, so every
# add-on restart destroyed it while much less interesting frame counters kept
# permanent history. These assertions pin down the counting rule (DISTINCT per
# board, not row count) and the discovery contract HA needs for the value to
# reach long-term statistics.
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
STATUS_ESP_RX_RECEPTION_FILE="${TMP}/reception.tsv"

# Source the function under test. The path is given to shellcheck as well as
# to bash: with -x it follows the directive and can then see that the
# variables set above are consumed inside publish_esp_coverage, instead of
# reporting them as unused.
# shellcheck source=rootfs/usr/bin/bridge-lib/09-discovery.sh
source "${LIB}"

# ── fixture ─────────────────────────────────────────────────────────────────
# lilygo hears 3 distinct meters (one of them twice on different rows - the
# upsert can legitimately produce that after a boot change), heltec hears 2,
# and one meter is heard by nobody else. Distinct total across boards = 4.
cat > "${STATUS_ESP_RX_RECEPTION_FILE}" <<'EOF'
03528107	lilygo	100	200	10	wmbus/lilygo/rx
03534113	lilygo	100	200	20	wmbus/lilygo/rx
41551838	lilygo	100	200	5	wmbus/lilygo/rx
03528107	heltec	100	200	7	wmbus/heltec/rx
03534113	heltec	100	200	3	wmbus/heltec/rx
EOF

FAKE_NOW=1000000
ESP_COVERAGE_LAST_S=0
publish_esp_coverage || fail "publish_esp_coverage returned non-zero"

state_of() {
  awk -F '\t' -v t="wmbusmeters/bridge/coverage/$1/state" '$1==t {v=$2} END{print v}' "${PUBLISHED}"
}
attrs_of() {
  awk -F '\t' -v t="wmbusmeters/bridge/coverage/$1/attrs" '$1==t {v=$2} END{print v}' "${PUBLISHED}"
}

[[ "$(state_of lilygo)" == "3" ]] \
  || fail "lilygo should report 3 distinct meters, got '$(state_of lilygo)'"
[[ "$(state_of heltec)" == "2" ]] \
  || fail "heltec should report 2 distinct meters, got '$(state_of heltec)'"

# The denominator is every meter ANY board heard - that is what makes the
# percentage answer "how much of what is out there does this board get?".
total="$(attrs_of lilygo | jq -r '.meters_total_all_boards')"
[[ "${total}" == "3" ]] || fail "total distinct meters should be 3, got '${total}'"
pct="$(attrs_of lilygo | jq -r '.coverage_pct')"
[[ "${pct}" == "100" ]] || fail "lilygo covers all 3, expected 100, got '${pct}'"
pct="$(attrs_of heltec | jq -r '.coverage_pct')"
[[ "${pct}" == "66.6" ]] || fail "heltec covers 2 of 3, expected 66.6, got '${pct}'"

frames="$(attrs_of lilygo | jq -r '.frames')"
[[ "${frames}" == "35" ]] || fail "lilygo frames should sum to 35, got '${frames}'"

# state_class is the whole point: without it HA keeps no long-term statistics,
# and the number would again survive only until the next restart.
cfg="$(awk -F '\t' '$1=="homeassistant/sensor/wmbus_lilygo_meters_heard/config" {v=$2} END{print v}' "${PUBLISHED}")"
[[ -n "${cfg}" ]] || fail "no discovery config published for lilygo"
[[ "$(jq -r '.state_class' <<< "${cfg}")" == "measurement" ]] \
  || fail "discovery config must set state_class=measurement"
[[ "$(jq -r '.unique_id' <<< "${cfg}")" == "wmbus_lilygo_meters_heard" ]] \
  || fail "unexpected unique_id"

# object_id is what pins the entity_id. Without it HA composes one from the
# device name plus the entity name and yields
# sensor.wmbus_bridge_wmbus_<board>_meters_heard - "wmbus" twice. That shipped
# in 1.5.58 and could not be corrected in place afterwards, because HA never
# re-slugs an entity_id once the entity exists.
[[ "$(jq -r '.object_id' <<< "${cfg}")" == "wmbus_lilygo_meters_heard" ]] \
  || fail "object_id must pin entity_id to sensor.wmbus_<board>_meters_heard"
[[ "$(jq -r '.has_entity_name' <<< "${cfg}")" == "true" ]] \
  || fail "has_entity_name keeps the friendly name from doubling the device name"

# ── throttling ──────────────────────────────────────────────────────────────
# A second call in the same minute must publish nothing: the heartbeat ticker
# calls this every few seconds and the table is reread in full each time.
before="$(wc -l < "${PUBLISHED}")"
publish_esp_coverage || fail "second call returned non-zero"
[[ "$(wc -l < "${PUBLISHED}")" -eq "${before}" ]] \
  || fail "second call within the interval published anyway"

# After the interval with nothing changed it publishes nothing either: every
# publish is a broker connection of its own (mosquitto_pub), and two per board
# a minute were half of all the add-on's connections.
FAKE_NOW=$((1000000 + 61))
publish_esp_coverage || fail "third call returned non-zero"
[[ "$(wc -l < "${PUBLISHED}")" -eq "${before}" ]] \
  || fail "an unchanged count was published again after a minute"

# A new meter heard by heltec changes heltec's count and the total of all
# boards. Only heltec is resent: the total alone is not a trigger, or one new
# meter anywhere resent every board at once. lilygo's coverage_pct catches up
# at the refresh below. The discovery config stays cached.
printf '41551838\theltec\t100\t200\t4\twmbus/heltec/rx\n' >> "${STATUS_ESP_RX_RECEPTION_FILE}"
printf '90830781\theltec\t100\t200\t4\twmbus/heltec/rx\n' >> "${STATUS_ESP_RX_RECEPTION_FILE}"
FAKE_NOW=$((1000000 + 122))
publish_esp_coverage || fail "fourth call returned non-zero"
added=$(( $(wc -l < "${PUBLISHED}") - before ))
[[ "${added}" -eq 2 ]] \
  || fail "expected 2 new publishes after heltec changed (its state+attrs only), got ${added}"
[[ "$(state_of heltec)" == "4" ]] || fail "heltec should now report 4, got '$(state_of heltec)'"
[[ "$(attrs_of heltec | jq -r '.meters_total_all_boards')" == "4" ]] \
  || fail "heltec's attributes should carry the new total 4"
grep -c 'homeassistant/sensor/wmbus_lilygo_meters_heard/config' "${PUBLISHED}" | grep -qx 1 \
  || fail "discovery config was republished instead of being cached"

# Unchanged for ESP_COVERAGE_REFRESH_S: refreshed once.
before="$(wc -l < "${PUBLISHED}")"
FAKE_NOW=$((1000000 + 122 + ESP_COVERAGE_REFRESH_S))
publish_esp_coverage || fail "refresh call returned non-zero"
added=$(( $(wc -l < "${PUBLISHED}") - before ))
[[ "${added}" -eq 4 ]] || fail "expected the refresh to resend 4 publishes, got ${added}"
[[ "$(attrs_of lilygo | jq -r '.coverage_pct')" == "75" ]] \
  || fail "lilygo covers 3 of 4 after the refresh, expected 75, got '$(attrs_of lilygo | jq -r '.coverage_pct')'"

# ── hostile source name ─────────────────────────────────────────────────────
# The board name arrives from an MQTT topic segment, so a malicious publisher
# must not be able to steer our config topic somewhere else.
printf '03528107\t../evil\t100\t200\t1\twmbus/x/rx\n' >> "${STATUS_ESP_RX_RECEPTION_FILE}"
FAKE_NOW=$((1000000 + 2000))
publish_esp_coverage || fail "call with hostile source returned non-zero"
grep -q 'evil' "${PUBLISHED}" && fail "a source name with path characters reached a topic"

# ── a board removed in the Boards tab stays away until it is heard again ────
REMOVED_BOARDS_FILE="${TMP_REMOVED:-$(mktemp)}"
printf 'heltec\t5000\n' > "${REMOVED_BOARDS_FILE}"
before="$(grep -c heltec "${PUBLISHED}")"
FAKE_NOW=$((1000000 + 4000))
publish_esp_coverage || fail "call with a removed board returned non-zero"
[[ "$(grep -c heltec "${PUBLISHED}")" == "${before}" ]] || fail "a removed board was published again"
printf '90830782\theltec\t6000\t6000\t1\twmbus/heltec/rx\n' >> "${STATUS_ESP_RX_RECEPTION_FILE}"
FAKE_NOW=$((1000000 + 6000))
publish_esp_coverage || fail "call with a returned board returned non-zero"
[[ "$(grep -c 'sensor/wmbus_heltec_meters_heard/config' "${PUBLISHED}")" == "2" ]] \
  || fail "a board that came back must be announced again"
rm -f "${REMOVED_BOARDS_FILE}"

echo "PASS: per-board coverage sensor counts distinct meters, publishes on change or every ${ESP_COVERAGE_REFRESH_S} s, and validates source names"
