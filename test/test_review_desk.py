"""Review Desk: two real dispatch directions, provider IO replaced with deterministic streams."""

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from warding.acp.types import AcpEvent
from warding.dashboard import review
from warding.dashboard.chat_handlers import api_chat

PATCH = """diff --git a/src/drafts.ts b/src/drafts.ts
--- a/src/drafts.ts
+++ b/src/drafts.ts
@@ -12,2 +12,3 @@
 const text = editor.getText()
-drafts.clear()
+drafts.set(next.id, text)
+active = next
"""
NAME = "src/drafts.ts"
NOTE = {
    "file": NAME,
    "line": 13,
    "side": "new",
    "title": "Wrong chat",
    "detail": "Use the outgoing id",
}
ANSWER = {
    "summary": "Check the destination",
    "findings": [NOTE, {**NOTE, "side": "old", "title": "Other issue"}],
}
URL = "/api/chat/slots/alpha/review"


class Reviewer:
    def __init__(self, backend):
        self.backend = backend
        self.start = AsyncMock()
        self.shutdown = AsyncMock()
        self.reject_tool = AsyncMock()
        self.prompts = []
        self.started = asyncio.Event()
        self.block = False
        self.permission = False

    async def stream(self, prompt):
        self.prompts.append(prompt)
        self.started.set()
        if self.block:
            await asyncio.Event().wait()
        if self.permission:
            yield AcpEvent("permission_request", request_id="r")
        yield AcpEvent("thinking_chunk", text="not in the result")
        yield AcpEvent("text_chunk", text=json.dumps(ANSWER))
        yield AcpEvent("complete", stop_reason="end_turn")


@pytest.fixture
def fixture(tmp_path, monkeypatch):
    slot = SimpleNamespace(
        key="alpha",
        _app="",
        _harness_backend="codex",
        project=str(tmp_path),
        running=False,
        _in_stage_execution=False,
        _review_desk=None,
    )
    author = SimpleNamespace(backend="codex")
    sessions = SimpleNamespace(get_provider=lambda _: author, get_mirror_link=lambda _: None)
    state = SimpleNamespace(_slots={"alpha": slot}, sessions=sessions, subagents=None)
    state.push_slots_update = Mock()
    state.get_or_create_slot = Mock(return_value=slot)
    patch = [PATCH]

    def git(args, cwd, env, timeout, cap=100000):
        if "rev-parse" in args:
            return 0, str(tmp_path), False
        assert (
            args[-2:] == ["--", NAME] and "--no-ext-diff" in args and "--literal-pathspecs" in args
        )
        return 0, patch[0], False

    monkeypatch.setattr(review, "_run_git_bounded", git)
    monkeypatch.setattr(review, "_repo_declares_filter_driver", lambda *_: False)
    monkeypatch.setattr(review, "sel", Mock())
    monkeypatch.setattr(review, "provider_backend", lambda p: getattr(p, "backend", None))
    reviewer = Reviewer("claude")
    factory = Mock(return_value=reviewer)
    monkeypatch.setattr(review, "_make_reviewer", factory)
    app = web.Application()
    app["state"] = state
    app.router.add_post("/api/chat/slots/{slot}/review", review.api_review)
    app.router.add_post("/api/chat", api_chat)
    return SimpleNamespace(
        app=app,
        slot=slot,
        author=author,
        reviewer=reviewer,
        patch=patch,
        factory=factory,
    )


async def review_request(client, f):
    selection = {"author": f.author.backend, "project": f.slot.project, "paths": [NAME]}
    res = await client.post(URL, json={**selection, "action": "preview"})
    assert res.status == 200, await res.text()
    return {
        **selection,
        "action": "run",
        "goal": "Preserve drafts",
        "revision": (await res.json())["revision"],
    }


