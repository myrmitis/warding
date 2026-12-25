"""Start the disposable Playwright gateway with offline Codex and Claude transports."""

import os
import runpy
import sys
from pathlib import Path
from unittest.mock import patch

from warding.acp import client, runtimes
from warding.harness_router import cli_auth
from warding.kiro_prerequisite import FAKE_ACP_TEST_MODE_ENV
from warding.testing import fake_acp_backend


def _signed_in(harness: str, *, require_timely: bool = False) -> bool:
    home = Path(os.environ["WARDING_HOME"])
    if require_timely and (home / f"review-events.timeout-{harness}").exists():
        raise cli_auth.LoginCheckTimeout
    return not (home / f"review-events.logout-{harness}").exists()


if __name__ == "__main__":
    if "--test-mode" not in sys.argv or os.environ.get(FAKE_ACP_TEST_MODE_ENV) != "1":
        raise SystemExit("Only available inside the test harness")
    argv = [sys.executable, fake_acp_backend.__file__]
    with (
        patch.object(cli_auth, "login_status", side_effect=_signed_in),
        patch.object(client, "_claude_acp_argv_cache", argv),
        patch.object(runtimes, "resolve_spawn_argv", return_value=argv),
    ):
        runpy.run_module("warding", run_name="__main__")
