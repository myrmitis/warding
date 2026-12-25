"""Read the agent CLI's own sign-in state without sending a prompt or reading credentials."""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from warding.acp.types import ACP_BACKEND_CLAUDE, ACP_BACKEND_CODEX
from warding.platform_compat import trusted_system_path
from warding.sandbox import run_limited, sandboxed_spawn_argv

_COMMANDS = {
    ACP_BACKEND_CLAUDE: ("claude", "auth", "status", "--json"),
    ACP_BACKEND_CODEX: ("codex", "login", "status"),
}


class LoginCheckTimeout(TimeoutError):
    """The harness login status command did not finish in time."""


def _status(harness: str) -> bool | None:
    command = _COMMANDS.get(harness)
    if not command:
        return None
    binary = shutil.which(command[0])
    if not binary or not Path(binary).is_absolute():
        return None
    # A CLI found on PATH is no more trusted here than in an agent session.
    cleanup = None
    try:
        raw = [binary, *command[1:]]
        # Keep system launchers ahead of project tools. The status process
        # needs the local account, not the gateway's environment or its keys.
        home_keys = ("HOME", "USER", "LOGNAME", "TMPDIR", "CODEX_HOME", "CLAUDE_CONFIG_DIR")
        base = {key: os.environ[key] for key in home_keys if key in os.environ}
        base["PATH"] = os.pathsep.join(
            (trusted_system_path() or os.defpath, os.environ.get("PATH", ""))
        )
        argv, env, cleanup = sandboxed_spawn_argv(
            raw, mode="strict", env=base, strip_python_env=True
        )
        # A scope alone is not a filesystem sandbox. Both the Linux launcher
        # and the macOS profile supply a cleanup path; never run a fallback.
        if not cleanup or argv == raw:
            return None
        with tempfile.TemporaryDirectory(prefix="warding-status-") as cwd:
            result = run_limited(
                argv,
                cwd=cwd,
                env=env,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                encoding="utf-8",
                errors="replace",
                timeout=6,
                check=False,
            )
    except subprocess.TimeoutExpired as exc:
        raise LoginCheckTimeout(f"{harness} login status timed out") from exc
    except (OSError, RuntimeError):
        return None
    finally:
        if cleanup:
            with contextlib.suppress(OSError):
                os.unlink(cleanup)
    if harness == ACP_BACKEND_CLAUDE:
        try:
            data = json.loads(result.stdout)
        except ValueError:
            return None
        logged_in = data.get("loggedIn") if isinstance(data, dict) else None
        if logged_in is False:
            # A login supplied only by environment is deliberately not forwarded.
            if any(
                os.environ.get(k)
                for k in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN")
            ):
                return None
            return False
        return True if logged_in is True and result.returncode == 0 else None

    lines = (result.stdout + "\n" + result.stderr).lower().splitlines()
    if any(line.strip() == "not logged in" for line in lines):
        return False
    if result.returncode == 0 and any(line.startswith("logged in using ") for line in lines):
        return True
    return None


async def login_status(harness: str, *, require_timely: bool = False) -> bool | None:
    # Third-party ACP adapters and older CLIs may not implement these commands.
    # An inconclusive result must not be represented as a confirmed logout.
    try:
        return await asyncio.to_thread(_status, harness)
    except LoginCheckTimeout:
        if require_timely:
            raise
        return None
