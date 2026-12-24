"""Delivery plan, evidence and local workspace invariants."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import Mock

import pytest

from warding import delivery, git_coord
from warding.task_models import Project, Task, TaskStatus

_BRIEF = {"goal": "Add export", "acceptance": "CSV has a header row"}
_STAGES = ["plan", "implement", "test", "review", "docs"]


def _plan(**extra: object) -> tuple[str, list[Task]]:
    return delivery.delivery_plan(json.dumps({**_BRIEF, **extra}))


def _project(**fields: object) -> Project:
    return Project(spec_path="", spec_content="", **fields)


def _task(**fields: object) -> Task:
    return Task(**{"index": 1, "title": "Stage", "description": "Do it", **fields})


@pytest.mark.parametrize(
    "text",
    [
        None,
        "not json",
        "[]",
        " " * 16001,
        '{"goal": "a", "goal": "b", "acceptance": "c"}',
        json.dumps({**_BRIEF, "extra": "no"}),
        json.dumps({"acceptance": "c"}),
        json.dumps({"goal": "g"}),
        json.dumps({**_BRIEF, "goal": "  "}),
        json.dumps({**_BRIEF, "acceptance": "\n"}),
        json.dumps({**_BRIEF, "goal": 1}),
        json.dumps({**_BRIEF, "goal": "x" * 801}),
        json.dumps({**_BRIEF, "acceptance": "x" * 801}),
        json.dumps({**_BRIEF, "checks": "x" * 221}),
        json.dumps({**_BRIEF, "goal": "\ud800"}),
        json.dumps({**_BRIEF, "fix": "true"}),
        json.dumps({**_BRIEF, "observe": 1}),
    ],
)
def test_invalid_brief_is_rejected(text: str) -> None:
    with pytest.raises(ValueError):
        delivery.delivery_plan(text)


def test_parser_recursion_is_reported_as_invalid_input(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(delivery.json, "loads", Mock(side_effect=RecursionError))
    with pytest.raises(ValueError):
        delivery.delivery_plan("{}")


def test_text_fields_accept_their_limits() -> None:
    request, _ = _plan(goal="g" * 800, acceptance="a" * 800, checks="c" * 220)
    for value in ("g" * 800, "a" * 800, "c" * 220):
        assert value in request


@pytest.mark.parametrize("fix", [False, True])
@pytest.mark.parametrize("observe", [False, True])
def test_plan_is_sequential_and_only_observation_needs_approval(fix: bool, observe: bool) -> None:
    request, tasks = _plan(fix=fix, observe=observe, checks="run the e2e suite")

    assert [t.kind for t in tasks] == _STAGES + (["review"] if observe else [])
    assert [t.index for t in tasks] == list(range(1, len(tasks) + 1))
    assert [t.depends_on for t in tasks] == [[]] + [[i] for i in range(1, len(tasks))]
    assert all(t.status == TaskStatus.PENDING for t in tasks)
    gated = [t.index for t in tasks if t.requires_approval]
    assert gated == [t.index for t in tasks if t.force_approval]
    assert gated == ([len(tasks)] if observe else [])
    for value in (*_BRIEF.values(), "run the e2e suite"):
        assert value in request


def test_defect_fix_plans_differently_from_new_work() -> None:
    assert _plan(fix=True)[1][0].title != _plan()[1][0].title


def test_handoff_carries_only_bounded_reports_of_earlier_passed_stages() -> None:
    tasks = [
        _task(index=1, title="one", status=TaskStatus.PASSED, result="é" * 2500),
        _task(index=2, title="two", status=TaskStatus.FAILED, result="failed"),
        _task(index=3, title="three"),
        _task(index=4, title="four", status=TaskStatus.PASSED, result="later"),
    ]
    context = delivery.stage_context(_project(tasks=tasks), tasks[2])

    assert json.loads(context.split("\n")[1]) == [{"stage": "one", "report": "é" * 2000}]


@pytest.mark.parametrize("kind", _STAGES)
def test_positive_handoff_with_tool_use_passes(kind: str) -> None:
    task = _task(kind=kind, result="  ran it, exit 0\nDELIVERY:PASS\n")

    assert delivery.stage_error(task, used_tool=True) == ""
    assert task.result == "ran it, exit 0"


@pytest.mark.parametrize("kind", _STAGES)
def test_only_working_stages_require_tool_use(kind: str) -> None:
    result = "report\nDELIVERY:PASS"
    task = _task(kind=kind, result=result)
    error = delivery.stage_error(task, used_tool=False)

    if kind in ("implement", "test", "review"):
        assert error
        assert task.result == result
    else:
        assert error == ""


@pytest.mark.parametrize(
    "result",
    [
        "",
        "DELIVERY:PASS",
        "  \nDELIVERY:PASS",
        "evidence",
        "evidence\nDELIVERY:BLOCKED",
        "DELIVERY:BLOCKED\nevidence\nDELIVERY:PASS",
        "evidence\nDELIVERY:PASS\ntrailing text",
        "evidence\ndelivery:pass",
        "evidence DELIVERY:PASS",
    ],
)
def test_blocked_or_invalid_outcome_stops_delivery(result: str) -> None:
    task = _task(kind="docs", result=result)

    assert delivery.stage_error(task, used_tool=True)
    assert task.result == result


def test_long_evidence_is_bounded_keeping_both_ends() -> None:
    task = _task(result="HEAD" + "x" * 5000 + "TAIL\nDELIVERY:PASS")

    assert delivery.stage_error(task, used_tool=True) == ""
    assert len(task.result) <= 2000
    assert task.result.startswith("HEAD")
    assert task.result.endswith("TAIL")


@pytest.mark.parametrize("size,truncated", [(8000, False), (8001, True)])
def test_review_payload_bounds_the_diff_and_says_so(size: int, truncated: bool) -> None:
    run = _project(original_input="the brief")
    task = _task(result="the evidence")
    prompt = delivery.review_prompt(run, task, "d" * size)
    payload = json.loads(prompt.rsplit("\n", 1)[1])

    assert payload == {
        "brief": "the brief",
        "stage": "Stage",
        "requirements": "Do it",
        "evidence": "the evidence",
        "stage_diff": "d" * 8000,
        "truncated": truncated,
    }


class _FakeGit:
    """In-memory stand-in for the git calls made while opening a workspace."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.branches = {str(root): "main"}
        self.common = {str(root): "repo/.git"}
        self.added: list[str] = []

    async def is_repo(self, path: str) -> bool:
        return path in self.branches

    async def git(self, work_dir: str, *args: str) -> str:
        if work_dir not in self.branches:
            raise RuntimeError("not a git repository")
        if args == ("rev-parse", "--abbrev-ref", "HEAD"):
            return self.branches[work_dir] + "\n"
        if args == ("rev-parse", "--show-toplevel"):
            return f"{self.root}\n"
        if args[-1] == "--git-common-dir":
            return self.common[work_dir] + "\n"
        assert args[:2] == ("worktree", "add"), args
        _, _, path, _, branch = args
        self.add_worktree(Path(path), branch)
        self.added.append(path)
        return ""

    def add_worktree(self, path: Path, branch: str, common: str = "repo/.git") -> None:
        path.mkdir(parents=True)
        (path / ".git").write_text("gitdir: elsewhere\n", encoding="utf-8")
        self.branches[str(path)] = branch
        self.common[str(path)] = common


