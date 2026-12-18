#!/usr/bin/env python3
"""Samson recorder: saves sound from the Samson Meteorite USB microphone.

A separate component. It does not import or change iot-node, and iot-node
never touches its files:

* iot-node records only from the AudioMoth; this records only from the Samson,
  so the two never fight over a microphone.
* Recordings go to their own folder (``output_dir``), outside iot-node's spool,
  so they are never uploaded to Drive, sent to Flask, or deleted by iot-node.
* It never deletes anything unless you turn on ``delete_after_upload``. When
  its storage cap or the card's free-space floor is reached, it stops saving
  until there is room again.
* It can copy its recordings to Google Drive with rclone, using the Drive
  sign-in the Pi already has, into a folder of their own.

Settings are in samson.ini next to this file. It is re-read before every
recording, so an edit takes effect within one segment, with no restart.

Commands::

    python3 samson_rec.py status          what it is doing now, and storage
    python3 samson_rec.py test [SECONDS]  record a short clip now (default 10 s)
    python3 samson_rec.py pause           stop saving until 'resume'
    python3 samson_rec.py resume          go back to following the schedule
    python3 samson_rec.py upload          copy recordings to Google Drive now
    python3 samson_rec.py devices         list the microphones the Pi can see
    python3 samson_rec.py run             the recording loop (the service runs this)

Needs only Python 3, ffmpeg and rclone (all already on the Pi).
"""

from __future__ import annotations

import argparse
import configparser
import json
import logging
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
DEFAULT_CONFIG = HERE / "samson.ini"
STATE_FILE = ".samson_state.json"  # inside output_dir; holds the pause switch

log = logging.getLogger("samson")


# --------------------------------------------------------------------------- config


@dataclass
class Settings:
    enabled: bool = True
    device: str = "Samson"
    sample_rate: int = 16000
    format: str = "flac"
    segment_minutes: float = 5.0
    hours: str = "1" * 24
    output_dir: Path = Path("/home/saba/SamsonRecordings")
    max_storage_gb: float = 10.0
    min_free_percent: float = 25.0
    upload_enabled: bool = False
    remote: str = "gdrive"
    remote_folder: str = "IoT/pi5-node-01-samson"
    upload_every_minutes: float = 60.0
    delete_after_upload: bool = False
    bwlimit: str = ""

    @property
    def extension(self) -> str:
        return "flac" if self.format == "flac" else "wav"


def _parse_hours(text: str) -> str:
    """24 characters of 1/0, one per hour from midnight, as in iot-node's config.ini."""
    cleaned = re.sub(r"[\s,]", "", text)
    if len(cleaned) != 24 or set(cleaned) - {"0", "1"}:
        raise ValueError(f"hours must be 24 characters of 1 and 0, got {text!r}")
    return cleaned


def load_settings(path: Path = DEFAULT_CONFIG) -> Settings:
    """Read samson.ini. A missing or bad value falls back to its default, with a warning."""
    s = Settings()
    parser = configparser.ConfigParser(inline_comment_prefixes=(";", "#"))
    if not parser.read(path):
        log.warning("no %s — using the defaults", path)
        return s

    def get(section: str, key: str) -> str | None:
        value = parser.get(section, key, fallback=None)
        return value.strip() if value is not None and value.strip() else None

    def number(section: str, key: str, cast, default, low, high):
        raw = get(section, key)
        if raw is None:
            return default
        try:
            value = cast(raw)
        except ValueError:
            log.warning("%s = %r is not a number — using %s", key, raw, default)
            return default
        if not low <= value <= high:
            log.warning("%s = %s is outside %s–%s — using %s", key, value, low, high, default)
            return default
        return value

    def yes(section: str, key: str, default: bool) -> bool:
        raw = get(section, key)
        return default if raw is None else raw.lower() in ("yes", "true", "on", "1")

    s.enabled = yes("recording", "enabled", s.enabled)
    s.device = get("recording", "device") or s.device
    s.sample_rate = number("recording", "sample_rate", int, s.sample_rate, 8000, 48000)
    fmt = (get("recording", "format") or s.format).lower()
    if fmt in ("flac", "wav"):
        s.format = fmt
    else:
        log.warning("format = %r — use flac or wav; using %s", fmt, s.format)
    s.segment_minutes = number("recording", "segment_minutes", float, s.segment_minutes, 1, 60)

    raw = get("schedule", "hours")
    if raw is not None:
        try:
            s.hours = _parse_hours(raw)
        except ValueError as exc:
            log.warning("%s — recording every hour", exc)

    raw = get("storage", "output_dir")
    if raw is not None:
        s.output_dir = Path(os.path.expanduser(raw))
    s.max_storage_gb = number("storage", "max_storage_gb", float, s.max_storage_gb, 0, 10000)
    s.min_free_percent = number(
        "storage", "min_free_percent", float, s.min_free_percent, 5, 95
    )

    s.upload_enabled = yes("upload", "enabled", s.upload_enabled)
    s.remote = (get("upload", "remote") or s.remote).rstrip(":")
    s.remote_folder = (get("upload", "folder") or s.remote_folder).strip("/")
    s.upload_every_minutes = number(
        "upload", "every_minutes", float, s.upload_every_minutes, 5, 1440
    )
    s.delete_after_upload = yes("upload", "delete_after_upload", s.delete_after_upload)
    s.bwlimit = get("upload", "bwlimit") or ""
    return s


