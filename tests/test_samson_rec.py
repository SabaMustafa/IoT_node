"""The separate Samson recorder (samson/samson_rec.py)."""

import importlib.util
import sys
from datetime import datetime
from pathlib import Path

import pytest

_PATH = Path(__file__).resolve().parents[1] / "samson" / "samson_rec.py"
_spec = importlib.util.spec_from_file_location("samson_rec", _PATH)
sr = importlib.util.module_from_spec(_spec)
sys.modules["samson_rec"] = sr  # dataclasses look their module up here
_spec.loader.exec_module(sr)

ARECORD_L = """**** List of CAPTURE Hardware Devices ****
card 2: Mic [Samson Meteorite Mic], device 0: USB Audio [USB Audio]
  Subdevices: 1/1
card 3: Microphone [384kHz AudioMoth USB Microphone], device 0: USB Audio [USB Audio]
  Subdevices: 1/1
"""

SAMSON = sr.Device(2, "Mic [Samson Meteorite Mic]")


def test_finds_the_samson_and_not_the_audiomoth():
    devices = sr.parse_devices(ARECORD_L)
    assert [d.card for d in devices] == [2, 3]
    assert sr.find_device("samson", devices) == SAMSON
    assert sr.find_device("Samson", devices).alsa == "hw:2,0"
    assert sr.find_device("Blue Yeti", devices) is None


def test_settings_file_is_read(tmp_path):
    ini = tmp_path / "samson.ini"
    ini.write_text(
        "[recording]\nenabled = no\nsample_rate = 22050 ; comment\nformat = WAV\n"
        "segment_minutes = 10\n[schedule]\nhours = 000000111111111111000000\n"
        f"[storage]\noutput_dir = {tmp_path}/rec\nmax_storage_gb = 2\nmin_free_percent = 30\n"
    )
    s = sr.load_settings(ini)
    assert s.enabled is False and s.sample_rate == 22050 and s.format == "wav"
    assert s.extension == "wav" and s.segment_minutes == 10
    assert s.hours[5] == "0" and s.hours[6] == "1"
    assert s.output_dir == tmp_path / "rec"
    assert s.max_storage_gb == 2 and s.min_free_percent == 30


def test_bad_values_fall_back_to_safe_defaults(tmp_path):
    ini = tmp_path / "samson.ini"
    ini.write_text(
        "[recording]\nsample_rate = loud\nformat = mp3\nsegment_minutes = 0\n"
        "[schedule]\nhours = 1101\n[storage]\nmin_free_percent = 1\n"
    )
    s = sr.load_settings(ini)
    assert (s.sample_rate, s.format, s.segment_minutes) == (16000, "flac", 5.0)
    assert s.hours == "1" * 24
    assert s.min_free_percent == 25.0  # never below the node's floor by mistake


def test_missing_settings_file_uses_defaults(tmp_path):
    assert sr.load_settings(tmp_path / "nope.ini") == sr.Settings()


def test_the_shipped_settings_file_is_valid():
    s = sr.load_settings(_PATH.parent / "samson.ini")
    assert s.enabled and s.device == "Samson" and s.format == "flac"
    assert s.min_free_percent > 15  # above iot-node's own floor


NOON = datetime(2026, 12, 18, 12, 0, 0)


def reason(s=None, **kw):
    args = dict(paused=False, device=SAMSON, used_bytes=0, free_pct=60.0)
    args.update(kw)
    return sr.why_not_recording(s or sr.Settings(), NOON, **args)


def test_records_when_everything_allows_it():
    assert reason() is None


@pytest.mark.parametrize(
    "settings, kw, expected",
    [
        (sr.Settings(enabled=False), {}, "turned off"),
        (None, {"paused": True}, "paused"),
        (sr.Settings(hours="1" * 12 + "0" * 12), {}, "hour 12 is off"),
        (None, {"device": None}, "no microphone"),
        (sr.Settings(max_storage_gb=1), {"used_bytes": 1024**3}, "storage cap"),
        (None, {"free_pct": 20.0}, "only 20% free"),
    ],
)
def test_reasons_not_to_record(settings, kw, expected):
    assert expected in reason(settings, **kw)


def test_no_cap_means_no_cap():
    assert reason(sr.Settings(max_storage_gb=0), used_bytes=500 * 1024**3) is None


def test_segments_stop_at_the_end_of_the_hour():
    s = sr.Settings(segment_minutes=5)
    assert sr.segment_seconds(s, datetime(2026, 12, 18, 12, 0, 0)) == 300
    assert sr.segment_seconds(s, datetime(2026, 12, 18, 12, 58, 0)) == 120


def test_file_names_and_folders():
    s = sr.Settings(output_dir=Path("/rec"))
    started = datetime(2026, 12, 18, 11, 5, 9)
    assert sr.target_path(s, started) == Path("/rec/2026-12-18/samson_20261218_110509.flac")
    assert sr.target_path(sr.Settings(format="wav"), started).suffix == ".wav"


