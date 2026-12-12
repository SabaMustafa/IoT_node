"""System facts for the health report sent to the Flask server.

The node is meant to sit beside a hive with no screen attached, so the only
way to know it is in trouble is for it to say so. Every few minutes it sends a
short report (disk, Wi-Fi, temperature, how uploads are going) and the
dashboard turns that into warnings. The report is assembled in
``Node.health_report``; this module only reads the machine.

Every reader here returns None rather than raising: a report with one field
missing is still worth sending, and a Pi that is not a Pi (a laptop running
the tests) simply reports less.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from typing import Any

# /proc/net/wireless reports link quality out of 70 on the Pi's Wi-Fi driver.
_LINK_QUALITY_MAX = 70.0


def disk_usage(path: Path) -> dict[str, float] | None:
    try:
        usage = shutil.disk_usage(path)
    except OSError:
        return None
    return {
        "free_gb": round(usage.free / 1e9, 1),
        "total_gb": round(usage.total / 1e9, 1),
        "free_pct": round(usage.free / usage.total * 100, 1),
    }


def cpu_temp_c(path: Path = Path("/sys/class/thermal/thermal_zone0/temp")) -> float | None:
    try:
        return round(int(path.read_text().strip()) / 1000, 1)
    except (OSError, ValueError):
        return None


def system_uptime_s(path: Path = Path("/proc/uptime")) -> float | None:
    try:
        return round(float(path.read_text().split()[0]))
    except (OSError, ValueError, IndexError):
        return None


def parse_wireless(text: str, interface: str) -> tuple[int | None, int | None]:
    """Link quality (%) and signal (dBm) for one interface, from /proc/net/wireless."""
    for line in text.splitlines():
        name, _, rest = line.partition(":")
        if name.strip() != interface:
            continue
        fields = rest.split()
        try:
            link = float(fields[1].rstrip("."))
            level = float(fields[2].rstrip("."))
        except (IndexError, ValueError):
            return None, None
        quality = round(min(link / _LINK_QUALITY_MAX, 1.0) * 100)
        return quality, round(level)
    return None, None


def wifi_status(
    interface: str = "wlan0", wireless: Path = Path("/proc/net/wireless")
) -> dict[str, Any]:
    """Which network the Pi is on and how strong the signal is.

    An interface missing from /proc/net/wireless is not associated, which on
    a node with no cable means it has no network at all.
    """
    try:
        quality, signal = parse_wireless(wireless.read_text(), interface)
    except OSError:
        quality, signal = None, None
    ssid = None
    try:
        result = subprocess.run(
            ["iwgetid", "-r", interface], capture_output=True, text=True, timeout=3
        )
        ssid = result.stdout.strip() or None
    except (OSError, subprocess.SubprocessError):
        pass
    return {"ssid": ssid, "signal_dbm": signal, "quality_pct": quality}
