"""Review Desk: two real dispatch directions, provider IO replaced with deterministic streams."""

import asyncio
import json
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from warding.acp.types import AcpEvent
from warding.dashboard import review
from warding.dashboard.chat_handlers import api_chat
from warding.harness_router import api as routing_api
from warding.harness_router import connect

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
            assert args[-4:] == ["rev-parse", "--show-toplevel", "--verify", "HEAD"]
            return 0, f"{tmp_path}\n{'a' * 40}\n", False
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
        review._desk(f.slot).notice = "auth_claude"
        running = asyncio.ensure_future(client.post(URL, json=data))
        await asyncio.wait_for(f.reviewer.started.wait(), 5)
        assert f.slot._review_desk.status(f.slot.project, "codex") == "running"
        assert (await client.post(URL, json=data)).status == 409
        assert (await client.post(URL, json={"action": "stop"})).status == 200
        assert (await (await running).json())["reason"] == "stopped"
        assert not f.slot._review_desk.status(f.slot.project, "codex")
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


@pytest.fixture
def paired(fixture, monkeypatch):
    f = fixture
    f.state = f.app["state"]
    f.state._background_tasks = set()
    f.slot.agent = "warding"
    f.marker = {"role": "user", "content": "private request"}
    f.slot.messages = [f.marker, {"role": "assistant", "content": "author only"}]
    f.head = "a" * 40
    f.names = []
    f.git_check = (0, "", False)
    f.request = SimpleNamespace(app=f.app, headers={}, get=lambda name, default: default)
    f.data = {"author": f.author.backend, "project": f.slot.project}
    previous = review._run_git_bounded

    def tracked(args, cwd, env, timeout, cap=100000):
        if "rev-parse" in args:
            assert args[-4:] == ["rev-parse", "--show-toplevel", "--verify", "HEAD"]
            return 0, f"{f.slot.project}\n{f.head}\n", False
        if "--check" in args:
            assert args[-3:] == ["HEAD", "--", NAME]
            assert {"--no-ext-diff", "--no-textconv", "--literal-pathspecs"} <= set(args)
            return f.git_check
        if "--name-only" in args:
            assert "--no-ext-diff" in args and "--no-textconv" in args
            return 0, "".join(name + "\0" for name in f.names), False
        return previous(args, cwd, env, timeout, cap)

    monkeypatch.setattr(review, "_run_git_bounded", tracked)
    return f


