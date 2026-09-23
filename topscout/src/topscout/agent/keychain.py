"""The ingest token lives in the macOS login keychain, never on disk (the kickoff's rule).

Stored as a generic password: service `topscout-agent`, account = the server's host.
`security` prompts for the value itself, so the token never appears in a shell
history or a process list. TOPSCOUT_AGENT_TOKEN overrides, for development only.
"""

from __future__ import annotations

import os
import subprocess
import sys

SERVICE = "topscout-agent"


def _security(*args: str, interactive: bool = False) -> subprocess.CompletedProcess:
    if sys.platform != "darwin":
        raise RuntimeError("the keychain is macOS-only; set TOPSCOUT_AGENT_TOKEN instead")
    return subprocess.run(
        ["/usr/bin/security", *args],
        capture_output=not interactive,
        text=True,
        check=False,
    )


def get(account: str) -> str | None:
    if token := os.environ.get("TOPSCOUT_AGENT_TOKEN"):
        return token
    if sys.platform != "darwin":
        return None
    res = _security("find-generic-password", "-s", SERVICE, "-a", account, "-w")
    return res.stdout.strip() or None if res.returncode == 0 else None


def set_interactive(account: str) -> bool:
    """`security` asks for the token twice (paste it); -U replaces an existing one."""
    label = f"TopScout agent ({account})"
    res = _security(
        "add-generic-password", "-U", "-s", SERVICE, "-a", account, "-l", label, "-w",
        interactive=True,
    )  # fmt: skip
    return res.returncode == 0


def delete(account: str) -> bool:
    return _security("delete-generic-password", "-s", SERVICE, "-a", account).returncode == 0
