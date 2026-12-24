#!/usr/bin/env bash
# The static regression suite, in one place for both CI workflows: build.yaml
# runs it before building an image on main, static-tests.yml runs it on every
# pull request so a regression is caught before the merge. Add a test here and
# both pick it up.
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "${ROOT_DIR}"

bash tests/test_webui_js_undefined.sh
bash tests/test_driver_catalog_contract.sh
bash tests/test_discovery_publish_order.sh
bash tests/test_discovery_field_categories.sh
bash tests/test_issue_report_sources.sh
bash tests/test_wmbusmeters_log_stage.sh
bash tests/test_calculated_fields.sh
bash tests/test_esp_boot_dedup.sh
bash tests/test_esp_diag_retained.sh
bash tests/test_esp_coverage_sensor.sh
bash tests/test_esp_online_sensor.sh
bash tests/test_mbus_meter_files.sh
bash tests/test_perf_fork_budget.sh
bash tests/test_perf_write_budget.sh
bash tests/test_ledger_lock_interop.sh
bash tests/test_ledger_rssi.sh
bash tests/test_ledger_rx.sh
bash tests/test_ledger_tracker.sh
bash tests/test_ledger_raw.sh
bash tests/test_ledger_listen.sh
bash tests/test_ledger_zero.sh
bash tests/test_stop_signal.sh
bash tests/test_raw_source_latency.sh
bash tests/test_mbus_soft_reload.sh
bash tests/test_broker_sys_denied.sh
bash tests/test_publish_contract.sh
CONTRACT_TRANSPORT=publisher bash tests/test_publish_contract.sh
bash tests/test_mqtt_pub_fallback.sh
bash tests/test_candidate_values_kept.sh
python3 -m unittest tests/test_mbus_webui.py -v
python3 -m unittest tests/test_meter_rename.py -v
python3 -m unittest tests/test_module_meter_id.py -v
python3 -m unittest tests/test_bridge_ledger.py -v
python3 -m unittest tests/test_radio_env.py -v
python3 -m unittest tests/test_esp_yaml.py -v
python3 -m unittest tests/test_spectrum.py -v
python3 -m unittest tests/test_board_lights.py -v
python3 -m unittest tests/test_board_settings.py -v
python3 -m unittest tests/test_board_remove.py -v
python3 -m unittest tests/test_candidate_order.py -v
python3 -m unittest tests/test_mqtt_publisher.py -v
python3 -m unittest tests/test_publisher_books.py -v
python3 -m unittest tests/test_esp_books.py -v
python3 -m unittest tests/test_listen_book.py -v
python3 -m unittest tests/test_preview_oneshot.py -v
python3 -m unittest tests/test_mbus_consumer.py -v
python3 -m unittest tests/test_mbus_config.py -v
python3 -m unittest tests/test_decode_stage.py -v
python3 -m unittest tests/test_meter_files.py -v
python3 -m unittest tests/test_kpl_sanxing.py -v
python3 -m unittest tests/test_rx_history.py -v
python3 -m unittest tests/test_custom_drivers.py -v
python3 -m unittest tests/test_external_meters.py -v
python3 -m unittest tests/test_external_instance.py -v
python3 -m unittest tests/test_vendor_formats.py -v
python3 rootfs/usr/bin/vendor_formats.py check --formats-dir rootfs/usr/share/wmbus-bridge/formats
bash tests/test_vendor_stage_wiring.sh
python3 -m unittest tests/test_webui_vendor.py -v
python3 -m unittest tests/test_primary_value_hca.py -v
python3 -m unittest tests/test_webui_drivers.py -v
python3 -m unittest tests/test_webui_color_tokens.py -v
python3 -m unittest tests/test_ask_author_unknown_meter.py -v
python3 -m unittest tests/test_report_anonymize.py -v
python3 -m unittest tests/test_driver_mvts.py -v
python3 -m unittest tests/test_driver_fields_external.py -v
python3 -m unittest tests/test_log_export.py -v
