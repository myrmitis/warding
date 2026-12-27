"""E2E smoke tests using ``spawn_feature_gateway`` harness.

Phase 5 of the Warding Testing & Release Plan. These tests spawn a real
gateway subprocess, hit its HTTP endpoints with the token from the READY
line, and verify core functionality works end-to-end.

Gated behind ``WARDING_E2E=1`` because they spawn a real gateway process
(5-15s startup). CI runs them on a shared test fleet; local devs opt in.

Requires: ``warding.testing.harness`` and composable
CLI flags.
"""

from __future__ import annotations

import contextlib
import hashlib
import http.cookiejar
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import weakref
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from html.parser import HTMLParser
from pathlib import Path

import pytest

# Gate all tests behind WARDING_E2E so they don't slow down local pytest runs.
pytestmark = pytest.mark.skipif(
    not os.environ.get("WARDING_E2E"),
    reason="E2E smoke tests. Set WARDING_E2E=1 to run.",
)


@pytest.fixture(scope="module")
def gateway():
    """Spawn one gateway for all smoke tests (amortize 5-15s startup).

    No state cleanup between tests; each test must be tolerant of
    prior-test side effects, or use a fresh per-test gateway.
    """
    from warding.testing import fake_acp_backend
    from warding.testing.harness import spawn_feature_gateway

    previous = os.environ.get("WARDING_KIRO_BIN")
    os.environ["WARDING_KIRO_BIN"] = str(fake_acp_backend.__file__)
    try:
        with spawn_feature_gateway(fixture="minimal", approval="reads") as handle:
            yield handle
    finally:
        if previous is None:
            os.environ.pop("WARDING_KIRO_BIN", None)
        else:
            os.environ["WARDING_KIRO_BIN"] = previous


# A new gateway can reuse a previous gateway's ephemeral port. Each process
# gets its own session, which the cache can release with the process handle.
_openers: weakref.WeakKeyDictionary[subprocess.Popen[bytes], urllib.request.OpenerDirector] = (
    weakref.WeakKeyDictionary()
)


def _opener(gateway) -> urllib.request.OpenerDirector:
    """Return a cookie-jar opener primed with the durable session cookie.

    The harness hands us a one-time *link* token. Re-presenting it as a
    ``?token=`` query param on every request works for normal routes, but
    ``mixed_internal`` routes (/api/crons, /api/lessons, /api/chat/slots,
    /api/artifacts) validate the query token against the revoked-nonce
    denylist and 403 once the link nonce is revoked after first use. So mint
    the durable ``mc_token_<port>`` session cookie once via a normal-path GET
    (which carries the link token and Set-Cookies the session), then send
    that cookie on every later request with no ``?token=`` -- the minted
    session token has a fresh, non-revoked nonce so mixed_internal writes
    pass.
    """
    opener = _openers.get(gateway.proc)
    if opener is None:
        jar = http.cookiejar.CookieJar()
        opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
        prime = urllib.request.Request(
            f"http://localhost:{gateway.port}/api/status?token={gateway.token}"
        )
        try:
            with opener.open(prime, timeout=10):
                pass
        except urllib.error.HTTPError as exc:
            exc.close()
            # Setup failures must not look like responses from the route under test.
            raise AssertionError(f"Gateway session setup failed (HTTP {exc.code})") from None
        _openers[gateway.proc] = opener
    return opener