@pytest.mark.asyncio
@pytest.mark.parametrize(("author", "other"), [("codex", "claude"), ("claude", "codex")])
async def test_end_to_end(fixture, author, other):
    f = fixture
    f.author.backend = f.slot._harness_backend = author
    f.reviewer.backend = other
    async with TestClient(TestServer(f.app)) as client:
        data = await review_request(client, f)
        assert not f.factory.called
        res = await client.post(URL, json=data)
        assert res.status == 200, await res.text()
        record = (await res.json())["history"][0]
        assert f.slot._review_desk.status(f.slot.project, author) == "ready"
        assert f.slot._review_desk.status(f.slot.project, other) == ""
        assert f.slot._review_desk.status("/elsewhere", author) == ""
        assert record["reviewer"] == other and record["findings"] == ANSWER["findings"]
        assert (
            f.factory.call_args.args[0] == other and f.factory.call_args.args[1] != f.slot.project
        )
        assert "Preserve drafts" in f.reviewer.prompts[0] and "not in the result" not in str(record)
        f.reviewer.shutdown.assert_awaited_once()
        req = SimpleNamespace(app=f.app, headers={}, get=lambda name, default: default)
        action = {"id": record["id"], "picks": [0]}
        pending = await review.fix_message(req, f.slot, action)
        assert "Wrong chat" in pending.message and "Other issue" not in pending.message
        assert not pending.record["decision"]
        pending.dispatched()
        assert pending.record["decision"] == "requested"
        assert f.slot._review_desk.status(f.slot.project, author) == ""
        with pytest.raises(review.ReviewError, match="changed"):
            await review.fix_message(req, f.slot, action)
        assert f.slot._harness_backend == author


@pytest.mark.asyncio
async def test_stale_never_sent_or_accepted(fixture):
    f = fixture
    async with TestClient(TestServer(f.app)) as client:
        data = await review_request(client, f)
        f.patch[0] = PATCH.replace("next.id", "prev.id")
        res = await client.post(URL, json=data)
        assert res.status == 409 and not f.factory.called
        f.patch[0] = PATCH
        record = (await (await client.post(URL, json=data)).json())["history"][0]
        f.patch[0] = PATCH.replace("next.id", "prev.id")
        res = await client.post(URL, json={"action": "accept", "id": record["id"]})
        assert res.status == 409
        f.slot.agent = "warding"
        res = await client.post(
            "/api/chat?ws=1",
            json={"slot": "alpha", "review_fix": {"id": record["id"], "picks": [0]}},
        )
        assert res.status == 409 and (await res.json())["reason"] == "changed"
        f.patch[0] = PATCH
        assert (await client.post(URL, json={"action": "accept", "id": record["id"]})).status == 200


@pytest.mark.asyncio
async def test_cancel_and_no_second_dispatch(fixture):
    f = fixture
    f.reviewer.block = True
    async with TestClient(TestServer(f.app)) as client:
        data = await review_request(client, f)
        running = asyncio.ensure_future(client.post(URL, json=data))
        await asyncio.wait_for(f.reviewer.started.wait(), 5)
        assert f.slot._review_desk.status(f.slot.project, "codex") == "running"
        assert (await client.post(URL, json=data)).status == 409
        assert (await client.post(URL, json={"action": "stop"})).status == 200
        assert (await (await running).json())["reason"] == "stopped"
        assert len(f.reviewer.prompts) == 1
        f.reviewer.shutdown.assert_awaited_once()


@pytest.mark.asyncio
async def test_permission_denied_and_scoped_identity(fixture):
    f = fixture
    async with TestClient(TestServer(f.app)) as client:
        data = await review_request(client, f)
        assert (
            await client.post(URL, json=data, headers={"X-Internal-Secret": "internal"})
        ).status == 409
        f.slot._app = "other"
        assert (await client.post(URL, json=data)).status == 409
        f.slot._app = ""
        f.reviewer.permission = True
        res = await client.post(URL, json=data)
        assert (await res.json())["reason"] == "tool"
        f.reviewer.reject_tool.assert_awaited_once_with("r")
        assert not f.slot._review_desk.history


@pytest.mark.parametrize(
    "path",
    ["../src/file", "/tmp/file", ".env.local", ".git/config", "auth.key", "src/.npmrc"],
)
def test_no_private_or_escaped_files(fixture, path):
    with pytest.raises(review.ReviewError, match="scope"):
        review._snapshot(fixture.slot.project, "codex", [path], "")


@pytest.mark.parametrize(
    "issue", [{"line": 99}, {"line": True}, {"file": "unrelated"}, {"side": "missing"}]
)
def test_only_real_anchors(issue):
    with pytest.raises(review.ReviewError, match="invalid"):
        review._parse(json.dumps({**ANSWER, "findings": [{**NOTE, **issue}]}), {NAME: PATCH})
