"""Only an explicitly disposable gateway may substitute the offline transports."""

import runpy
import sys
from unittest.mock import Mock

import pytest

from warding.acp import client, runtimes
from warding.kiro_prerequisite import FAKE_ACP_TEST_MODE_ENV
from warding.testing import fake_acp_backend, fake_spec_gateway


@pytest.mark.parametrize(("flag", "opt_in"), [(False, "1"), (True, "0"), (False, "0")])
def test_transport_substitution_requires_both_guards(monkeypatch, flag, opt_in):
    monkeypatch.setenv(FAKE_ACP_TEST_MODE_ENV, opt_in)
    monkeypatch.setattr(sys, "argv", ["gateway", "--test-mode" if flag else "--verbose"])
    launch = Mock()
    monkeypatch.setattr(runpy, "run_module", launch)

    with pytest.raises(SystemExit, match="Only available inside the test harness"):
        runpy.run_path(fake_spec_gateway.__file__, run_name="__main__")
    launch.assert_not_called()


def test_offline_gateway_restores_real_transports_on_exit(monkeypatch):
    monkeypatch.setenv(FAKE_ACP_TEST_MODE_ENV, "1")
    monkeypatch.setattr(sys, "argv", ["gateway", "--test-mode"])
    resolver = runtimes.resolve_spawn_argv
    cached = client._claude_acp_argv_cache
    launches = []

    def launch(module, run_name):
        launches.append((module, run_name))
        expected = [sys.executable, fake_acp_backend.__file__]
        assert client._claude_acp_argv_cache == expected
        assert runtimes.resolve_spawn_argv("codex") == expected

    monkeypatch.setattr(runpy, "run_module", launch)
    runpy.run_path(fake_spec_gateway.__file__, run_name="__main__")

    assert launches == [("warding", "__main__")]
    assert runtimes.resolve_spawn_argv is resolver
    assert client._claude_acp_argv_cache is cached