@pytest.mark.asyncio
@pytest.mark.parametrize(("author", "other"), [("codex", "claude"), ("claude", "codex")])
async def test_pair_one_turn(paired, author, other):
    f = paired
    f.reviewer.backend = other
    f.data["author"] = f.author.backend = author
    f.slot._harness_backend = None
    pair = await review.prepare_pair(f.request, f.slot, f.data)
    f.slot._harness_backend = author
    f.names.append(NAME)
    f.reviewer.block = True
    turn = asyncio.create_task(asyncio.sleep(0))
    pair.follow(f.state, f.slot, turn, f.marker)
    desk = f.slot._review_desk
    assert desk.status(f.slot.project, author) == "writing"
    await asyncio.wait_for(f.reviewer.started.wait(), 4)
    assert desk.status(f.slot.project, author) == "running"
    assert "private request" not in f.reviewer.prompts[0]
    assert "author only" not in f.reviewer.prompts[0]
    desk.task.cancel()
    await asyncio.gather(desk.task, return_exceptions=True)
    assert not turn.cancelled() and not desk.history
    assert desk.status(f.slot.project, author) == "stopped"
    assert desk.handoff(f.slot.project, author)["retry_revision"]
    f.reviewer.block = False
    pair.follow(f.state, f.slot, turn, f.marker)
    await desk.task
    assert desk.status(f.slot.project, author) == "ready"
    assert desk.history[0]["reviewer"] == other
    assert not f.state._background_tasks
    with pytest.raises(review.ReviewError, match="busy"):
        await review.prepare_pair(f.request, f.slot, f.data)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "case",
    [
        "blank",
        "head",
        "error",
        "stopped",
        "later",
        "replaced",
        "private",
        "moved",
        "provider",
    ],
)
async def test_pair_no_unsafe_fallback(paired, case, monkeypatch):
    f = paired
    pair = await review.prepare_pair(f.request, f.slot, f.data)
    if case != "blank":
        f.names.append(NAME)
    if case == "head":
        f.head = "b" * 40
    if case == "error":
        f.slot.messages.append({"role": "error"})
    if case == "stopped":
        f.slot.messages.append({"kind": "stop_event"})
    if case == "later":
        f.slot.messages.append({"role": "user"})
    if case == "replaced":
        f.slot._harness_backend = "claude"
    if case == "private":
        f.names.insert(0, ".env")
    if case == "provider":
        f.reviewer.start.side_effect = RuntimeError("private")
    if case == "moved":
        f.reviewer.shutdown.side_effect = lambda: f.patch.__setitem__(
            0, PATCH.replace("next.id", "prev.id")
        )
    pair.follow(f.state, f.slot, asyncio.create_task(asyncio.sleep(0)), f.marker)
    desk = f.slot._review_desk
    await desk.task
    assert not desk.history
    expected = {"blank": "unchanged", "provider": "failed"}.get(case, "check")
    assert desk.status(f.slot.project, "codex") == expected
    if case not in ("moved", "provider"):
        f.factory.assert_not_called()
    async with TestClient(TestServer(f.app)) as client:
        timing = desk.handoff(f.slot.project, "codex")
        assert timing["phase"] is None and timing["writer_failed"] == (case == "error")
        if case == "provider":
            retry = {"action": "retry", "revision": timing["retry_revision"]}
            assert retry["revision"]
            assert (await client.post(URL, json={**retry, "revision": "old"})).status == 409
            login = AsyncMock(return_value=False)
            monkeypatch.setattr(review.cli_auth, "login_status", login)
            denied = await client.post(URL, json=retry)
            assert (await denied.json())["reason"] == "auth_claude"
            login.assert_awaited_once_with("claude")
            assert not f.reviewer.prompts
            login.return_value = True
            assert (await client.post(URL, json=retry)).status == 409
            assert desk.notice == "failed"
            f.reviewer.start.side_effect = None
            f.reviewer.block = True
            cancelled = asyncio.create_task(
                review._retry(f.request, f.slot, desk, retry["revision"])
            )
            await asyncio.wait_for(f.reviewer.started.wait(), 4)
            job = desk.task
            cancelled.cancel()
            with pytest.raises(asyncio.CancelledError):
                await cancelled
            assert job.cancelled() and not desk.task and desk.notice == "stopped"
            assert not desk.history and desk.checkpoint
            f.reviewer.block = False
            f.git_check = (2, f"{NAME}:12: trailing whitespace.\n+private", False)
            assert (await client.post(URL, json=retry)).status == 200
            assert desk.history[0]["summary"].startswith(f"git diff --check HEAD: {NAME}:12\n")
            assert desk.history[0]["revision"] == retry["revision"]
            assert not desk.checkpoint and len(f.reviewer.prompts) == 2
            assert (await client.post(URL, json=retry)).status == 409
        else:
            assert timing["retry_revision"] is None
        assert (await client.post(URL, json={"action": "dismiss"})).status == 200
    assert not desk.notice


def diff(lines, removed=0, header=True):
    top = "diff --git a/x b/x\n--- a/x\n+++ b/x\n" if header else ""
    body = "".join(f"+{n}\n" for n in lines) + "-old\n" * removed
    return f"{top}@@ -1,{removed} +1,{len(lines)} @@\n{body}"


def lines(count):
    return [f"v{n} = {n}" for n in range(count)]