def test_smoke_sessions_are_scoped_to_each_gateway_process(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import MagicMock, Mock

    def handle():
        return SimpleNamespace(proc=Mock(), port=43123, token="fixture")

    first, second = handle(), handle()
    a, b = MagicMock(), MagicMock()
    monkeypatch.setattr(urllib.request, "build_opener", Mock(side_effect=[a, b]))
    assert _opener(first) is a
    assert _opener(first) is a
    assert _opener(second) is b
    assert _opener(second) is b
    a.open.assert_called_once()
    b.open.assert_called_once()


def test_smoke_session_setup_failure_is_distinct_from_route_denial(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import Mock

    handle = SimpleNamespace(proc=Mock(), port=43123, token="fixture")
    opener = Mock()
    opener.open.side_effect = urllib.error.HTTPError("fixture", 403, "denied", {}, None)
    monkeypatch.setattr(urllib.request, "build_opener", Mock(return_value=opener))
    with pytest.raises(AssertionError) as error:
        _api_call(handle, "POST", "/api/skills/-/discover/install", {})
    assert str(error.value) == "Gateway session setup failed (HTTP 403)"
    assert handle.proc not in _openers
    opener.open.assert_called_once()


def _api_get(gateway, path: str) -> dict:
    """GET an API endpoint via the session cookie, return parsed JSON."""
    req = urllib.request.Request(f"http://localhost:{gateway.port}{path}")
    with _opener(gateway).open(req, timeout=10) as resp:
        return json.loads(resp.read())


def _api_post(gateway, path: str, body: dict) -> dict:
    """POST to an API endpoint via the session cookie, return parsed JSON."""
    data = json.dumps(body).encode()
    req = urllib.request.Request(f"http://localhost:{gateway.port}{path}", data=data, method="POST")
    req.add_header("Content-Type", "application/json")
    with _opener(gateway).open(req, timeout=30) as resp:
        return json.loads(resp.read())


# --- Smoke tests ---


def test_gateway_without_writable_kiro_staging(tmp_path, monkeypatch):
    """A private auth directory is optional for the rest of the gateway."""
    from warding.testing import fake_acp_backend
    from warding.testing.harness import spawn_feature_gateway

    home = tmp_path / "user"
    home.mkdir()
    # Even a root CI worker cannot create a directory below a regular file.
    sentinel = home / ".kiro"
    sentinel.write_text("not writable as a directory", encoding="utf-8")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("WARDING_WORKSPACE", str(tmp_path / "workspace"))
    monkeypatch.setenv("WARDING_KIRO_BIN", str(fake_acp_backend.__file__))
    with spawn_feature_gateway(fixture="minimal", approval="reads") as handle:
        assert "version" in _api_get(handle, "/api/status")
    assert sentinel.read_text(encoding="utf-8") == "not writable as a directory"


def _cli_env(tmp_path: Path) -> dict[str, str]:
    home = tmp_path / "data"
    return {
        **os.environ,
        "HOME": str(tmp_path),
        "USERPROFILE": str(tmp_path),
        "WARDING_HOME": str(home),
        "KIRO_HOME": str(home / "kiro"),
        "WARDING_WORKSPACE": str(tmp_path / "workspace"),
        "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src"),
        "WARDING_SKIP_MODEL_DOWNLOAD": "1",
    }


def test_signed_out_harness_is_not_an_automatic_pick(tmp_path):
    env = _cli_env(tmp_path)
    home = Path(env["WARDING_HOME"])
    (home / "routing").mkdir(parents=True)
    # Status checks availability, never executes the adapters or needs an account.
    for name in ("claude", "codex", "npx"):
        shutil.copy2(sys.executable, tmp_path / (name + (".exe" if os.name == "nt" else "")))
    env["PATH"] = str(tmp_path)
    lanes = [{"id": name, "harness": name} for name in ("claude", "codex")]
    (home / "routing.json").write_text(json.dumps({"lanes": lanes}), encoding="utf-8")
    (home / "routing" / "harnesses.json").write_text(
        json.dumps({"claude": {"status": "needs_login", "checked_at": 1}}), encoding="utf-8"
    )
    result = subprocess.run(
        [sys.executable, "-m", "warding", "route", "status", "--json"],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        encoding="utf-8",
        timeout=30,
        check=True,
    )
    status = json.loads(result.stdout)
    assert all(row["installed"] for row in status["lanes"])
    assert {row["id"] for row in status["lanes"] if row["needs_login"]} == {"claude"}
    assert set(status["preview"].values()) == {"codex"}


def test_config_set_validates_before_replacing_either_file(tmp_path):
    env = _cli_env(tmp_path)
    home = Path(env["WARDING_HOME"])

    def write(*args):
        return subprocess.run(
            [sys.executable, "-m", "warding", "config", "set", *args],
            cwd=tmp_path,
            env=env,
            capture_output=True,
            encoding="utf-8",
            timeout=30,
        )

    base = home / "config.json"
    overlay = home / "config.local.json"
    bulk = tmp_path / "changes.json"
    assert write("session.timeout_secs", "45").returncode == 0
    assert write("--local", "dashboard.theme_mode", "light").returncode == 0
    assert json.loads(base.read_bytes())["session"]["timeout_secs"] == 45
    assert json.loads(overlay.read_bytes())["dashboard"]["theme_mode"] == "light"
    before = base.read_bytes(), overlay.read_bytes()
    bulk.write_text('{"session":{"timeout_secs":"banana"}}', encoding="utf-8")
    for args in (
        ("session.timeout_secs", "banana"),
        ("instances.tunnel_base_port", "65536"),
        ("--local", "dashboard.theme_mode", "neon"),
        ("--file", str(bulk)),
        ("--local", "--file", str(bulk)),
    ):
        result = write(*args)
        assert result.returncode != 0, result.stdout
        assert "Invalid config" in result.stderr, result.stderr
        assert (base.read_bytes(), overlay.read_bytes()) == before
    bulk.write_text('{"dashboard":{"theme_mode":"dark"}}', encoding="utf-8")
    assert write("--local", "--file", str(bulk)).returncode == 0
    assert json.loads(overlay.read_bytes())["dashboard"]["theme_mode"] == "dark"
    assert base.read_bytes() == before[0]


def test_health_check(gateway):
    """Gateway responds to /api/status with uptime and version."""
    data = _api_get(gateway, "/api/status")
    assert "uptime" in data
    assert "version" in data


def test_sessions_list(gateway):
    """Gateway lists sessions (minimal fixture ships one starter session)."""
    data = _api_get(gateway, "/api/sessions")
    assert "sessions" in data
    # minimal fixture ships dashboard_starter.jsonl
    assert data["total"] >= 1


def test_create_chat_slot(gateway):
    """Can create a new chat slot via the API."""
    data = _api_post(gateway, "/api/chat/slots", {})
    assert "key" in data
    slot_key = data["key"]
    assert slot_key  # non-empty string


def test_cron_list_fixture_crons(gateway):
    """Cron list returns the fixture's crons (minimal has 2: active + paused)."""
    data = _api_get(gateway, "/api/crons")
    assert "jobs" in data
    # minimal fixture ships 2 crons
    assert len(data["jobs"]) >= 2


def test_memory_workspace_exists(gateway):
    """Memory workspace directory exists in the seeded home."""
    workspace_dir = gateway.home / "workspace" / "memory"
    assert workspace_dir.is_dir()
    assert (workspace_dir / "preferences.md").is_file()


# --- Public files of the dashboard shell ---


def _get_raw(
    url: str, opener: urllib.request.OpenerDirector | None = None
) -> tuple[int, str, bytes]:
    """GET *url*, and return its status, media type and body.

    The media type is the Content-Type without parameters. With no *opener*,
    the request carries no token and no cookie. An error status is returned,
    not raised.
    """
    req = urllib.request.Request(url)
    try:
        with (opener or urllib.request.build_opener()).open(req, timeout=10) as resp:
            ctype, body, status = resp.headers.get("Content-Type", ""), resp.read(), resp.status
    except urllib.error.HTTPError as exc:
        ctype, body, status = exc.headers.get("Content-Type", ""), exc.read(), exc.code
    return status, ctype.split(";")[0].strip(), body


class _ShellRefs(HTMLParser):
    """Collect the icon links and module scripts that a shell document names.

    The parser reads attributes by name, so their order and quoting do not
    matter.
    """

    def __init__(self) -> None:
        super().__init__()
        self.icons: list[dict[str, str]] = []
        self.module_scripts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr = {name: value or "" for name, value in attrs}
        if tag == "link" and "icon" in attr.get("rel", "").lower().split():
            self.icons.append(attr)
        elif tag == "script" and attr.get("type", "").lower() == "module" and attr.get("src"):
            self.module_scripts.append(attr["src"])


def _built_file(dist: Path, url: str) -> bytes:
    """Return the bytes of the build file that the root-relative *url* names."""
    parts = urllib.parse.urlsplit(url)
    assert not parts.scheme and not parts.netloc, f"{url!r} is not a root-relative URL"
    assert parts.path.startswith("/"), f"{url!r} is not a root-relative URL"
    return (dist / parts.path.lstrip("/")).read_bytes()


def test_shell_declared_favicon_is_the_built_svg(gateway):
    """The icon that the served shell declares comes back as the built SVG file.

    A browser can fetch the icon before it has a session, so the test asks once
    with no token and once with the session cookie. The test also checks the
    paths around the icon. An ordinary SPA navigation still gets the shell. The
    PNG icon, the manifest and the entry script keep their own files. A data
    route without a token is still denied.
    """
    import warding

    dist = Path(warding.__file__).resolve().parent / "static" / "dist"
    if not (dist / "index.html").is_file():
        # The CI gate stages the build first and sets WARDING_E2E_REQUIRE, so
        # there a missing build fails. A local run without a build skips.
        msg = f"no built dashboard at {dist}: build website/ and copy its dist/ there"
        if os.environ.get("WARDING_E2E_REQUIRE"):
            pytest.fail(msg)
        pytest.skip(msg)

    base = f"http://localhost:{gateway.port}"
    status, ctype, body = _get_raw(f"{base}/")
    assert (status, ctype) == (200, "text/html")
    shell = body.decode("utf-8")
    refs = _ShellRefs()
    refs.feed(shell)
    refs.close()
    svg_icons = [
        i.get("href", "") for i in refs.icons if i.get("type", "").lower() == "image/svg+xml"
    ]
    assert svg_icons, "the served shell declares no SVG icon"
    entry_scripts = [src for src in refs.module_scripts if src.startswith("/assets/")]
    assert entry_scripts, "the served shell names no entry script"
    openers = (("no token", None), ("session cookie", _opener(gateway)))

    for href in svg_icons:
        built = _built_file(dist, href)
        assert b"<svg" in built, f"the build's {href} has no <svg> element"
        for label, opener in openers:
            status, ctype, body = _get_raw(base + href, opener)
            got = f"{href} with {label}: {status} {ctype}"
            assert (status, ctype) == (200, "image/svg+xml"), got
            assert body == built, f"{href} with {label} is not the built file"

    for label, opener in openers:
        status, ctype, body = _get_raw(f"{base}/chat", opener)
        assert (status, ctype) == (200, "text/html"), f"/chat with {label}: {status} {ctype}"
        assert body.decode("utf-8") == shell, f"/chat with {label} is not the shell"

    for path in ("/manifest.json", *entry_scripts):
        status, ctype, body = _get_raw(base + path)
        assert status == 200 and ctype != "text/html", f"{path}: {status} {ctype}"
        assert body == _built_file(dist, path), f"{path} is not the built file"
    status, ctype, body = _get_raw(f"{base}/logo.png")
    assert (status, ctype) == (200, "image/png"), f"/logo.png: {status} {ctype}"
    assert body.startswith(b"\x89PNG\r\n\x1a\n"), "/logo.png is not a PNG file"

    status, ctype, _ = _get_raw(f"{base}/api/status")
    assert (status, ctype) == (403, "application/json"), f"/api/status: {status} {ctype}"


# --- API round-trip tests ---


def _api_delete(gateway, path: str) -> dict:
    """DELETE an API endpoint via the session cookie, return parsed JSON."""
    req = urllib.request.Request(f"http://localhost:{gateway.port}{path}", method="DELETE")
    with _opener(gateway).open(req, timeout=10) as resp:
        return json.loads(resp.read())


def _api_post_with_session(
    gateway, path: str, body: dict, session_key: str = "dashboard:ui"
) -> dict:
    """POST via the session cookie + X-Session-Key header."""
    data = json.dumps(body).encode()
    req = urllib.request.Request(f"http://localhost:{gateway.port}{path}", data=data, method="POST")
    req.add_header("Content-Type", "application/json")
    req.add_header("X-Session-Key", session_key)
    with _opener(gateway).open(req, timeout=30) as resp:
        return json.loads(resp.read())


def test_cron_create_and_delete(gateway):
    """Can create a cron job via API and then delete it."""
    body = {"name": "e2e-test-cron", "every": 3600, "message": "hello from e2e"}
    data = _api_post(gateway, "/api/crons", body)
    assert "id" in data
    job_id = data["id"]
    assert job_id

    try:
        # Verify it appears in the list
        crons = _api_get(gateway, "/api/crons")
        assert any(j["id"] == job_id for j in crons["jobs"])
    finally:
        _api_delete(gateway, f"/api/crons/{job_id}")


def test_lessons_create_and_list(gateway):
    """Can create a lesson and see it in the list."""
    body = {"rule": "e2e test lesson", "category": "knowledge"}
    _api_post_with_session(gateway, "/api/lessons", body)

    data = _api_get(gateway, "/api/lessons")
    assert "lessons" in data
    assert any("e2e test lesson" in str(lesson) for lesson in data["lessons"])


def test_chat_slot_lifecycle(gateway):
    """Create a slot, get its detail, then delete it."""
    # Create
    create_data = _api_post(gateway, "/api/chat/slots", {})
    slot_key = create_data["key"]
    assert slot_key

    try:
        # Detail
        detail = _api_get(gateway, f"/api/chat/slots/{slot_key}")
        assert detail["key"] == slot_key
        assert "messages" in detail
    finally:
        _api_delete(gateway, f"/api/chat/slots/{slot_key}")


def test_session_detail(gateway):
    """Can fetch detail for the fixture-seeded session (returns message list).

    The minimal fixture ships ``dashboard_starter.jsonl`` -- assert against
    that known session rather than depending on ambient state.
    """
    sessions = _api_get(gateway, "/api/sessions")
    assert sessions["total"] >= 1, "minimal fixture must seed at least one session"
    # Use the fixture-seeded session (known precondition)
    first_key = sessions["sessions"][0]["key"]

    detail = _api_get(gateway, f"/api/sessions/{first_key}")
    assert isinstance(detail, list)


def test_session_search(gateway):
    """Session search endpoint returns results without errors."""
    data = _api_get(gateway, "/api/sessions/search?q=test")
    assert "sessions" in data


# --- Send -> assert (fake ACP backend) ---------------------------------------
#
# The control-plane tests above never exercise a model turn. This section
# stands up a *fake* ACP backend and drives a real chat turn end-to-end
# (gateway HTTP -> chat runner -> subprocess spawn -> ACP handshake -> streamed
# agent_message_chunk -> assembled assistant reply), fully offline.
#
# Seam: the gateway's provider already defaults to ``acp`` (the minimal fixture
# omits ``agent.provider``), so pointing ``WARDING_KIRO_BIN`` at the fake makes
# a turn spawn the fake instead of a real ``kiro-cli`` -- no new provider enum,
# no config-key override, nothing remotely selectable.


@pytest.fixture()
def acp_gateway(monkeypatch):
    """Gateway whose ``kiro-cli`` is the offline fake ACP backend.

    Function-scoped (separate from the module ``gateway``): only these tests
    want the fake wired in, and it must not leak ``WARDING_KIRO_BIN`` into the
    control-plane gateway. ``monkeypatch`` restores the env on teardown.
    """
    from warding.testing import fake_acp_backend
    from warding.testing.harness import spawn_feature_gateway

    # Execute the packaged fake itself so readiness probes and ACP turns use
    # the same deterministic backend rather than a test-only copy.
    monkeypatch.setenv("WARDING_KIRO_BIN", str(fake_acp_backend.__file__))

    with spawn_feature_gateway(fixture="minimal", approval="reads") as handle:
        # The WARDING_KIRO_BIN seam only fires when the provider resolves to
        # ``acp`` (the minimal fixture omits ``agent.provider``, which defaults
        # to acp). Fail fast with a clear message if that assumption ever
        # breaks, rather than surfacing it 60s later as a "no reply" timeout.
        cfg = handle.home / "config.json"
        if cfg.is_file():
            provider = (
                json.loads(cfg.read_text(encoding="utf-8")).get("agent", {}).get("provider", "acp")
            )
            assert provider == "acp", (
                "acp_gateway needs provider=acp for the WARDING_KIRO_BIN seam; "
                f"minimal fixture resolved provider={provider!r}"
            )
        yield handle


def _await_assistant_reply(gateway, slot: str, timeout: float = 60.0) -> dict:
    """Poll a slot's history until a non-empty assistant reply appears."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        detail = _api_get(gateway, f"/api/chat/slots/{slot}")
        for msg in detail.get("messages", []):
            if msg.get("role") == "assistant" and str(msg.get("content", "")).strip():
                return msg
        time.sleep(0.5)
    raise AssertionError(f"no non-empty assistant reply within {timeout:.0f}s")


def test_chat_send_receives_reply(acp_gateway):
    """A chat turn against the fake ACP backend yields a non-empty reply.

    This is the send->assert gate: it proves the whole gateway<->subprocess<->
    ACP path works (spawn, initialize/session-new handshake, prompt, streamed
    ``agent_message_chunk``, reply assembly + persistence) with a deterministic
    offline backend -- no Bedrock, no network, no auth.
    """
    slot = _api_post(acp_gateway, "/api/chat/slots", {})["key"]
    assert slot

    # ws=1: POST returns immediately; the reply is delivered over the WebSocket
    # AND persisted to the slot's message history, which we poll below.
    _api_post(
        acp_gateway,
        "/api/chat?ws=1",
        {"message": "ping", "slot": slot, "agent": "warding"},
    )

    reply = _await_assistant_reply(acp_gateway, slot)
    # Search the serialized message so the assertion doesn't couple to the
    # exact content field name after display preparation/redaction.
    assert "pong from the fake ACP backend" in json.dumps(reply)


def test_chat_tool_call_renders(acp_gateway):
    """A ``[[TOOL]]`` prompt drives the fake's tool-call path end-to-end.

    The fake emits a ``tool_call`` update + a ``tool_call_update`` (no
    permission) before the reply. Asserting the final reply still arrives
    proves the gateway processed the tool-call updates without stalling the
    turn -- the offline tool-card coverage the Playwright E2E builds on. The
    ``[[PERMISSION]]`` approval-modal path needs a UI to resolve the modal, so
    it is exercised by Playwright, not this headless suite.
    """
    slot = _api_post(acp_gateway, "/api/chat/slots", {})["key"]
    assert slot

    _api_post(
        acp_gateway,
        "/api/chat?ws=1",
        {"message": "please [[TOOL]] run the demo", "slot": slot, "agent": "warding"},
    )

    reply = _await_assistant_reply(acp_gateway, slot)
    assert "pong from the fake ACP backend" in json.dumps(reply)


# --- Concurrent config.json writers ------------------------------------------
#
# ``PUT /api/apps/registries`` and ``DELETE /api/security/trusted-apps/{name}``
# each rewrite the whole ``config.json``. Each one must read and write the file
# as one transaction. Otherwise a change that lands between its read and its
# write is lost when it writes back its older copy. These tests run both
# endpoints at the same time over HTTP. Then they check that every change is
# still in the API and on disk.

_RACE_GRANTS = 16  # trust grants revoked while registries PUTs run
_RACE_ROUNDS = 16  # registries PUTs sent while trust revocations run
_RACE_WRITERS = 4  # threads that keep the other endpoint busy
_RACE_MAX_WRITES = 1000  # per-thread cap, so a stuck request cannot loop forever
_RACE_TIMEOUT = 120.0  # seconds to wait for one side of a race to finish


@pytest.fixture(scope="module")
def race_gateway():
    """A separate gateway for the concurrent-writer tests.

    These tests replace the registries list and edit the trust grants. They use
    their own data home, so the shared ``gateway`` keeps its state.
    """
    from warding.testing import fake_acp_backend
    from warding.testing.harness import spawn_feature_gateway

    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("WARDING_KIRO_BIN", str(fake_acp_backend.__file__))
        with spawn_feature_gateway(fixture="minimal", approval="reads") as handle:
            yield handle


def _api_call(
    gateway, method: str, path: str, body: dict | bytes | None = None
) -> tuple[int, dict]:
    """Send one request with the session cookie, and return its status and JSON body.

    An error status is returned, not raised, so that a worker thread can report it.
    """
    data = body if isinstance(body, bytes) or body is None else json.dumps(body).encode()
    req = urllib.request.Request(f"http://localhost:{gateway.port}{path}", data=data, method=method)
    if data is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with _opener(gateway).open(req, timeout=30) as resp:
            return resp.status, json.loads(resp.read())
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")
        try:
            return exc.code, json.loads(raw)
        except ValueError:
            return exc.code, {"body": raw}


def test_routing_cooldown_clear_validates_before_writing(acp_gateway):
    route = "/api/routing/cooldown/clear"
    lanes = {"codex", "claude"}
    (acp_gateway.home / "routing.json").write_text(
        json.dumps({"lanes": [{"id": lane, "harness": lane} for lane in sorted(lanes)]}),
        encoding="utf-8",
    )
    ledger = acp_gateway.home / "routing" / "ledger.json"
    ledger.parent.mkdir(exist_ok=True)
    ledger.write_text(
        json.dumps(
            {
                "version": 1,
                "lanes": {
                    lane: {"cooldown_until": time.time() + 600, "cooldown_reason": "usage_limit"}
                    for lane in lanes
                },
            }
        ),
        encoding="utf-8",
    )

    def resting_lanes() -> set[str]:
        status = _api_get(acp_gateway, "/api/routing/status")
        return {row["id"] for row in status["lanes"] if row["cooldown_until"]}

    assert resting_lanes() == lanes
    for body, code in (
        (b'{"lane":"codex"', "invalid_json"),
        (b"", "invalid_json"),
        (b"[" * 4096, "invalid_json"),
        (b"false", "invalid_cooldown_request"),
        (b'["codex"]', "invalid_cooldown_request"),
        ({"lan": "codex"}, "invalid_cooldown_request"),
        ({"lane": False}, "invalid_lane"),
        ({"lane": " "}, "invalid_lane"),
        ({"lane": "bad/id"}, "invalid_lane"),
    ):
        status, response = _api_call(acp_gateway, "POST", route, body)
        assert (status, response.get("code")) == (400, code)
        assert resting_lanes() == lanes

    assert _api_post(acp_gateway, route, {"lane": " CODEX "})["cleared"] == ["codex"]
    assert resting_lanes() == {"claude"}
    assert _api_post(acp_gateway, route, {})["cleared"] == ["claude"]
    assert resting_lanes() == set()


def _repeat_until(stop: threading.Event, call: Callable[[], tuple[int, dict]]) -> list[int]:
    """Send *call* again and again until *stop* is set, and return every status.

    The first request goes out even when *stop* is already set.
    """
    statuses: list[int] = []
    while len(statuses) < _RACE_MAX_WRITES:
        statuses.append(call()[0])
        if stop.is_set():
            break
    return statuses


def _stored_grants(gateway) -> set[str]:
    """Every trust grant that ``config.json`` holds, effective or not."""
    status, body = _api_call(gateway, "GET", "/api/security/trusted-apps")
    assert status == 200, body
    return set(body["apps"]) | set(body["ineffective"])


def _registries(gateway) -> list[dict]:
    """The operator registries that ``GET /api/apps/registries`` reports."""
    status, body = _api_call(gateway, "GET", "/api/apps/registries")
    assert status == 200, body
    return body["registries"]


def _config_on_disk(gateway) -> dict:
    return json.loads((gateway.home / "config.json").read_text(encoding="utf-8"))


def _seed_trust_grants(gateway, names: list[str]) -> None:
    """Add *names* to ``agent.apps_trusted``, as an operator edits ``config.json``.

    No app with these names is installed. So a revocation removes the grant and
    stops no app code. The edit replaces the file with one rename.
    """
    path = gateway.home / "config.json"
    data = _config_on_disk(gateway)
    agent = data.setdefault("agent", {})
    agent["apps_trusted"] = sorted(set(agent.get("apps_trusted") or []) | set(names))
    staged = path.with_name(path.name + ".e2e-seed")
    staged.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    os.replace(staged, path)


def _as_stored(rows: list[dict]) -> list[dict]:
    """*rows* as the registries API stores them: an operator row has the index tier."""
    return [{**row, "trust": "index"} for row in rows]


def test_trust_revocation_survives_concurrent_registries_puts(race_gateway):
    """A registries PUT that runs during a trust revocation must not restore the grant.

    The PUTs continue until every revocation has returned. A lost revocation
    stays lost, because each later PUT copies the restored grant forward.
    """
    names = [f"e2e-revoke-{i:02d}" for i in range(_RACE_GRANTS)]
    rows = [{"name": "e2e-race-a", "repo": "E2eRaceAppsA", "branch": "main"}]
    _opener(race_gateway)  # Mint the session cookie before the threads share it.
    _seed_trust_grants(race_gateway, names)
    assert set(names) <= _stored_grants(race_gateway), "the gateway did not load the seed"

    def put() -> tuple[int, dict]:
        return _api_call(race_gateway, "PUT", "/api/apps/registries", {"registries": rows})

    def revoke(name: str) -> tuple[int, dict]:
        return _api_call(race_gateway, "DELETE", f"/api/security/trusted-apps/{name}")

    stop = threading.Event()
    with ThreadPoolExecutor(max_workers=_RACE_WRITERS + _RACE_GRANTS) as pool:
        putters = [pool.submit(_repeat_until, stop, put) for _ in range(_RACE_WRITERS)]
        try:
            revokes = list(pool.map(revoke, names, timeout=_RACE_TIMEOUT))
        finally:
            stop.set()
        put_statuses = [s for f in putters for s in f.result(timeout=_RACE_TIMEOUT)]

    assert [status for status, _ in revokes] == [200] * len(names), revokes
    assert set(put_statuses) == {200}, put_statuses
    restored = sorted(set(names) & _stored_grants(race_gateway))
    assert not restored, f"a concurrent registries PUT restored revoked grants: {restored}"
    on_disk = _config_on_disk(race_gateway)
    assert not set(names) & set(on_disk.get("agent", {}).get("apps_trusted") or [])
    assert _registries(race_gateway) == _as_stored(rows)
    assert on_disk["registries"] == _as_stored(rows)


def test_registries_put_survives_concurrent_trust_revocations(race_gateway):
    """A trust revocation that runs during a registries PUT must not restore the old list.

    A revocation rewrites ``config.json`` even for a name that holds no grant.
    The revocations continue while the PUTs run one at a time. Each PUT sends a
    new list, and a GET after each PUT must return that list.
    """
    _opener(race_gateway)  # Mint the session cookie before the threads share it.

    def revoke(index: int) -> tuple[int, dict]:
        path = f"/api/security/trusted-apps/e2e-absent-{index}"
        return _api_call(race_gateway, "DELETE", path)

    stop = threading.Event()
    sent: list[list[dict]] = []
    seen: list[list[dict]] = []
    put_statuses: list[int] = []
    with ThreadPoolExecutor(max_workers=_RACE_WRITERS) as pool:
        revokers = [
            pool.submit(_repeat_until, stop, lambda i=i: revoke(i)) for i in range(_RACE_WRITERS)
        ]
        try:
            for round_no in range(_RACE_ROUNDS):
                # Each round's repo has a different length, so each PUT changes
                # the file size. The gateway's config cache keys on mtime and
                # size, and on a coarse clock two writes can share one mtime.
                rows = [
                    {
                        "name": f"e2e-race-b{round_no:02d}",
                        "repo": f"E2eRaceAppsB{round_no:02d}" + "x" * round_no,
                        "branch": "main",
                    }
                ]
                status, _ = _api_call(
                    race_gateway, "PUT", "/api/apps/registries", {"registries": rows}
                )
                put_statuses.append(status)
                sent.append(_as_stored(rows))
                seen.append(_registries(race_gateway))
        finally:
            stop.set()
        revoke_statuses = [s for f in revokers for s in f.result(timeout=_RACE_TIMEOUT)]

    assert put_statuses == [200] * _RACE_ROUNDS, put_statuses
    assert set(revoke_statuses) == {200}, revoke_statuses
    lost = [round_no for round_no, (want, got) in enumerate(zip(sent, seen)) if want != got]
    assert not lost, f"a concurrent trust revocation restored an older list in rounds {lost}"
    assert _registries(race_gateway) == sent[-1]
    assert _config_on_disk(race_gateway)["registries"] == sent[-1]


# --- Managed-agent identity in the boot sweep --------------------------------
#
# ``warding gateway`` sweeps ``kiro_session_pids.txt`` at boot, before READY.
# For each recorded PID that is still alive, it checks that the PID runs an
# agent that Warding launches, so it never signals a PID that the OS recycled
# onto an unrelated process. This test records the test's own disposable
# children in an isolated data home, boots the real gateway on that home, and
# reads which records the sweep kept. The sweep never signals a child that is
# younger than its spawn grace, so every child outlives the boot, and the test
# stops them itself.

#: Above the PID limit of every supported OS, so the recording gateway reads as
#: dead and the boot sweep handles its records.
_DEAD_GATEWAY_PID = 2_000_000_000
_CHILD_SLEEP_SECONDS = "600"


@contextlib.contextmanager
def _gateway_on_home(home: Path, kiro_bin: str) -> Iterator[dict[str, str]]:
    """Run ``warding gateway`` on an existing data home until READY, then stop it.

    ``spawn_feature_gateway`` seeds a new, empty home, and the boot sweep runs
    before READY. A record must exist before the boot, so this starts the CLI
    on a prepared home with the same isolation environment as the harness. It
    also moves the workspace root and the working directory under the test's
    directory. *kiro_bin* is the gateway's ``WARDING_KIRO_BIN``. Yields the
    gateway's environment.
    """
    from warding.kiro_prerequisite import FAKE_ACP_TEST_MODE_ENV
    from warding.testing.harness import DEFAULT_READY_TIMEOUT, parse_ready_line, terminate_pgid

    src = Path(__file__).resolve().parents[1] / "src"
    env = {
        **os.environ,
        "PYTHONPATH": str(src) + os.pathsep + os.environ.get("PYTHONPATH", ""),
        "WARDING_HOME": str(home),
        "KIRO_HOME": str(home / "kiro"),
        "WARDING_WORKSPACE": str(home.parent / "workspace"),
        "WARDING_KIRO_BIN": kiro_bin,
        FAKE_ACP_TEST_MODE_ENV: "1",
        "PYTHONUNBUFFERED": "1",
        "WARDING_SKIP_MODEL_DOWNLOAD": "1",
    }
    timeout = float(os.environ.get("WARDING_HARNESS_READY_TIMEOUT") or DEFAULT_READY_TIMEOUT)
    cmd = [sys.executable, "-m", "warding", "gateway", "--test-mode", "--approval", "reads"]
    out_log, err_log = home.parent / "gateway.out", home.parent / "gateway.err"
    with open(out_log, "wb") as out, open(err_log, "wb") as err:
        proc = subprocess.Popen(
            cmd + ["--no-crons"],
            cwd=home.parent,
            env=env,
            stdout=out,
            stderr=err,
            stdin=subprocess.DEVNULL,
            start_new_session=True,
        )
    try:
        deadline = time.monotonic() + timeout
        while True:
            lines = out_log.read_text(encoding="utf-8", errors="replace").splitlines()
            ready = [line for line in lines if line.startswith("WARDING_READY:")]
            if ready:
                parse_ready_line(ready[0])
                break
            tail = err_log.read_text(encoding="utf-8", errors="replace")[-2000:]
            assert proc.poll() is None, f"gateway exited before READY:\n{tail}"
            assert time.monotonic() < deadline, f"no READY line in time:\n{tail}"
            time.sleep(0.1)
        yield env
    finally:
        terminate_pgid(proc.pid, wait=proc.wait)


def _stop_child(child: subprocess.Popen[bytes]) -> None:
    """Kill a disposable child and every process in its own process group.

    The child leads a new session, so its group holds only the child and what
    it forked, such as the ``sleep`` that ``bash -c 'sleep N; :'`` starts.
    """
    from warding import platform_compat

    with contextlib.suppress(ProcessLookupError):
        platform_compat.kill_process_tree(child.pid, platform_compat.SIGKILL)
    child.wait(timeout=5)
    if child.stdin is not None:
        child.stdin.close()


def _spawn_child(argv: list[str], visible: str) -> subprocess.Popen[bytes]:
    """Start a disposable child and wait until an argv element contains *visible*.

    The argv becomes readable only after the child's exec. A probe that runs
    earlier reads an empty or a pre-exec vector. *visible* holds no space,
    because macOS reports the argv split on whitespace. The child's stdin is a
    pipe that stays open, so a child that reads stdin, such as ``cat``, waits.
    """
    from warding import platform_compat

    child = subprocess.Popen(
        argv,
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    deadline = time.monotonic() + 10
    while not any(visible in element for element in platform_compat.process_argv(child.pid) or ()):
        if time.monotonic() >= deadline:
            _stop_child(child)
            raise AssertionError(f"argv of {argv!r} never showed {visible!r}")
        time.sleep(0.05)
    return child


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX symlinks, bash and exec -a")
def test_boot_sweep_keeps_only_records_of_agent_launchers(tmp_path: Path) -> None:
    """The boot sweep keeps a record only when its PID runs an agent launcher.

    These name no agent, so the sweep drops their records: a path through a
    directory named like an agent (``.claude/worktrees``), an option value, a
    script name, a ``-c`` payload, a positional word, a file that only starts
    like a kiro-cli sibling, an npm spec of another scope with a version range,
    and the Claude Code CLI on its own. The launcher forms that this test starts
    stay tracked: kiro-cli and its exec'd siblings, the ``WARDING_KIRO_BIN``
    path and its real path, the claude-agent-acp adapter as an executable, as a
    Node entry script and as an npm title, the Linux sandbox launcher, and KAS.
    On Linux, the test also starts launchers in a directory whose name holds a
    space.
    """
    from warding import platform_compat
    from warding.session_pid import SWEEP_SPAWN_GRACE_SECONDS

    sleep_bin, bash = shutil.which("sleep"), shutil.which("bash")
    assert sleep_bin and bash
    tools = tmp_path / "tools"

    def link(rel: str) -> str:
        path = tools / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.symlink_to(sleep_bin)
        return str(path)

    def titled(title: str) -> tuple[list[str], str]:
        # One argv element that holds spaces, as npm's title rewrite leaves it.
        # ``cat`` takes no argument and waits on the open stdin pipe.
        return [bash, "-c", 'exec -a "$0" cat', title], title.rsplit(" ", 1)[-1]

    launcher = tools / "run" / "warding_sandbox_1_e2e.py"
    launcher.parent.mkdir(parents=True)
    launcher.write_text(f"import time\ntime.sleep({_CHILD_SLEEP_SECONDS})\n", encoding="utf-8")
    entry = tools / "lib/node_modules/@agentclientprotocol/claude-agent-acp/dist/index.js"
    kas = tools / "kas/1.0/node_modules/@kiro/agent/dist/server/acp-server.js"
    idle = f"sleep {_CHILD_SLEEP_SECONDS}; :"  # the trailing ':' stops bash exec'ing sleep
    decoy_path = link(".claude/worktrees/wt/bin/sleep")
    claude_cli = link("bin/claude")
    kiro = link("bin/kiro-cli")
    kiro_chat = link("bin/kiro-cli-chat")
    adapter = link("bin/claude-agent-acp")
    # name: (argv, an element that shows once the child has exec'd)
    unmanaged = {
        "plain sleep": ([sleep_bin, _CHILD_SLEEP_SECONDS], sleep_bin),
        "path under .claude/worktrees": ([decoy_path, _CHILD_SLEEP_SECONDS], decoy_path),
        "option value naming .claude": (
            [bash, "-c", idle, "sh", f"--config={tools}/.claude/settings.json"],
            f"--config={tools}/.claude/settings.json",
        ),
        "option value naming a kiro-cli file": (
            [bash, "-c", idle, "sh", f"--log={tools}/kiro-cli-debug.log"],
            f"--log={tools}/kiro-cli-debug.log",
        ),
        "script named myclaude.sh": ([bash, "-c", idle, "myclaude.sh"], "myclaude.sh"),
        "file kiro-cli-chat.log": (
            [bash, "-c", idle, "sh", f"{tools}/kiro-cli-chat.log"],
            f"{tools}/kiro-cli-chat.log",
        ),
        "-c payload naming claude, .claude and kiro-cli": (
            [bash, "-c", f"{idle} claude {tools}/.claude/notes --log={tools}/kiro-cli.log"],
            f"--log={tools}/kiro-cli.log",
        ),
        "positional word claude": ([bash, "-c", idle, "sh", "claude"], "claude"),
        "npm title of another scope": titled("npm exec @example/claude-agent-acp@0.5.0"),
        "Claude Code CLI named claude": ([claude_cli, _CHILD_SLEEP_SECONDS], claude_cli),
    }
    home = tmp_path / "home"
    home.mkdir()
    # The gateway's WARDING_KIRO_BIN: the packaged fake backend under another
    # name. On Linux its directory name holds a space, which the argv keeps.
    # On macOS ps splits argv on whitespace, so a spaced path cannot match there.
    from warding.testing import fake_acp_backend

    override_dir = tools / ("kiro tools" if sys.platform == "linux" else "kiro-tools")
    override_dir.mkdir(parents=True)
    (override_dir / "fake-kiro").symlink_to(fake_acp_backend.__file__)
    override = str(override_dir / "fake-kiro")
    # Only an element equal to the whole override path names it.
    unmanaged["option value naming the override path"] = (
        [bash, "-c", idle, "sh", f"--kiro={override}"],
        "--kiro=",
    )
    if sys.platform == "linux":
        # macOS splits this payload into words, and one word equals the path.
        unmanaged["-c payload naming the override path"] = (
            [bash, "-c", f"{idle} {override}"],
            "fake-kiro",
        )
    managed = {
        "kiro-cli": ([kiro, _CHILD_SLEEP_SECONDS], kiro),
        "kiro-cli-chat": ([kiro_chat, _CHILD_SLEEP_SECONDS], kiro_chat),
        "WARDING_KIRO_BIN path": ([sys.executable, str(launcher), override], "fake-kiro"),
        "claude-agent-acp": ([adapter, _CHILD_SLEEP_SECONDS], adapter),
        "sandbox launcher": ([sys.executable, str(launcher), kiro, "acp"], str(launcher)),
        "node adapter entry": ([sys.executable, str(launcher), str(entry)], str(entry)),
        "npm title": titled("npm exec @agentclientprotocol/claude-agent-acp@^0.60.0"),
        "KAS": (
            [
                sys.executable,
                str(launcher),
                "--experimental-wasm-modules",
                str(kas),
                "--transport=stdio",
                "--auth=acp-callback",
            ],
            str(kas),
        ),
    }
    # The override's real path: the form that a node-wrapped CLAUDE_AGENT_ACP_BIN
    # spawn passes. Every override variable resolves the same way.
    real_override = os.path.realpath(override)
    if sys.platform == "linux" or not any(char.isspace() for char in real_override):
        managed["real path of the override"] = (
            [sys.executable, str(launcher), real_override],
            real_override,
        )
    if sys.platform == "linux":
        # The argv keeps a path with a space whole. Such an element counts only
        # as the absolute path of an existing file, so a payload that starts
        # with an absolute path and ends in a launcher path names no agent.
        spaced_kiro = link("My Tools/kiro-cli")
        spaced_entry = tools / "My Project/node_modules/@agentclientprotocol"
        spaced_entry = spaced_entry / "claude-agent-acp/dist/index.js"
        spaced_entry.parent.mkdir(parents=True)
        spaced_entry.write_text("", encoding="utf-8")
        managed["kiro-cli in a spaced directory"] = (
            [spaced_kiro, _CHILD_SLEEP_SECONDS],
            spaced_kiro,
        )
        managed["node adapter entry in a spaced directory"] = (
            [sys.executable, str(launcher), str(spaced_entry)],
            str(spaced_entry),
        )
        for name, path in {"kiro-cli": spaced_kiro, "adapter entry": str(spaced_entry)}.items():
            unmanaged[f"-c payload ending in a spaced {name} path"] = (
                [bash, "-c", f"{sleep_bin} {_CHILD_SLEEP_SECONDS}; : {path}"],
                f"; : {path}",
            )
    children: dict[str, subprocess.Popen[bytes]] = {}
    started = time.monotonic()
    try:
        for name, (argv, visible) in {**unmanaged, **managed}.items():
            children[name] = _spawn_child(argv, visible)
        records = []
        for child in children.values():
            token = platform_compat.get_process_start_id(child.pid)
            suffix = f":{token}" if token else ""
            records.append(f"{_DEAD_GATEWAY_PID}:{child.pid}{suffix}")
        (home / "kiro_session_pids.txt").write_text("\n".join(records) + "\n", encoding="utf-8")

        with _gateway_on_home(home, override) as env:
            assert env["WARDING_KIRO_BIN"] == override
            kept_pids = set()
            for line in (home / "kiro_session_pids.txt").read_text(encoding="utf-8").split():
                gateway, _, rest = line.partition(":")
                if gateway == str(_DEAD_GATEWAY_PID):
                    kept_pids.add(int(rest.split(":", 1)[0]))
            kept = {name for name, child in children.items() if child.pid in kept_pids}
        elapsed = time.monotonic() - started
        # Past the grace, the sweep may signal a managed child, which is not the
        # case under test; report that as the run being too slow.
        assert elapsed < SWEEP_SPAWN_GRACE_SECONDS, f"the run took {elapsed:.0f} s"

        assert not kept & set(unmanaged), f"records of non-agents survived: {kept & set(unmanaged)}"
        assert (
            set(managed) <= kept
        ), f"records of agent launchers were dropped: {set(managed) - kept}"
        signalled = [name for name, child in children.items() if child.poll() is not None]
        assert (
            not signalled
        ), f"the boot sweep signalled a child inside its spawn grace: {signalled}"
    finally:
        for child in children.values():
            _stop_child(child)


# --- Request boundary: malformed input answers 4xx with a machine-readable code ---


def _send_raw(
    gateway,
    method: str,
    path: str,
    data: bytes | None,
    content_type: str = "application/json",
) -> tuple[int, dict]:
    """Send *data* verbatim and return ``(status, parsed JSON body)``.

    ``_api_post`` encodes a dict, which cannot express a non-object body or
    invalid UTF-8, so the boundary tests post raw bytes.
    """
    req = urllib.request.Request(f"http://localhost:{gateway.port}{path}", data=data, method=method)
    if data is not None:
        req.add_header("Content-Type", content_type)
    try:
        with _opener(gateway).open(req, timeout=30) as resp:
            status, raw = resp.status, resp.read()
    except urllib.error.HTTPError as err:
        status, raw = err.code, err.read()
    try:
        return status, json.loads(raw)
    except ValueError:
        # A plain-text 500 from aiohttp lands here, and the caller's assertions
        # on the status and ``code`` then fail with the raw text in view.
        return status, {"_raw": raw[:200].decode("utf-8", "replace")}


_BAD_BODIES: dict[str, tuple[bytes, str]] = {
    "array": (b"[1, 2]", "invalid_body"),
    "string": (b'"text"', "invalid_body"),
    "number": (b"7", "invalid_body"),
    "truncated": (b'{"name": ', "invalid_json"),
    "invalid_utf8": (b'{"name": "\xff\xfe"}', "invalid_encoding"),
}


@pytest.mark.parametrize("kind", sorted(_BAD_BODIES))
@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("POST", "/api/chat/slots/{slot}/approve"),
        ("POST", "/api/skills"),
        ("POST", "/api/skills/-/pin"),
        ("PUT", "/api/skills/boundary-probe"),
        ("POST", "/api/sessions/summarize"),
        ("POST", "/api/system/session-storage/cleanup"),
        ("POST", "/api/system/session-storage/restore"),
        ("POST", "/api/system/session-storage/empty"),
        ("POST", "/api/mcp/toggle"),
    ],
)
def test_malformed_body_is_a_400_with_a_code(gateway, method, path, kind):
    """A body that is not a JSON object, or not valid JSON or UTF-8, is a 400."""
    slot = _api_post(gateway, "/api/chat/slots", {})["key"]
    body, code = _BAD_BODIES[kind]
    status, payload = _send_raw(gateway, method, path.format(slot=slot), body)
    assert status == 400, payload
    assert payload["code"] == code, payload


@pytest.mark.parametrize(
    ("path", "body", "code"),
    [
        # ``request_id`` keys the approval-future dicts, so a list or dict used to
        # raise an unhashable-key TypeError.
        ("/api/chat/slots/{slot}/approve", {"request_id": ["x"]}, "invalid_field"),
        ("/api/chat/slots/{slot}/approve", {"request_id": {"a": 1}}, "invalid_field"),
        ("/api/chat/slots/{slot}/approve", {"request_id": 5}, "invalid_field"),
        ("/api/chat/slots/{slot}/approve", {"action": ["approved"]}, "invalid_field"),
        ("/api/chat/slots/{slot}/approve", {"request_id": "r" * 5000}, "field_too_long"),
        # ``.strip()`` ran on whatever type the client sent.
        ("/api/skills", {"name": 5, "content": "x"}, "invalid_field"),
        ("/api/skills", {"name": "ok", "content": ["x"]}, "invalid_field"),
        ("/api/skills", {"name": "a" * 5000, "content": "x"}, "field_too_long"),
        ("/api/skills/-/pin", {"name": ["a"]}, "invalid_field"),
        ("/api/skills/-/pin", {"name": "a" * 5000}, "field_too_long"),
        # Session endpoints.
        ("/api/system/session-storage/cleanup", {"older_than_days": "30"}, "invalid_threshold"),
        ("/api/system/session-storage/restore", {"batch_id": ["a"]}, "invalid_batch"),
        ("/api/system/session-storage/restore", {"batch_id": "b", "uids": "u"}, "invalid_batch"),
        ("/api/system/session-storage/empty", {"batch_ids": "b"}, "invalid_batch"),
        ("/api/sessions/summarize", {"keys": "chat-1"}, "invalid_field"),
    ],
)
def test_wrong_typed_field_is_a_400_with_a_code(gateway, path, body, code):
    """A field of the wrong type, or past its length cap, is a 400."""
    slot = _api_post(gateway, "/api/chat/slots", {})["key"]
    status, payload = _send_raw(
        gateway, "POST", path.format(slot=slot), json.dumps(body).encode("utf-8")
    )
    assert status == 400, payload
    assert payload["code"] == code, payload


@pytest.mark.parametrize("route", ["skills", "prompts"])
def test_overlong_name_in_the_path_is_not_a_server_error(gateway, route):
    """A name longer than the filesystem allows is "not found", never a 500."""
    status, payload = _send_raw(gateway, "GET", f"/api/{route}/{'a' * 5000}", None)
    assert status == 404, payload


def test_well_formed_approval_still_reaches_the_handler(gateway):
    """The boundary refuses malformed input only: a valid body for an idle slot is a 404."""
    slot = _api_post(gateway, "/api/chat/slots", {})["key"]
    status, payload = _send_raw(
        gateway,
        "POST",
        f"/api/chat/slots/{slot}/approve",
        json.dumps({"request_id": "no-such-request", "action": "approved"}).encode("utf-8"),
    )
    assert status == 404, payload
    assert payload["error"] == "no pending approval"


@pytest.mark.parametrize(
    "path",
    ["/api/chat/slots/{slot}/approve", "/api/skills", "/api/system/session-storage/empty"],
)
def test_unknown_charset_is_a_400_with_a_code(gateway, path):
    """A ``Content-Type`` that names a charset with no codec is a 400, not a 500."""
    slot = _api_post(gateway, "/api/chat/slots", {})["key"]
    status, payload = _send_raw(
        gateway,
        "POST",
        path.format(slot=slot),
        b'{"name": "x"}',
        content_type="application/json; charset=no-such-charset",
    )
    assert status == 400, payload
    assert payload["code"] == "invalid_encoding", payload


@pytest.mark.parametrize(
    "path",
    ["/api/chat/slots/{slot}/approve", "/api/skills", "/api/system/session-storage/empty"],
)
def test_deeply_nested_body_is_a_400_with_a_code(gateway, path):
    """A body nested deeper than the JSON decoder can parse is a 400, not a 500."""
    slot = _api_post(gateway, "/api/chat/slots", {})["key"]
    status, payload = _send_raw(gateway, "POST", path.format(slot=slot), b"[" * 200_000)
    assert status == 400, payload
    assert payload["code"] == "invalid_json", payload


@pytest.mark.parametrize("method", ["PUT", "DELETE"])
def test_overlong_skill_name_on_write_routes_is_not_a_server_error(gateway, method):
    """Update and delete of a name past the filesystem limit answer 404, never 500."""
    data = json.dumps({"content": "x"}).encode("utf-8") if method == "PUT" else None
    status, payload = _send_raw(gateway, method, f"/api/skills/{'a' * 5000}", data)
    assert status == 404, payload


def test_public_skill_review_drift_and_revocation(monkeypatch, tmp_path):
    """Exercise real dashboard routes without contacting a registry or running a script."""
    from warding.testing import fake_acp_backend
    from warding.testing.harness import spawn_feature_gateway

    revoked = tmp_path / "revoked.json"
    revoked.write_text(json.dumps({"version": 1, "skills": [], "digests": []}), encoding="utf-8")
    monkeypatch.setenv("MYRMITIS_SKILL_REVOCATIONS", str(revoked))
    monkeypatch.setenv("WARDING_KIRO_BIN", str(fake_acp_backend.__file__))
    with spawn_feature_gateway(fixture="minimal", approval="reads") as handle:
        key = "skillsh/example-reviewed-demo"
        source = "example/reviewed/demo"
        route = "/api/skills/" + key
        status, body = _api_call(
            handle,
            "POST",
            "/api/skills/-/discover/install",
            {"provider": "skillsh", "skill_id": source},
        )
        assert status == 403 and body["code"] == "reviewed_skill_required"
        folder = handle.home / "skills" / key
        assert not folder.exists()

        # An existing install has no implicit grant. The operator independently
        # reviews all bytes before writing this pin, including non-Markdown files.
        files = {"SKILL.md": b"Approved skill", "scripts/helper.txt": b"first"}
        checksum = hashlib.sha256()
        for name, data in sorted(files.items()):
            fp = folder / name
            fp.parent.mkdir(exist_ok=True, parents=True)
            fp.write_bytes(data)
            checksum.update(
                name.encode() + b"\0" + hashlib.sha256(data).hexdigest().encode() + b"\n"
            )
        assert _api_call(handle, "GET", route)[0] == 404
        pin = {"source": source, "commit": "1" * 40, "sha256": checksum.hexdigest()}
        policy = handle.home / "skillsh-policy.json"
        policy.write_text(json.dumps({"version": 1, "pins": {key: pin}}), encoding="utf-8")
        assert _api_get(handle, route)["content"] == "Approved skill"
        helper = folder / "scripts/helper.txt"
        helper.write_bytes(b"second")
        assert _api_call(handle, "GET", route)[0] == 404
        helper.write_bytes(b"first")
        assert _api_get(handle, route)["content"] == "Approved skill"
        revoked.write_text(
            json.dumps({"version": 1, "skills": ["demo"], "digests": []}), encoding="utf-8"
        )
        assert _api_call(handle, "GET", route)[0] == 404
        assert helper.read_bytes() == b"first"


@pytest.mark.asyncio
async def test_reviewed_skill_commit_download(monkeypatch, tmp_path):
    """Serve actual install and agent preview endpoints with an offline GitHub archive."""
    import io
    import zipfile
    from types import SimpleNamespace

    from aiohttp import web
    from aiohttp.test_utils import TestClient, TestServer

    from warding.dashboard.handlers import discover
    from warding.skill_providers import ProviderRegistry, SkillsShProvider, skillsh
    from warding.skills import SkillsLoader, skills_dir

    monkeypatch.setenv("WARDING_HOME", str(tmp_path))
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    custom = tmp_path / "extra.json"
    custom.write_text(json.dumps({"version": 1, "skills": ["other"], "digests": []}))
    monkeypatch.setenv("MYRMITIS_SKILL_REVOCATIONS", str(custom))
    loader = SkillsLoader(skills_path=skills_dir(), install_builtins=False)
    registry = ProviderRegistry()
    registry.register(SkillsShProvider())
    monkeypatch.setattr(discover, "_registry", registry)
    key, source, commit = "skillsh/example-reviewed-demo", "example/reviewed/demo", "e" * 40
    files = {"SKILL.md": b"reviewed", "assets/icon.bin": b"\x01\xff\x00"}
    checksum = hashlib.sha256()
    for name, data in sorted(files.items()):
        checksum.update(name.encode() + b"\0" + hashlib.sha256(data).hexdigest().encode() + b"\n")
    pin = {
        "source": source,
        "commit": commit,
        "sha256": checksum.hexdigest(),
        "path": "custom/demo",
    }
    policy = tmp_path / "skillsh-policy.json"
    url = f"https://codeload.github.com/example/reviewed/zip/{commit}"
    calls = []

    class Archive(io.BytesIO):
        status = 200

        def geturl(self):
            return url

    def download(request):
        calls.append(request.full_url)
        assert request.full_url == url
        assert not request.has_header("Authorization")
        stream = Archive()
        with zipfile.ZipFile(stream, "w") as archive:
            for name, data in files.items():
                archive.writestr(f"reviewed-{commit}/custom/demo/{name}", data)
        stream.seek(0)
        return stream

    async def live_preview(url):
        return {"files": [{"path": "AGENTS.md", "contents": "live, unverified text"}]}

    monkeypatch.setattr(skillsh, "_fetch_json", live_preview)
    monkeypatch.setattr(skillsh, "_open_no_internal_redirect", download)

    @web.middleware
    async def agent_preview(request, handler):
        request["internal_auth"] = request.path == "/preview"
        return await handler(request)

    app = web.Application(middlewares=[agent_preview])
    app["state"] = SimpleNamespace(context_builder=None, _standalone_skills=loader, _slots={})
    app.router.add_post("/install", discover.api_skills_discover_install)
    app.router.add_get("/preview", discover.api_skills_discover_preview)
    app.router.add_get("/live", discover.api_skills_discover_preview)
    params = {"id": source, "provider": "skillsh"}
    payload = {"skill_id": source, "provider": "skillsh", "overwrite": True}
    async with TestClient(TestServer(app)) as client:
        response = await client.get("/live", params=params)
        live = await response.json()
        assert live["key"] == key and live["content"] == "live, unverified text"
        assert "preview_sha256" not in live and "sha256" not in live
        assert not policy.exists()
        assert (await client.get("/preview", params=params)).status == 403
        assert (await client.post("/install", json=payload)).status == 403
        assert not calls

        policy.write_text(json.dumps({"version": 1, "pins": {key: pin}}))
        response = await client.get("/preview", params=params)
        assert (await response.json())["content"] == "reviewed"
        assert (await client.post("/install", json=payload)).status == 200
        assert calls == [url, url]
        assert (skills_dir() / key / "assets/icon.bin").read_bytes() == files["assets/icon.bin"]
        files["helper.py"] = b"unexpected"
        assert (await client.get("/preview", params=params)).status == 403
        assert (await client.post("/install", json=payload)).status == 403
        assert calls == [url] * 4
        monkeypatch.setattr(skillsh, "_open_no_internal_redirect", lambda request: None)
        assert (await client.post("/install", json=payload)).status == 403
        assert loader.load_skill(key) == "reviewed"
        assert not (skills_dir() / key / "helper.py").exists()
        # The optional file cannot suppress a shared withdrawal.
        default = tmp_path / ".agents" / "trust" / "revoked.json"
        default.parent.mkdir(parents=True)
        default.write_text(json.dumps({"version": 1, "skills": [], "digests": [pin["sha256"]]}))
        assert loader.load_skill(key) is None


def test_security_verify_exit_status(tmp_path):
    """A script must be able to distinguish a clean audit from a failed check."""
    env = _cli_env(tmp_path)
    home = Path(env["WARDING_HOME"])

    def run(*args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-m", "warding", *args],
            cwd=tmp_path,
            env=env,
            capture_output=True,
            encoding="utf-8",
            timeout=30,
        )

    assert run("security", "verify").returncode == 0
    change = run("config", "set", "session.timeout_secs", "90")
    assert change.returncode == 0, change.stderr
    clean = run("security", "verify")
    assert clean.returncode == 0 and "chain intact" in clean.stdout
    log = home / "security_events.jsonl"
    segments = home / "security_events.d"
    segments.mkdir(exist_ok=True)
    rotated = segments / "security_events-000001-20260821T000000Z.jsonl"
    log.rename(rotated)
    without_live = run("security", "verify")
    assert without_live.returncode == 0 and "chain intact" in without_live.stdout
    rotated.rename(log)

    # A replayed signed record breaks order without changing its contents.
    # A changed record fails authentication. Neither failure may be hidden.
    signed = log.read_bytes().splitlines()[0]
    changed = json.loads(signed)
    changed["operation"] = "modified"
    with log.open("ab") as stream:
        stream.write(signed + b"\n")
        stream.write(json.dumps(changed).encode() + b"\n")
        stream.write(b'{"incomplete":\n')
    before = log.read_bytes()
    invalid = run("security", "verify")
    assert invalid.returncode == 1 and "failed verification" in invalid.stdout
    assert "Signed records with broken links: 1" in invalid.stdout
    assert "invalid signatures: 1" in invalid.stdout
    assert "malformed records: 1" in invalid.stdout
    assert log.read_bytes() == before

    log.rename(home / "original.jsonl")
    log.mkdir()
    unreadable = run("security", "verify")
    assert unreadable.returncode == 1 and "UNVERIFIABLE" in unreadable.stdout
    log.rmdir()
    (home / "original.jsonl").rename(log)
    segments.rename(home / "original-segments")
    segments.write_text("not a directory", encoding="utf-8")
    refused = run("security", "verify")
    assert refused.returncode == 1 and "UNVERIFIABLE" in refused.stdout
    assert log.read_bytes() == before