# --------------------------------------------------------------------------- state


_state_lock = threading.Lock()


def read_state(output_dir: Path) -> dict:
    try:
        state = json.loads((output_dir / STATE_FILE).read_text())
        return state if isinstance(state, dict) else {}
    except (OSError, ValueError):
        return {}


def update_state(output_dir: Path, **fields) -> None:
    """Change some fields of the state file, keeping the others."""
    with _state_lock:
        output_dir.mkdir(parents=True, exist_ok=True)
        state = read_state(output_dir)
        state.update(fields)
        tmp = output_dir / (STATE_FILE + ".tmp")
        tmp.write_text(json.dumps(state, indent=1))
        tmp.replace(output_dir / STATE_FILE)


def is_paused(output_dir: Path) -> bool:
    return bool(read_state(output_dir).get("paused"))


def set_paused(output_dir: Path, paused: bool) -> None:
    update_state(
        output_dir, paused=paused, changed=datetime.now().isoformat(timespec="seconds")
    )


# --------------------------------------------------------------------------- device


@dataclass
class Device:
    card: int
    name: str

    @property
    def alsa(self) -> str:
        return f"hw:{self.card},0"


_CARD = re.compile(r"^card (\d+): (\S+) \[(.*?)\]")


def parse_devices(arecord_l: str) -> list[Device]:
    devices = []
    for line in arecord_l.splitlines():
        m = _CARD.match(line)
        if m:
            devices.append(Device(int(m.group(1)), f"{m.group(2)} [{m.group(3)}]"))
    return devices


def list_devices() -> list[Device]:
    try:
        out = subprocess.run(["arecord", "-l"], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return []
    return parse_devices(out.stdout)


def find_device(match: str, devices: list[Device] | None = None) -> Device | None:
    """The first capture card whose name contains ``match`` (case ignored)."""
    for device in list_devices() if devices is None else devices:
        if match.lower() in device.name.lower():
            return device
    return None


# --------------------------------------------------------------------------- storage


def folder_bytes(folder: Path) -> int:
    total = 0
    for path in folder.rglob("*"):
        try:
            if path.is_file():
                total += path.stat().st_size
        except OSError:
            pass
    return total


def free_percent(folder: Path) -> float:
    probe = folder if folder.exists() else folder.parent
    usage = shutil.disk_usage(probe)
    return usage.free / usage.total * 100


def why_not_recording(
    s: Settings,
    now: datetime,
    *,
    paused: bool,
    device: Device | None,
    used_bytes: int,
    free_pct: float,
) -> str | None:
    """The reason no recording should be made now, or None to record."""
    if not s.enabled:
        return "turned off in samson.ini (enabled = no)"
    if paused:
        return "paused (run 'resume' to continue)"
    if s.hours[now.hour] != "1":
        return f"hour {now:%H} is off in the schedule"
    if device is None:
        return f"no microphone matching {s.device!r} is plugged in"
    if s.max_storage_gb and used_bytes >= s.max_storage_gb * 1024**3:
        return f"storage cap reached ({used_bytes / 1024**3:.1f} of {s.max_storage_gb:g} GB)"
    if free_pct < s.min_free_percent:
        return f"card has only {free_pct:.0f}% free (floor {s.min_free_percent:g}%)"
    return None


def segment_seconds(s: Settings, now: datetime) -> int:
    """Record one segment, but stop at the end of the hour so the schedule is exact."""
    to_hour_end = (now.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)) - now
    return max(1, int(min(s.segment_minutes * 60, to_hour_end.total_seconds())))


def target_path(s: Settings, started: datetime, folder: Path | None = None) -> Path:
    folder = folder or s.output_dir / f"{started:%Y-%m-%d}"
    return folder / f"samson_{started:%Y%m%d_%H%M%S}.{s.extension}"