@pytest.mark.parametrize(
    ("files", "expected"),
    [
        ({"README.md": diff(lines(200)), "docs/a.rst": diff(lines(200))}, ""),
        ({"test/test_a.py": diff(lines(200)), "web/a.test.ts": diff(lines(80))}, ""),
        ({"src/a.py": diff(lines(5), removed=3)}, ""),
        ({"src/a.py": diff(lines(30), removed=29)}, ""),
        ({"src/a.py": diff(lines(30), removed=30)}, "size"),
        ({"src/a.py": diff(lines(59), header=False)}, ""),
        ({"src/a.py": diff(lines(60))}, "size"),
        ({"src/a.py": diff(lines(70) + ["", "  "])}, "size"),
        ({"src/a.py": diff(lines(1)), "web/b.ts": diff(lines(1))}, "breadth"),
        ({"src/a.py": diff(lines(1)), "docs/b.md": diff(lines(1))}, ""),
        ({"src/auth/session.py": diff(lines(1))}, "risk"),
        ({"src/payments.py": diff(lines(1))}, "risk"),
        ({"db/migrations/001.sql": diff(lines(1))}, "risk"),
        ({"src/harness_router/x.py": diff(lines(1))}, "risk"),
        ({"src/a.py": diff(["token = os.environ['SECRET']"])}, "risk"),
        ({"src/a.py": diff(["shutil.rmtree(path)"])}, "risk"),
        ({"src/a.py": diff(["path.unlink()"])}, "risk"),
        ({"src/a.py": diff(["run('rm -rf build')"])}, "risk"),
        ({"src/a.py": diff(["DELETE FROM jobs"])}, "risk"),
        ({"src/a.py": diff(["author = name"])}, ""),
        ({"src/a.py": diff(["isAuthor = true", "authorName = x"])}, ""),
        ({"src/routes.ts": "@@ -1,1 +1,0 @@\n-requireAuth(req)\n"}, "risk"),
        ({"src/a.ts": diff(["const isAuthorized = ok"])}, "risk"),
        ({"src/a.ts": diff(["loadApiKey()"])}, "risk"),
        (
            {"src/oauth/callback.py": "@@ -1,1 +1,1 @@\n-return verify(state)\n+return True\n"},
            "risk",
        ),
        ({"src/a.py": diff(["token = oauth2_client()"])}, "risk"),
        ({"src/gallery.py": diff(["photos.remove(photo)"])}, ""),
        ({"src/gallery.py": diff(["os.remove(path)"])}, "risk"),
        ({"src/gallery.py": diff(["self.os.remove(x)", "myos.remove(x)"])}, ""),
        ({"src/__snapshots__/billing.test.ts.snap": diff(["secret"])}, ""),
        ({"src/billing.snap": diff(["secret"])}, ""),
        ({"src/jobs.py": diff(["DELETE", "FROM jobs"])}, "risk"),
        ({"src/jobs.py": "@@ -1,2 +1,0 @@\n-DELETE\n-  FROM jobs\n"}, "risk"),
        ({"src/jobs.py": "@@ -1,3 +1,3 @@\n+DELETE\n x = 1\n+FROM jobs\n"}, ""),
        ({"src/jobs.py": "@@ -1,2 +1,1 @@\n-DELETE\n+x = 1\n-FROM jobs\n"}, "risk"),
        ({"billing/tests.py": diff(["secret = 1"])}, ""),
        ({"billing/test.py": diff(["password = 1"])}, ""),
        ({"billing/payment_tests.py": diff(["secret = 1"])}, ""),
        ({"docs/auth.md": diff(["password"]), "test/test_auth.py": diff(["secret"])}, ""),
        ({"src/a.py": diff(lines(2), header=False), "src/b.py": diff(["secret"])}, "risk"),
    ],
)
def test_escalation_policy(files, expected):
    assert review._escalation(files) == expected


def test_diff_headers_do_not_count():
    patch = "diff --git a/x b/x\n--- a/x\n+++ b/x\n" * 80 + diff(lines(3), header=False)
    assert review._escalation({"src/a.py": patch}) == ""


@pytest.mark.parametrize("mode", ["manual", "force", "", "AUTO", ["auto"], 1])
@pytest.mark.asyncio
async def test_unknown_pair_mode_refused(paired, mode):
    f = paired
    with pytest.raises(review.ReviewError, match="unavailable"):
        await review.prepare_pair(f.request, f.slot, {**f.data, "mode": mode})


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("case", "notice"), [("clean", "small"), ("whitespace", "check"), ("saved", "check")]
)
async def test_auto_small_skips_without_reviewer(paired, monkeypatch, case, notice):
    f = paired
    if case == "whitespace":
        f.git_check = (2, "", False)
    elif case == "saved":
        check = review._diff_check

        def save_during_check(project, paths):
            f.patch[0] = PATCH.replace("next.id", "password")
            return check(project, paths)

        monkeypatch.setattr(review, "_diff_check", save_during_check)
    pair = await review.prepare_pair(f.request, f.slot, {**f.data, "mode": "auto"})
    f.names.append(NAME)
    pair.follow(f.state, f.slot, asyncio.create_task(asyncio.sleep(0)), f.marker)
    desk = f.slot._review_desk
    await desk.task
    assert desk.notice == notice and desk.status(f.slot.project, "codex") == notice
    assert not desk.history
    f.factory.assert_not_called()
    assert not f.reviewer.prompts