@pytest.fixture
def fake_git(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> _FakeGit:
    root = tmp_path.resolve() / "repo"
    root.mkdir()
    fake = _FakeGit(root)
    monkeypatch.setattr(git_coord, "_git", fake.git)
    monkeypatch.setattr(git_coord, "_is_git_repo", fake.is_repo)
    return fake


def _fresh_run(work_dir: Path) -> Project:
    return _project(task_id="abc", work_dir=str(work_dir))


def _worktree(fake: _FakeGit) -> Path:
    return fake.root.parent / ".warding-work" / "abc"


@pytest.mark.asyncio
async def test_crash_after_worktree_creation_recovers_it(fake_git: _FakeGit) -> None:
    first = _fresh_run(fake_git.root)
    await delivery.open_workspace(first)
    recovered = _fresh_run(fake_git.root)
    await delivery.open_workspace(recovered)

    assert fake_git.added == [str(_worktree(fake_git))]
    assert recovered.work_dir == first.work_dir == str(_worktree(fake_git))
    assert recovered.branch_name == first.branch_name == "warding/task/abc"
    assert recovered.base_branch == "main"


@pytest.mark.asyncio
async def test_saved_branch_resumes_without_a_new_worktree(fake_git: _FakeGit) -> None:
    run = _fresh_run(fake_git.root)
    await delivery.open_workspace(run)
    await delivery.open_workspace(run)

    assert fake_git.added == [run.work_dir]


@pytest.mark.parametrize("actual", ["main", None])
@pytest.mark.asyncio
async def test_resume_refuses_a_different_or_missing_branch(
    fake_git: _FakeGit, actual: str | None
) -> None:
    run = _fresh_run(fake_git.root)
    await delivery.open_workspace(run)
    if actual is None:
        del fake_git.branches[run.work_dir]
    else:
        fake_git.branches[run.work_dir] = actual

    with pytest.raises(ValueError):
        await delivery.open_workspace(run)
    assert len(fake_git.added) == 1


@pytest.mark.parametrize(
    "branch,common",
    [("warding/task/other", "repo/.git"), ("warding/task/abc", "foreign/.git")],
)
@pytest.mark.asyncio
async def test_recovery_refuses_a_worktree_it_does_not_own(
    fake_git: _FakeGit, branch: str, common: str
) -> None:
    fake_git.add_worktree(_worktree(fake_git), branch, common)
    run = _fresh_run(fake_git.root)

    with pytest.raises(ValueError):
        await delivery.open_workspace(run)
    assert (run.work_dir, run.branch_name) == (str(fake_git.root), "")


@pytest.mark.asyncio
async def test_recovery_refuses_a_directory_that_is_not_a_linked_worktree(
    fake_git: _FakeGit,
) -> None:
    (_worktree(fake_git) / ".git").mkdir(parents=True)

    with pytest.raises(ValueError):
        await delivery.open_workspace(_fresh_run(fake_git.root))


@pytest.mark.asyncio
async def test_recovery_refuses_a_redirected_worktree(fake_git: _FakeGit) -> None:
    target = fake_git.root.parent / "elsewhere"
    fake_git.add_worktree(target, "warding/task/abc")
    _worktree(fake_git).parent.mkdir()
    try:
        _worktree(fake_git).symlink_to(target, target_is_directory=True)
    except OSError:
        pytest.skip("symlinks are unavailable on this host")

    with pytest.raises(ValueError):
        await delivery.open_workspace(_fresh_run(fake_git.root))


@pytest.mark.asyncio
async def test_non_git_folder_runs_in_place(fake_git: _FakeGit, tmp_path: Path) -> None:
    run = _fresh_run(tmp_path)
    await delivery.open_workspace(run)
    assert not run.git_enabled

    await delivery.open_workspace(run)
    assert (run.work_dir, run.branch_name, fake_git.added) == (str(tmp_path), "", [])


@pytest.mark.asyncio
async def test_missing_in_place_workspace_is_refused(tmp_path: Path) -> None:
    run = _project(git_enabled=False, work_dir=str(tmp_path / "gone"))

    with pytest.raises(ValueError):
        await delivery.open_workspace(run)


@pytest.mark.asyncio
async def test_compare_tracks_saved_ranges_without_editing_the_checkout(tmp_path, monkeypatch):
    import subprocess
    from types import SimpleNamespace

    from warding.dashboard.handlers.taskrunner import api_taskrunner_changes
    from warding.taskrunner import TaskRunner

    root = tmp_path / "repo"
    root.mkdir()
    work = tmp_path / ".warding-work" / "cart"
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(tmp_path / "empty-gitconfig"))

    def git(*args: str, cwd=root) -> str:
        return subprocess.run(
            ["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid", *args],
            cwd=cwd,
            capture_output=True,
            check=True,
            encoding="utf-8",
        ).stdout.strip()

    git("init", "-q", "-b", "main")
    git("commit", "-q", "--allow-empty", "-m", "original")
    start = git("rev-parse", "HEAD")
    branch = "warding/task/cart"
    git("worktree", "add", "-q", "-b", branch, str(work))
    (work / "cart.py").write_text("old\n")
    git("add", "cart.py", cwd=work)
    git("commit", "-qm", "implementation", cwd=work)
    from warding.providers.acp import (
        _clear_cli_overlay_effort,
        _write_cli_overlay,
        _write_tool_search_overlay,
    )

    _write_cli_overlay(work, "model", "high")
    _write_tool_search_overlay(work, True)
    assert not (work / ".kiro").exists()
    settings = work / ".kiro" / "settings" / "cli.json"
    settings.parent.mkdir(parents=True)
    existing = '{"chat.modelDefaults":{"model":{"effort":"low"}}}'
    settings.write_text(existing)
    _write_cli_overlay(work, "model", "high")
    _write_tool_search_overlay(work, True)
    _clear_cli_overlay_effort(work, "model")
    assert settings.read_text() == existing
    settings.unlink()
    verified = git("rev-parse", "HEAD", cwd=work)
    (work / "cart.py").write_text("new\nmore\n")
    git("commit", "-qam", "after verification", cwd=work)
    last = git("rev-parse", "HEAD", cwd=work)
    runner = TaskRunner(sessions=Mock(), auto_test=False, work_dir=tmp_path)
    runner._runs["cart"] = _project(
        task_id="cart",
        source="delivery",
        status="completed",
        work_dir=str(work),
        branch_name=branch,
        tasks=[
            _task(
                index=1,
                kind="implement",
                status=TaskStatus.PASSED,
                checkpoint_base=start,
                checkpoint_head=verified,
            ),
            _task(
                index=2,
                kind="test",
                status=TaskStatus.PASSED,
                checkpoint_base=verified,
                checkpoint_head=verified,
            ),
            _task(
                index=3,
                kind="review",
                status=TaskStatus.PASSED,
                checkpoint_base=verified,
                checkpoint_head=last,
            ),
        ],
    )
    runner._persist_runs()
    restored = TaskRunner(sessions=Mock(), auto_test=False, work_dir=tmp_path)
    run = restored._runs["cart"]
    assert restored.status()["runs"][0]["task_details"][2]["checkpoint_head"] == last

    async def compare(stage):
        req = SimpleNamespace(
            app={"state": SimpleNamespace(task_runner=restored)},
            match_info={"task_id": "cart"},
            query={"stage": stage},
        )
        result = await api_taskrunner_changes(req)
        return result.status, json.loads(result.text)

    from warding.dashboard.handlers import files

    # CI may not provide an OS sandbox. Exercise refusal, then run the real
    # bounded Git reader only against the linked fixture created above.
    monkeypatch.setattr(files, "sandboxed_spawn_argv", Mock(side_effect=RuntimeError("no sandbox")))
    status, unavailable = await compare("all")
    assert status == 409 and unavailable["code"] == "comparison_unavailable"

    def fixture_git(args, *, mode, env):
        assert args[0] == "git" and mode == "strict"
        assert not any(arg in args for arg in ["commit", "add", "reset", "checkout"])
        return args, env, None

    monkeypatch.setattr(files, "sandboxed_spawn_argv", fixture_git)
    status, full = await compare("all")
    assert status == 200
    assert full == {
        "base": start,
        "head": last,
        "dirty": False,
        "files": [{"path": "cart.py", "added": 2, "removed": 0}],
    }
    assert (await compare("2"))[1]["files"] == []
    since = (await compare("since"))[1]
    assert since["base"] == verified and since["head"] == last
    assert since["files"] == [{"path": "cart.py", "added": 2, "removed": 1}]
    assert (await compare("3"))[1] == since
    first = run.tasks[0]
    first.review_base, first.checkpoint_base = start, verified
    assert (await compare("all"))[1] == full
    assert (await compare("1"))[1]["files"] == []
    first.review_base, first.checkpoint_base = "", start
    (work / "scratch").write_text("not committed\n")
    assert (await compare("all"))[1] == {**full, "dirty": True}
    assert (await compare("HEAD"))[0] == 400
    run.tasks[1].status = TaskStatus.FAILED
    assert (await compare("since"))[0] == 409
    run.tasks[0].checkpoint_base = "HEAD~2"
    assert (await compare("all"))[0] == 409
    run.tasks[0].checkpoint_base = start
    git("switch", "-q", "-c", "other", cwd=work)
    assert (await compare("all"))[0] == 409
    run.tasks = []
    assert (await compare("all"))[0] == 409
    run.source = "text"
    assert (await compare("all"))[0] == 404
    assert git("status", "--porcelain") == ""
    assert git("rev-parse", "HEAD") == start
    assert (work / "scratch").read_text() == "not committed\n"


