"""Tests for HDD/SSD scan_workers configuration and persistence."""
from musiclib import scan_config


class _MemSettingsLib:
    def __init__(self, initial=None):
        self.data = dict(initial or {})

    def get_setting(self, key, default=None):
        return self.data.get(key, default)

    def set_setting(self, key, value):
        if value is None:
            self.data.pop(key, None)
        else:
            self.data[key] = value


def test_presets_cover_hdd_and_ssd():
    counts = [c for c, _, _ in scan_config.SCAN_WORKER_PRESETS]
    assert counts == [1, 2, 4, 6, 8]
    for _, title, desc in scan_config.SCAN_WORKER_PRESETS:
        assert title.strip()
        assert desc.strip()


def test_get_and_set_scan_workers():
    lib = _MemSettingsLib()
    assert scan_config.get_scan_workers(lib) == scan_config.DEFAULT_SCAN_WORKERS

    assert scan_config.set_scan_workers(lib, 2) == 2
    assert scan_config.get_scan_workers(lib) == 2

    # Clamps out-of-range values
    assert scan_config.set_scan_workers(lib, 0) == 1
    assert scan_config.set_scan_workers(lib, 99) == 8

    # Invalid stored value falls back cleanly
    lib.data[scan_config.SETTING_KEY] = "abc"
    assert scan_config.get_scan_workers(lib) == scan_config.DEFAULT_SCAN_WORKERS

    # Lib without get_setting falls back cleanly
    assert scan_config.get_scan_workers(object()) == scan_config.DEFAULT_SCAN_WORKERS