@pytest.mark.asyncio
@pytest.mark.parametrize("auto", [True, False])
async def test_reason_only_on_auto_escalation(paired, auto):
    f = paired
    f.patch[0] = PATCH.replace("next.id", "password")
    data = {**f.data, "mode": "auto"} if auto else f.data
    pair = await review.prepare_pair(f.request, f.slot, data)
    f.names.append(NAME)
    pair.follow(f.state, f.slot, asyncio.create_task(asyncio.sleep(0)), f.marker)
    desk = f.slot._review_desk
    await desk.task
    assert desk.status(f.slot.project, "codex") == "ready"
    assert desk.history[0].get("reason") == ("risk" if auto else None)
    assert "risk" not in f.reviewer.prompts[0]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("git_check", "warning"),
    [
        ((0, "", False), ""),
        ((2, f"{NAME}:13: trailing whitespace.\n+private source  \n", False), f"{NAME}:13"),
        ((2, f"other.ts:7: trailing whitespace.\n+{NAME}:13: private source\n", False), "2"),
        ((2, f"{NAME}:13: truncated", True), "?"),
        ((128, "private diagnostic", False), "?"),
    ],
)
@pytest.mark.parametrize("preheat", [False, True])
async def test_auto_manual_small_diff_still_reviews(paired, git_check, warning, preheat):
    f = paired
    f.git_check = git_check
    pair = await review.prepare_pair(f.request, f.slot, f.data)
    release = asyncio.Event()
    turn = asyncio.create_task(release.wait())
    pair.follow(f.state, f.slot, turn, f.marker)
    desk = f.slot._review_desk
    try:
        await asyncio.sleep(0)
        warm = desk.warm
        warm.anticipate("Compare src/a.py and src/b.py")
        warm.anticipate("Edit only src/a.py. src/b.py must remain untouched.")
        warm.anticipate("Inspect without changing anything. Update src/a.py and src/b.py.")
        warm.anticipate("Write a summary of src/a.py and src/b.py")
        warm.anticipate("Update docs/guide.md with examples from src/a.py and src/b.py")
        warm.anticipate("Update src/a.py and src/b.py. Do not make changes.")
        warm.anticipate("Update src/a.py and src/b.py. Read only.")
        warm.anticipate("Edit src/a.py, src/a.py, docs/b.md and test/b.py")
        assert warm.task is None
        if preheat:
            f.state.sessions.cold_start = Mock(return_value=nullcontext())
            f.state.sessions._discard_pool_provider = AsyncMock()
            f.reviewer.is_process_alive = Mock(return_value=True)
            warm.anticipate("Fix the parser. Limit edits to `src/a.py` and `src/b.py`.")
            warm.approved()
            assert await asyncio.wait_for(warm.task, 4) is f.reviewer
            assert not f.reviewer.prompts and not warm.probe
        f.names.append(NAME)
    finally:
        release.set()
        await desk.task
    if preheat:
        f.state.sessions._discard_pool_provider.assert_awaited_once()
    f.factory.assert_called_once()
    assert len(f.reviewer.prompts) == 1
    assert f.slot._review_desk.history and "reason" not in f.slot._review_desk.history[0]
    result = f.slot._review_desk.history[0]
    prefix = f"git diff --check HEAD: {warning}\n" if warning else ""
    assert result["summary"] == prefix + ANSWER["summary"]
    assert result["findings"] == ANSWER["findings"]
    assert "private source" not in f.reviewer.prompts[0]


@pytest.mark.asyncio
async def test_dirty_start_auto_checks_and_force_refuses(paired):
    f = paired
    f.names.append(NAME)
    with pytest.raises(review.ReviewError, match="changed"):
        await review.prepare_pair(f.request, f.slot, f.data)
    f.patch[0] = PATCH.replace("next.id", "password")
    pair = await review.prepare_pair(f.request, f.slot, {**f.data, "mode": "auto"})
    assert pair.dirty
    pair.follow(f.state, f.slot, asyncio.create_task(asyncio.sleep(0)), f.marker)
    desk = f.slot._review_desk
    await desk.task
    assert desk.status(f.slot.project, "codex") == "check" and not desk.history
    f.factory.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("auto", [True, False])
async def test_superseded_turn_never_reports_unchanged(paired, monkeypatch, auto):
    f = paired
    data = {**f.data, "mode": "auto"} if auto else f.data
    pair = await review.prepare_pair(f.request, f.slot, data)
    original = review._tracked

    def superseded(project):
        f.slot.messages.append({"role": "user"})
        return original(project)

    monkeypatch.setattr(review, "_tracked", superseded)
    pair.follow(f.state, f.slot, asyncio.create_task(asyncio.sleep(0)), f.marker)
    desk = f.slot._review_desk
    await desk.task
    assert desk.notice == "check" and not desk.history
    f.factory.assert_not_called()