@pytest.mark.asyncio
@pytest.mark.parametrize("source,expected", [("delivery", False), ("text", True)])
async def test_no_routed_review_verdict_never_approves_delivery(monkeypatch, source, expected):
    from unittest.mock import AsyncMock

    from warding import task_executor

    monkeypatch.setattr(task_executor, "_lanes_for", lambda harness: [])
    route = Mock(pick=AsyncMock(return_value=None), failed=AsyncMock(return_value=False))
    monkeypatch.setattr(task_executor, "StepRoute", Mock(return_value=route))
    sessions = Mock(
        open_task_session=AsyncMock(side_effect=RuntimeError("reviewer down")), reset=AsyncMock()
    )
    run = _project(route_steps=True, source=source, task_id="review")
    task = _task()
    assert await task_executor.self_review(run, task, sessions, "default") is expected
    route.failed.assert_awaited_once()
    if source == "delivery":
        assert "unavailable" in task.error


@pytest.mark.asyncio
async def test_failed_review_retries_from_original_commit_after_reload(tmp_path, monkeypatch):
    from unittest.mock import AsyncMock

    from warding import task_executor
    from warding.taskrunner import TaskRunner

    before, after = "1" * 40, "2" * 40
    run = _project(
        task_id="resume",
        status="running",
        source="delivery",
        work_dir=str(tmp_path),
        branch_name="warding/task/resume",
        route_steps=False,
        tasks=[_task(kind="implement")],
    )
    runner = TaskRunner(sessions=Mock(), auto_test=False, work_dir=tmp_path)
    runner._runs[run.task_id] = run
    monkeypatch.setattr(delivery, "verify_workspace", AsyncMock())
    git = AsyncMock(side_effect=[before, after])
    monkeypatch.setattr(git_coord, "_git", git)
    monkeypatch.setattr(git_coord, "commit_step", AsyncMock(side_effect=[after, ""]))

    async def write(run, task, *args, **kwargs):
        stored = TaskRunner(sessions=Mock(), auto_test=False, work_dir=tmp_path)
        assert stored._runs["resume"].tasks[0].checkpoint_base == before
        return True

    monkeypatch.setattr(task_executor, "execute_task", write)
    bases = []

    async def review(run, task, *args, stage_base, **kwargs):
        bases.append(stage_base)
        if len(bases) == 1:
            task.error = "Independent review unavailable. Retry this stage."
            return False
        return True

    monkeypatch.setattr(task_executor, "self_review", review)

    async def execute(runner):
        run = runner._runs["resume"]
        return await task_executor.execute_single_task(
            run,
            run.tasks[0],
            "resume",
            Mock(),
            None,
            "default",
            AsyncMock(),
            None,
            None,
            False,
            None,
            tmp_path,
            Mock(),
            AsyncMock(),
            persist=runner._apersist_runs,
        )

    assert not await execute(runner)
    await runner._apersist_runs()
    resumed = TaskRunner(sessions=Mock(), auto_test=False, work_dir=tmp_path)
    assert resumed._runs["resume"].tasks[0].checkpoint_head == after
    assert await execute(resumed)
    assert bases == [before, before]
    assert resumed._runs["resume"].tasks[0].checkpoint_head == after