def test_ffmpeg_mixes_to_mono_and_resamples():
    cmd = sr.ffmpeg_command(sr.Settings(), SAMSON, 300, Path("/x.part"))
    joined = " ".join(cmd)
    assert "-i hw:2,0" in joined and "-t 300" in joined
    assert "-ac 1" in joined and "-ar 16000" in joined
    assert "-c:a flac" in joined and "-f flac" in joined
    assert "pcm_s16le" in " ".join(sr.ffmpeg_command(sr.Settings(format="wav"), SAMSON, 1,
                                                       Path("/x")))


def test_pause_switch_survives_restarts(tmp_path):
    assert sr.is_paused(tmp_path) is False
    sr.set_paused(tmp_path, True)
    assert sr.is_paused(tmp_path) is True
    sr.set_paused(tmp_path, False)
    assert sr.is_paused(tmp_path) is False


def test_unfinished_recordings_are_kept(tmp_path):
    day = tmp_path / "2026-12-18"
    day.mkdir()
    (day / "samson_20261218_110000.flac.part").write_bytes(b"x" * 2048)
    sr.keep_leftovers(tmp_path)
    assert [p.name for p in day.iterdir()] == ["samson_20261218_110000.flac.incomplete"]


def test_storage_counts_every_file(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "a" / "one.flac").write_bytes(b"x" * 1000)
    (tmp_path / "two.flac").write_bytes(b"x" * 500)
    assert sr.folder_bytes(tmp_path) == 1500


# --------------------------------------------------------------------------- upload


def test_upload_settings_are_read(tmp_path):
    ini = tmp_path / "samson.ini"
    ini.write_text(
        "[upload]\nenabled = yes\nremote = gdrive:\nfolder = /IoT/samson/\n"
        "every_minutes = 30\ndelete_after_upload = yes\nbwlimit = 1M\n"
    )
    s = sr.load_settings(ini)
    assert s.upload_enabled and s.delete_after_upload
    assert (s.remote, s.remote_folder) == ("gdrive", "IoT/samson")
    assert s.upload_every_minutes == 30 and s.bwlimit == "1M"


def test_upload_is_off_without_an_upload_section(tmp_path):
    ini = tmp_path / "samson.ini"
    ini.write_text("[recording]\nenabled = yes\n")
    assert sr.load_settings(ini).upload_enabled is False


def test_shipped_settings_upload_but_keep_the_pi_copy():
    s = sr.load_settings(_PATH.parent / "samson.ini")
    assert s.upload_enabled and not s.delete_after_upload
    assert s.remote_folder == "IoT/pi5-node-01-samson"  # apart from the AudioMoth folder


def test_rclone_copies_and_leaves_out_unfinished_files_and_tests():
    cmd = sr.rclone_command(sr.Settings(output_dir=Path("/rec")))
    assert cmd[:4] == ["rclone", "copy", "/rec", "gdrive:IoT/pi5-node-01-samson"]
    joined = " ".join(cmd)
    assert "--exclude *.part" in joined and "--exclude /tests/**" in joined
    assert "--min-age" not in joined and "--bwlimit" not in joined


def test_rclone_moves_only_when_asked():
    cmd = sr.rclone_command(sr.Settings(delete_after_upload=True, bwlimit="1M"))
    assert cmd[1] == "move" and "--min-age" in cmd and "--bwlimit" in cmd


def test_counts_files_sent():
    log = (
        "2026/12/19 09:10:01 INFO  : 2026-12-19/samson_20261219_090000.flac: Copied (new)\n"
        "2026/12/19 09:10:02 INFO  : 2026-12-19/samson_20261219_090500.flac: Moved (server-side)\n"
        "2026/12/19 09:10:02 INFO  : There was nothing to transfer\n"
    )
    assert sr.count_transferred(log) == 2


def test_state_fields_are_kept_together(tmp_path):
    sr.set_paused(tmp_path, True)
    sr.update_state(tmp_path, upload_last_ok="2026-12-19T09:00:00")
    assert sr.is_paused(tmp_path) is True
    assert sr.read_state(tmp_path)["upload_last_ok"] == "2026-12-19T09:00:00"


def test_latest_recording_ignores_test_clips(tmp_path):
    for rel in ("2026-12-18/samson_20261218_172206.flac",
                "2026-12-19/samson_20261219_085500.flac",
                "2026-12-19/samson_20261219_090000.flac.part",
                "tests/samson_20261219_100000.flac"):
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_bytes(b"x")
    found = sr.recordings(sr.Settings(output_dir=tmp_path))
    assert [p.name for p in found] == ["samson_20261218_172206.flac",
                                       "samson_20261219_085500.flac"]
