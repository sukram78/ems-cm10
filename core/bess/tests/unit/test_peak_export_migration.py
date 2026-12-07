from unittest.mock import patch

from core.bess.settings_store import SettingsStore


def test_migration_removes_obsolete_selector_and_keeps_configured_numeric_limit():
    store = SettingsStore()
    mapping = {
        "growatt_export_limit_value": "number.custom_grid_limit_kw",
        "growatt_export_limit_mode": "select.growatt_limit_grid_export",
    }
    store.data = {
        "sensors": {
            "platform": "solax_modbus_growatt_min",
            "solax_modbus_growatt_min": mapping,
        }
    }
    with patch.object(store, "_write"):
        store._migrate_schema()
    assert mapping == {
        "growatt_export_limit_value": "number.custom_grid_limit_kw"
    }