@pytest.mark.asyncio
@pytest.mark.parametrize("routed", [False, True])
@pytest.mark.parametrize("request_tool", [False, True])
async def test_delivery_review_verdict_requires_tool_free_turn(monkeypatch, routed, request_tool):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from warding import task_executor
    from warding.providers.base import (
        EVENT_COMPLETE,
        EVENT_PERMISSION_REQUEST,
        EVENT_TEXT_CHUNK,
        LLMEvent,
    )

    async def stream(_message):
        if request_tool:
            yield LLMEvent(kind=EVENT_PERMISSION_REQUEST, title="Read", request_id="one")
        yield LLMEvent(kind=EVENT_TEXT_CHUNK, text='{"ok": true}')
        yield LLMEvent(kind=EVENT_COMPLETE)

    client = Mock(stream=stream, approve_tool=AsyncMock(), reject_tool=AsyncMock())
    route = Mock(
        pick=AsyncMock(return_value=SimpleNamespace(harness="codex", model="m")),
        succeeded=AsyncMock(),
        failed=AsyncMock(return_value=False),
    )
    monkeypatch.setattr(task_executor, "_lanes_for", lambda harness: [])
    monkeypatch.setattr(task_executor, "StepRoute", Mock(return_value=route))
    monkeypatch.setattr("warding.model_router.routing.apply_role_model", AsyncMock())
    sessions = Mock(open_task_session=AsyncMock(return_value=(client,)), reset=AsyncMock())
    run = _project(route_steps=routed, source="delivery", task_id="review")
    task = _task()
    assert await task_executor.self_review(run, task, sessions, "default") is not request_tool
    client.approve_tool.assert_not_awaited()
    if request_tool:
        client.reject_tool.assert_awaited_once_with("one")
        route.succeeded.assert_not_awaited()
        assert "unavailable" in task.error
    elif routed:
        route.succeeded.assert_awaited_once()


