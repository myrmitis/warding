"""Read the agent CLI's own sign-in state without sending a prompt or reading credentials."""

from __future__ import annotations

import asyncio
import json
import shutil
import subprocess
from pathlib import Path

from warding.acp.types import ACP_BACKEND_CLAUDE, ACP_BACKEND_CODEX

_COMMANDS = {
    ACP_BACKEND_CLAUDE: ("claude", "auth", "status", "--json"),
    ACP_BACKEND_CODEX: ("codex", "login", "status"),
}


def _status(harness: str) -> bool | None:
    command = _COMMANDS.get(harness)
    if not command:
        return None
    binary = shutil.which(command[0])
    if not binary or not Path(binary).is_absolute():
        return None
    try:
        result = subprocess.run(
            [binary, *command[1:]],
            cwd=Path.home(),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=6,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if harness == ACP_BACKEND_CLAUDE:
        try:
            data = json.loads(result.stdout)
        except ValueError:
            return None
        logged_in = data.get("loggedIn") if isinstance(data, dict) else None
        if logged_in is False:
            return False
        return True if logged_in is True and result.returncode == 0 else None

    lines = (result.stdout + "\n" + result.stderr).lower().splitlines()
    if any(line.strip() == "not logged in" for line in lines):
        return False
    if result.returncode == 0 and any(line.startswith("logged in using ") for line in lines):
        return True
    return None


async def login_status(harness: str) -> bool | None:
    # Third-party ACP adapters and older CLIs may not implement these commands.
    # An inconclusive result must not be represented as a confirmed logout.
    return await asyncio.to_thread(_status, harness)