# --------------------------------------------------------------------------- recording


def ffmpeg_command(s: Settings, device: Device, seconds: int, out: Path) -> list[str]:
    # The Samson only offers stereo at 44.1 or 48 kHz; ffmpeg mixes to mono and
    # resamples to sample_rate with proper filtering.
    return [
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
        "-f", "alsa", "-channels", "2", "-sample_rate", "48000", "-i", device.alsa,
        "-t", str(seconds), "-ac", "1", "-ar", str(s.sample_rate),
        "-c:a", "flac" if s.format == "flac" else "pcm_s16le",
        "-f", s.extension, str(out),
    ]


_current: subprocess.Popen | None = None
_stopping = False


def record(s: Settings, device: Device, seconds: int, final: Path) -> Path | None:
    """Record to a .part file, then rename it, so a half-written file is never mistaken
    for a finished one. On a stop request the clip so far is kept."""
    global _current
    final.parent.mkdir(parents=True, exist_ok=True)
    partial = final.with_name(final.name + ".part")
    cmd = ffmpeg_command(s, device, seconds, partial)
    try:
        # Its own session, so a Ctrl-C or a service stop reaches only this script,
        # which then asks ffmpeg once to finish the file (two signals = file lost).
        _current = subprocess.Popen(
            cmd, stderr=subprocess.PIPE, text=True, start_new_session=True
        )
        _, err = _current.communicate(timeout=seconds + 60)
        code = _current.returncode
    except subprocess.TimeoutExpired:
        _current.kill()
        _current.communicate()
        code, err = -1, "ffmpeg did not finish in time"
    except OSError as exc:
        log.error("cannot start ffmpeg: %s", exc)
        return None
    finally:
        _current = None

    if partial.exists() and partial.stat().st_size > 1024:
        partial.rename(final)
        if code not in (0, 255) and not _stopping:  # 255 = ffmpeg stopped by a signal
            log.warning("ffmpeg ended early (%s): %s", code, (err or "").strip()[-300:])
        return final
    partial.unlink(missing_ok=True)
    log.error("recording failed (%s): %s", code, (err or "").strip()[-300:])
    return None


def _on_stop(signum, _frame):
    global _stopping
    _stopping = True
    if _current and _current.poll() is None:
        _current.send_signal(signal.SIGINT)  # ffmpeg finishes the file cleanly
    if _upload_proc and _upload_proc.poll() is None:
        _upload_proc.terminate()  # anything half-sent is sent again next time


def run(config: Path) -> None:
    signal.signal(signal.SIGTERM, _on_stop)
    signal.signal(signal.SIGINT, _on_stop)
    last_reason: str | None = "starting"
    log.info("Samson recorder started (settings: %s)", config)
    keep_leftovers(load_settings(config).output_dir)
    threading.Thread(target=upload_loop, args=(config,), daemon=True, name="upload").start()
    while not _stopping:
        s = load_settings(config)
        now = datetime.now()
        device = find_device(s.device)
        reason = why_not_recording(
            s, now,
            paused=is_paused(s.output_dir),
            device=device,
            used_bytes=folder_bytes(s.output_dir) if s.output_dir.exists() else 0,
            free_pct=free_percent(s.output_dir),
        )
        if reason:
            if reason != last_reason:
                log.info("not recording: %s", reason)
                last_reason = reason
            for _ in range(30):  # check again in 30 s, but stop promptly
                if _stopping:
                    break
                time.sleep(1)
            continue
        if last_reason:
            log.info("recording from %s, %d Hz %s, %g-minute segments",
                     device.name, s.sample_rate, s.format.upper(), s.segment_minutes)
            last_reason = None
        seconds = segment_seconds(s, now)
        saved = record(s, device, seconds, target_path(s, now))
        if saved:
            log.info("saved %s (%.1f MB)", saved.name, saved.stat().st_size / 1e6)
        elif not _stopping:
            time.sleep(10)  # e.g. the mic was unplugged mid-recording
    log.info("Samson recorder stopped")


# --------------------------------------------------------------------------- upload


def rclone_command(s: Settings) -> list[str]:
    """Mirror output_dir to Drive, one folder per day. 'copy' leaves the Pi's files;
    'move' deletes each one only after Drive has it and its size and checksum match.
    Files still being recorded (.part) and test clips are left out."""
    cmd = [
        "rclone", "move" if s.delete_after_upload else "copy",
        str(s.output_dir), f"{s.remote}:{s.remote_folder}",
        "--exclude", "*.part", "--exclude", STATE_FILE, "--exclude", STATE_FILE + ".tmp",
        "--exclude", "/tests/**",
        "--retries", "3", "--low-level-retries", "10",
        "--contimeout", "60s", "--timeout", "300s",
        "-v", "--stats", "0",
    ]
    if s.delete_after_upload:
        cmd += ["--min-age", "1m"]
    if s.bwlimit:
        cmd += ["--bwlimit", s.bwlimit]
    return cmd


