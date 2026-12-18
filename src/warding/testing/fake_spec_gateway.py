"""Start the disposable Playwright gateway with offline Codex and Claude transports."""

import os
import runpy
import sys
from unittest.mock import patch

from warding.acp import client, runtimes
from warding.kiro_prerequisite import FAKE_ACP_TEST_MODE_ENV
from warding.testing import fake_acp_backend

if __name__ == "__main__":
    if "--test-mode" not in sys.argv or os.environ.get(FAKE_ACP_TEST_MODE_ENV) != "1":
        raise SystemExit("Only available inside the test harness")
    argv = [sys.executable, fake_acp_backend.__file__]
    with (
        patch.object(client, "_claude_acp_argv_cache", argv),
        patch.object(runtimes, "resolve_spawn_argv", return_value=argv),
    ):
        runpy.run_module("warding", run_name="__main__")
