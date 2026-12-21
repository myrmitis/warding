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