@pytest.mark.asyncio
async def test_pair_refusals_never_dispatch_or_queue(paired, monkeypatch, tmp_path):
    f = paired
    url = "/api/chat?ws=1"
    body = {"slot": "alpha", "message": "Task", "pair": f.data}
    before = list(f.slot.messages)
    # Never consult a developer's accounts during a refusal test.
    auth = review.cli_auth
    monkeypatch.setattr(auth.shutil, "which", lambda name: "/test/" + name)
    result = SimpleNamespace(returncode=0, stdout="", stderr="Logged in using ChatGPT")
    signed_out = SimpleNamespace(returncode=1, stdout='{"loggedIn":false}', stderr="")

    def status(argv, **options):
        assert options["timeout"] > 0 and options["capture_output"]
        assert argv[0] == "sandbox" and options["env"] == {"LANG": "C"}
        return result if argv[1] == "/test/codex" else signed_out

    for key in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("SECRET_TEST_KEY", "should not be forwarded")

    def wrap(argv, *, mode, strip_python_env, env):
        assert mode == "strict" and strip_python_env
        assert "SECRET_TEST_KEY" not in env
        return ["sandbox", *argv], {"LANG": "C"}, str(tmp_path / argv[0].split("/")[-1])

    monkeypatch.setattr(auth, "sandboxed_spawn_argv", wrap)
    monkeypatch.setattr(auth, "run_limited", status)
    async with TestClient(TestServer(f.app)) as client:
        assert (await (await client.post(url, json=body)).json())["reason"] == "auth_claude"
        signed_out.stdout, signed_out.returncode = '{"loggedIn":true}', 0
        result.stderr, result.returncode = "Not logged in", 1
        assert (await (await client.post(url, json=body)).json())["reason"] == "auth_codex"
        result.stderr, result.returncode = "Logged in using ChatGPT", 0

        def timeout(*args, **kwargs):
            raise auth.subprocess.TimeoutExpired("status", 6)

        monkeypatch.setattr(auth, "run_limited", timeout)
        probe = await connect.probe_harness("claude", installed=True)
        assert probe.status == "timeout"
        monkeypatch.setattr(
            routing_api,
            "_harnesses_payload",
            lambda: {
                "harnesses": [{"harness": "claude", "probe": {"status": "connected"}}],
                "chat": {"choices": [{"id": "claude", "status": "connected"}]},
            },
        )
        view = json.loads((await routing_api.api_harnesses(f.request)).body)
        assert view["harnesses"][0]["probe"]["status"] == "timeout"
        assert view["chat"]["choices"][0]["status"] == "timeout"
        refused = await client.post(url, json=body)
        assert refused.status == 409 and (await refused.json())["reason"] == "login_timeout"
        monkeypatch.setattr(auth, "run_limited", status)
        signed_out.stdout = "unsupported"
        assert await auth.login_status("claude") is None
        signed_out.stdout = '{"loggedIn":true}'
        with monkeypatch.context() as slow:
            slow.setattr(review, "_PAIR_GIT_SECONDS", 0)
            refused = await client.post(url, json=body)
            assert refused.status == 409 and (await refused.json())["reason"] == "project_timeout"
        with monkeypatch.context() as slow:
            slow.setattr(review, "_PAIR_LOGIN_SECONDS", 0.02)

            async def stalled(agent):
                await asyncio.Event().wait()

            slow.setattr(auth, "login_status", stalled)
            refused = await client.post(url, json=body)
            assert refused.status == 409 and (await refused.json())["reason"] == "login_timeout"
        assert not f.slot.running and f.slot.messages == before
        for extra in (
            {"steer": True},
            {"review_fix": {}},
            {"pair": None},
            {"meta": {"origin": "widget"}},
        ):
            assert (await client.post(url, json={**body, **extra})).status == 409
        f.names.append(NAME)
        assert (await client.post(url, json=body)).status == 409
        f.names.clear()
        f.slot.running = True
        assert (await client.post(url, json=body)).status == 409
        f.slot.running = False
        f.head = ""
        assert (await client.post(url, json=body)).status == 409
    f.factory.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("preheat", [False, True])
async def test_cancelling_pair_keeps_author_running(paired, preheat):
    f = paired
    pair = await review.prepare_pair(f.request, f.slot, f.data)
    release = asyncio.Event()
    turn = asyncio.create_task(release.wait())
    pair.follow(f.state, f.slot, turn, f.marker)
    await asyncio.sleep(0)
    job = f.slot._review_desk.task
    if preheat:
        f.state.sessions.cold_start = Mock(return_value=nullcontext())
        f.state.sessions._discard_pool_provider = AsyncMock()
        warm = f.slot._review_desk.warm
        warm.anticipate("Edit src/a.py, src/b.py")
        assert await asyncio.wait_for(warm.task, 4) is f.reviewer
    job.cancel()
    await asyncio.gather(job, return_exceptions=True)
    assert not turn.done()
    assert not f.slot._review_desk.task
    release.set()
    await turn
    if preheat:
        f.state.sessions._discard_pool_provider.assert_awaited_once()
        assert not f.reviewer.prompts
    else:
        f.factory.assert_not_called()
