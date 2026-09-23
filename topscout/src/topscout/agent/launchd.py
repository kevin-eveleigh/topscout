"""Wake the agent every 5 minutes with launchd (macOS); the schedule decides what, if
anything, is due, so most wake-ups fetch nothing. launchd runs a missed interval when
the Mac wakes, so a laptop that slept catches up on its own."""

from __future__ import annotations

import os
import plistlib
import shutil
import subprocess
import sys
from pathlib import Path

LABEL = "nl.keyup.topscout.agent"


def plist_path() -> Path:
    return Path.home() / "Library/LaunchAgents" / f"{LABEL}.plist"


def log_path() -> Path:
    return Path.home() / "Library/Logs/TopScout/agent.log"


def executable() -> str:
    found = shutil.which("topscout")
    if not found:
        raise SystemExit("`topscout` is not on PATH: install it with `uv tool install` first")
    return found


def plist(server: str, interval: int = 300) -> bytes:
    return plistlib.dumps(
        {
            "Label": LABEL,
            "ProgramArguments": [executable(), "agent", "run", "--server", server],
            "StartInterval": interval,
            "RunAtLoad": True,
            "ProcessType": "Background",
            "LowPriorityIO": True,
            "StandardOutPath": str(log_path()),
            "StandardErrorPath": str(log_path()),
            "EnvironmentVariables": {"PATH": "/usr/bin:/bin:/usr/sbin:/sbin"},
        }
    )


def _launchctl(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["/bin/launchctl", *args], capture_output=True, text=True, check=False)


def install(server: str, interval: int = 300) -> Path:
    if sys.platform != "darwin":
        raise SystemExit("launchd is macOS-only")
    path = plist_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    log_path().parent.mkdir(parents=True, exist_ok=True)
    domain = f"gui/{os.getuid()}"
    _launchctl("bootout", f"{domain}/{LABEL}")  # replace a previous install
    path.write_bytes(plist(server, interval))
    res = _launchctl("bootstrap", domain, str(path))
    if res.returncode != 0:
        raise SystemExit(f"launchctl bootstrap failed: {res.stderr.strip()}")
    return path


def uninstall() -> None:
    _launchctl("bootout", f"gui/{os.getuid()}/{LABEL}")
    plist_path().unlink(missing_ok=True)
