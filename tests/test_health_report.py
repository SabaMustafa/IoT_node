from __future__ import annotations

from iot_node.health_report import cpu_temp_c, disk_usage, parse_wireless, system_uptime_s
from iot_node.main import Node
from iot_node.state import Store

WIRELESS = """Inter-| sta-|   Quality        |   Discarded packets               | Missed | WE
 face | tus | link level noise |  nwid  crypt   frag  retry   misc | beacon | 22
 wlan0: 0000   42.  -68.  -256        0      0      0      2      0        0
"""


def test_wifi_quality_and_signal_are_read():
    assert parse_wireless(WIRELESS, "wlan0") == (60, -68)


def test_no_wifi_link_reads_as_unknown():
    assert parse_wireless(WIRELESS, "wlan1") == (None, None)


def test_machine_readers_tolerate_missing_files(tmp_path):
    assert cpu_temp_c(tmp_path / "nope") is None
    assert system_uptime_s(tmp_path / "nope") is None
    (tmp_path / "temp").write_text("51234\n")
    assert cpu_temp_c(tmp_path / "temp") == 51.2


def test_disk_usage_has_percent(tmp_path):
    disk = disk_usage(tmp_path)
    assert 0 <= disk["free_pct"] <= 100 and disk["total_gb"] > 0


def test_last_good_upload_outlives_housekeeping(cfg):
    wav = cfg.spool_dir / "audio" / "a.WAV"
    wav.write_bytes(b"x")
    with Store(cfg.state_db) as store:
        assert store.last_upload_ok() is None
        store.enqueue(wav, "audio", 1)
        store.mark_uploaded(wav, "IoT/a.WAV")
        store.forget(wav)  # what housekeeping does once the file is purged
        assert store.last_upload_ok() is not None


def test_last_upload_error_is_reported(cfg):
    wav = cfg.spool_dir / "audio" / "a.WAV"
    wav.write_bytes(b"x")
    with Store(cfg.state_db) as store:
        store.enqueue(wav, "audio", 1)
        store.mark_failed(wav, "couldn't fetch token: lookup oauth2.googleapis.com")
        assert "oauth2" in store.last_upload_error()


def test_node_health_report_has_every_section(cfg):
    cfg.flask.url = "http://pc:5000"
    cfg.upload.enabled = False
    node = Node(cfg)
    try:
        report = node.health_report()
    finally:
        node.close()
    for key in ("reported_at", "disk", "wifi", "drive", "laptop_queue", "sensors",
                "recordings_to_laptop", "software"):
        assert key in report, key
    assert report["drive"]["enabled"] is False
    assert report["recordings_to_laptop"] == "on"