def count_transferred(rclone_log: str) -> int:
    return sum(
        1 for line in rclone_log.splitlines()
        if re.search(r": (Copied|Moved)\b", line) and "INFO" in line
    )


_upload_proc: subprocess.Popen | None = None


def upload_once(s: Settings) -> tuple[bool, str]:
    """One pass. Returns (worked, a one-line summary), and records it in the state file."""
    global _upload_proc
    if not s.output_dir.exists():
        return True, "nothing to upload yet"
    started = datetime.now().isoformat(timespec="seconds")
    try:
        _upload_proc = subprocess.Popen(
            rclone_command(s), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
            start_new_session=True,
        )
        out, _ = _upload_proc.communicate(timeout=6 * 3600)
        code = _upload_proc.returncode
    except subprocess.TimeoutExpired:
        _upload_proc.kill()
        out, code = _upload_proc.communicate()[0] or "", -1
        out += "\nrclone took longer than 6 hours"
    except OSError as exc:
        out, code = f"cannot run rclone: {exc}", -1
    finally:
        _upload_proc = None

    n = count_transferred(out or "")
    where = f"{s.remote}:{s.remote_folder}"
    if code == 0:
        verb = "moved" if s.delete_after_upload else "copied"
        summary = f"{verb} {n} file(s) to {where}" if n else f"all files already on {where}"
        update_state(s.output_dir, upload_last_ok=started, upload_last_result=summary,
                     upload_last_error="")
        return True, summary
    errors = [ln for ln in (out or "").splitlines() if "ERROR" in ln or "Failed" in ln]
    detail = (errors[-1] if errors else (out or "").strip()[-200:]).strip()[-240:]
    summary = f"upload failed ({code}) after {n} file(s): {detail}"
    update_state(s.output_dir, upload_last_try=started, upload_last_error=summary)
    return False, summary


def upload_loop(config: Path) -> None:
    """Runs beside the recorder, so a slow upload never interrupts a recording."""
    next_due = time.monotonic() + 120  # first pass two minutes after start
    while not _stopping:
        time.sleep(5)
        if time.monotonic() < next_due:
            continue
        s = load_settings(config)
        next_due = time.monotonic() + s.upload_every_minutes * 60
        if not s.upload_enabled:
            continue
        ok, summary = upload_once(s)
        (log.info if ok else log.warning)("drive: %s", summary)


# --------------------------------------------------------------------------- commands


def _schedule_text(hours: str) -> str:
    on = [h for h in range(24) if hours[h] == "1"]
    if len(on) == 24:
        return "every hour"
    if not on:
        return "never"
    return ", ".join(f"{h:02d}" for h in on)


def cmd_status(config: Path) -> int:
    s = load_settings(config)
    now = datetime.now()
    device = find_device(s.device)
    used = folder_bytes(s.output_dir) if s.output_dir.exists() else 0
    free = free_percent(s.output_dir)
    reason = why_not_recording(
        s, now, paused=is_paused(s.output_dir), device=device, used_bytes=used, free_pct=free
    )
    files = recordings(s)
    per_hour = estimate_mb_per_hour(s)
    print(f"settings:   {config}")
    print(f"microphone: {device.name + ' (' + device.alsa + ')' if device else 'NOT FOUND'}")
    print(f"format:     {s.sample_rate} Hz mono {s.format.upper()}, "
          f"{s.segment_minutes:g}-minute files (about {per_hour:.0f} MB per hour)")
    print(f"schedule:   {_schedule_text(s.hours)}")
    service = service_state()
    print(f"service:    {service}")
    if reason is not None:
        print(f"now:        not recording: {reason}")
    elif service == "running":
        print("now:        RECORDING")
    else:
        print("now:        would record now, but the service is not running")
    cap = f" of {s.max_storage_gb:g} GB cap" if s.max_storage_gb else " (no cap)"
    print(f"storage:    {s.output_dir} — {len(files)} file(s), {used / 1024**3:.2f} GB{cap}")
    print(f"card:       {free:.0f}% free (stops below {s.min_free_percent:g}%)")
    if files:
        print(f"latest:     {files[-1].relative_to(s.output_dir)}")
    print(f"drive:      {drive_text(s)}")
    return 0