@pytest.mark.asyncio
async def test_replaying_earlier_stage_separates_new_delta_from_review_scope(tmp_path, monkeypatch):
    from unittest.mock import AsyncMock

    from warding import task_executor
    from warding.taskrunner import TaskRunner

    initial, verified, latest = "1" * 40, "2" * 40, "3" * 40
    runner = TaskRunner(sessions=Mock(), auto_test=False, work_dir=tmp_path)
    runner._runs["repeat"] = _project(
        task_id="repeat",
        status="failed",
        source="delivery",
        work_dir=str(tmp_path),
        branch_name="warding/task/repeat",
        route_steps=False,
        tasks=[
            _task(
                index=1,
                kind="implement",
                status=TaskStatus.PASSED,
                checkpoint_base=initial,
                checkpoint_head=verified,
            ),
            _task(
                index=2,
                kind="test",
                status=TaskStatus.FAILED,
                checkpoint_base=verified,
                checkpoint_head=latest,
            ),
        ],
    )
    monkeypatch.setattr(delivery, "open_workspace", AsyncMock())
    monkeypatch.setattr(delivery, "verify_workspace", AsyncMock())
    monkeypatch.setattr(runner, "_execute_tasks", AsyncMock())
    monkeypatch.setattr(runner, "_notify", AsyncMock())
    monkeypatch.setattr(runner, "_cleanup_run_sessions", AsyncMock())
    monkeypatch.setattr("warding.taskrunner.save_progress", Mock())
    await runner.retry_from_task("repeat", 1)
    await runner._tasks["repeat"]
    resumed = TaskRunner(sessions=Mock(), auto_test=False, work_dir=tmp_path)
    run = resumed._runs["repeat"]
    assert [(t.review_base, t.checkpoint_base, t.checkpoint_head) for t in run.tasks] == [
        (initial, "", ""),
        (verified, "", ""),
    ]
    monkeypatch.setattr(git_coord, "_git", AsyncMock(return_value=latest))
    monkeypatch.setattr(git_coord, "commit_step", AsyncMock(return_value=""))
    monkeypatch.setattr(task_executor, "execute_task", AsyncMock(return_value=True))
    verdict = AsyncMock(return_value=True)
    monkeypatch.setattr(task_executor, "self_review", verdict)
    for t in run.tasks:
        assert await task_executor.execute_single_task(
            run,
            t,
            "repeat",
            Mock(),
            None,
            "default",
            AsyncMock(),
            None,
            None,
            False,
            None,
            tmp_path,
            Mock(),
            AsyncMock(),
            persist=resumed._apersist_runs,
        )
        assert t.checkpoint_base == t.checkpoint_head == latest
    assert [call.kwargs["stage_base"] for call in verdict.await_args_list] == [initial, verified]