def recordings(s: Settings) -> list[Path]:
    """Every saved recording (not test clips), oldest first by its start time."""
    if not s.output_dir.exists():
        return []
    found = [
        p for p in s.output_dir.glob("*/samson_*")
        if p.parent.name != "tests" and not p.name.endswith(".part")
    ]
    return sorted(found, key=lambda p: p.name)


def drive_text(s: Settings) -> str:
    if not s.upload_enabled:
        return "off (recordings stay on the Pi only)"
    keep = "then deleted from the Pi" if s.delete_after_upload else "copies also kept on the Pi"
    text = f"every {s.upload_every_minutes:g} min to {s.remote}:{s.remote_folder} ({keep})"
    state = read_state(s.output_dir)
    if state.get("upload_last_ok"):
        result = state.get("upload_last_result", "")
        text += f"\n            last upload {state['upload_last_ok']}: {result}"
    if state.get("upload_last_error"):
        text += f"\n            PROBLEM: {state['upload_last_error']}"
    if not state.get("upload_last_ok") and not state.get("upload_last_error"):
        text += "\n            no upload yet"
    return text


def cmd_upload(config: Path) -> int:
    s = load_settings(config)
    print(f"uploading {s.output_dir} to {s.remote}:{s.remote_folder} ...")
    ok, summary = upload_once(s)
    print(summary)
    return 0 if ok else 1


def service_state() -> str:
    try:
        out = subprocess.run(["systemctl", "is-active", "samson-recorder"],
                             capture_output=True, text=True, timeout=5).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return "unknown"
    return "running" if out == "active" else f"not running ({out or 'not installed'})"


def estimate_mb_per_hour(s: Settings) -> float:
    """Rough size per hour. FLAC measured at about 60% of WAV on the Samson."""
    wav = s.sample_rate * 2 * 3600 / 1e6
    return wav * 0.6 if s.format == "flac" else wav


def cmd_test(config: Path, seconds: int) -> int:
    s = load_settings(config)
    device = find_device(s.device)
    if device is None:
        print(f"no microphone matching {s.device!r} — see 'devices'")
        return 1
    if is_recording_now(s):
        print("the service is recording from the Samson right now; pause it first")
        return 1
    out = target_path(s, datetime.now(), s.output_dir / "tests")
    print(f"recording {seconds} s from {device.name} ...")
    saved = record(s, device, seconds, out)
    if not saved:
        return 1
    print(f"saved {saved} ({saved.stat().st_size / 1e3:.0f} KB)")
    return 0


def is_recording_now(s: Settings) -> bool:
    """A .part file written to in the last minute means a recording is under way."""
    if not s.output_dir.exists():
        return False
    cutoff = time.time() - 60
    return any(p.stat().st_mtime > cutoff for p in s.output_dir.rglob("*.part"))


def keep_leftovers(folder: Path) -> None:
    """A .part file left by a power cut still holds sound: keep it, renamed."""
    if not folder.exists():
        return
    for partial in folder.rglob("*.part"):
        kept = partial.with_name(partial.name.removesuffix(".part") + ".incomplete")
        partial.rename(kept)
        log.warning("kept an unfinished recording as %s", kept.name)


def cmd_pause(config: Path, paused: bool) -> int:
    s = load_settings(config)
    set_paused(s.output_dir, paused)
    if paused:
        print("paused: no new recordings until 'resume'. The file being recorded now "
              "is finished first.")
    else:
        print(f"resumed: recording follows the schedule ({_schedule_text(s.hours)})")
    return 0


def cmd_devices() -> int:
    devices = list_devices()
    for d in devices:
        print(f"card {d.card} ({d.alsa}): {d.name}")
    if not devices:
        print("no capture devices found")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Save sound from the Samson microphone.")
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("run")
    sub.add_parser("status")
    test = sub.add_parser("test")
    test.add_argument("seconds", nargs="?", type=int, default=10)
    sub.add_parser("pause")
    sub.add_parser("resume")
    sub.add_parser("devices")
    sub.add_parser("upload")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(levelname)-7s %(message)s")
    if args.command == "run":
        run(args.config)
        return 0
    if args.command == "status":
        return cmd_status(args.config)
    if args.command == "test":
        return cmd_test(args.config, max(1, min(args.seconds, 600)))
    if args.command in ("pause", "resume"):
        return cmd_pause(args.config, args.command == "pause")
    if args.command == "upload":
        return cmd_upload(args.config)
    return cmd_devices()


if __name__ == "__main__":
    sys.exit(main())
