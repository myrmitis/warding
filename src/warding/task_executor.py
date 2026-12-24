"""Task execution logic for the task runner.

Handles running individual tasks, retries, process crash recovery,
approval gates, self-review, test verification, and context compaction.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time as _time
from pathlib import Path
from typing import TYPE_CHECKING, Any, Awaitable, Callable

from warding import delivery, git_coord, platform_compat, shutdown_event
from warding.acp.client import AcpProcessDied
from warding.config.loader import WardingConfig
from warding.executors import run_in_embed_pool
from warding.harness_router import service as routing_service
from warding.harness_router.limits import HarnessLaneFailure, limit_notice_failure
from warding.harness_router.service import RoutingError
from warding.hooks import TOOL_AUTO_APPROVE, TOOL_DENY, fire_tool_hooks, get_global_hook_store
from warding.llm_helpers import (
    ToolApprovalPolicy,
    parse_llm_json,
    provider_last_turn_usage,
    stream_and_collect,
    stream_and_collect_json,
)
from warding.messaging.link import telemetry_channel_of
from warding.providers.base import (
    EVENT_COMPLETE,
    EVENT_PERMISSION_REQUEST,
    EVENT_SUBAGENT_ACTIVITY,
    EVENT_TEXT_CHUNK,
    EVENT_TOOL_CALL,
    LLMEvent,
)
from warding.safety_override import safety_override
from warding.sandbox import create_subprocess_limited, sandboxed_spawn_argv
from warding.security import redact_credentials, redact_exfiltration_urls
from warding.sel import sel
from warding.task_models import (
    MAX_RECOVERIES,
    MAX_RETRIES,
    SESSION_PREFIX,
    TEST_TIMEOUT,
    Project,
    Task,
    TaskStatus,
)
from warding.task_planner import group_parallel_tasks
from warding.task_routing import StepRoute

_MID_STREAM_COMPACT_PCT = 90.0

# How many distinct blocked tool titles a headless-block error names, and how
# much of each title it keeps. The full record of every rejection is the SEL
# row (reason ``headless_no_authorization``); the error only has to tell the
# operator which titles to allowlist.
_BLOCKED_TITLES_SHOWN = 3
_BLOCKED_TITLE_CHARS = 80


class _ContextOverflow(Exception):
    """Raised when context usage exceeds threshold mid-stream."""


if TYPE_CHECKING:
    from warding.context import ContextBuilder
    from warding.session import SessionManager

logger = logging.getLogger(__name__)


async def _bind_lane(
    task: "Task",
    route: StepRoute | None,
    persist: Callable[[], Awaitable[None]] | None,
) -> None:
    """Save the lane *route* is on (or released) on *task*, durably when it changed.

    Called before each dispatch and after a lane is released, so a pause or a
    gateway restart finds the lane the step's conversation is bound to rather
    than a stale one. An unchanged binding (a sticky retry) writes nothing.
    """
    if route is None:
        return
    lane_id, model = route.binding
    if (task.lane_id, task.lane_model) == (lane_id, model):
        return
    task.lane_id, task.lane_model = lane_id, model
    if persist is None:
        return
    try:
        await persist()
    except Exception:
        logger.warning("could not persist the lane of task %d", task.index, exc_info=True)


async def _check_error_loop(
    task: "Task",
    consecutive: int,
    on_notify,
    run: "Project",
) -> bool:
    """Return True if the task should fail due to a repeated-error loop."""
    if consecutive >= 2:
        task.error = f"Loop detected: same error {consecutive + 1} times"
        task.status = TaskStatus.FAILED
        return True
    if consecutive >= 1:
        await on_notify(
            "⚠️ Possible loop",
            f"Same error {consecutive + 1}x: {task.error[:100]}",
            run=run,
        )
    return False


def _headless_block_error(titles: list[str]) -> str:
    """Name the tool calls a headless run had no authority to approve.

    Titles are agent-authored (a shell title can be the command itself), so
    the text is redacted before it reaches ``task.error`` / ``run.error``,
    which are persisted and broadcast.
    """
    shown = list(dict.fromkeys(t[:_BLOCKED_TITLE_CHARS] for t in titles))
    more = len(shown) - _BLOCKED_TITLES_SHOWN
    names = ", ".join(shown[:_BLOCKED_TITLES_SHOWN]) + (f" (+{more} more)" if more > 0 else "")
    text = (
        f"Blocked: {len(titles)} tool call(s) needed approval and this run has no "
        f"approver: {names}. Allowlist them in hooks.auto_approve_tools, or run "
        "the task from the dashboard to approve interactively."
    )
    text, _ = redact_exfiltration_urls(text)
    text, _ = redact_credentials(text)
    return text


async def execute_single_task(
    run: Project,
    task: Task,
    history_key: str,
    sessions: "SessionManager",
    ctx: "ContextBuilder | None",
    agent: str,
    on_notify: Callable,
    on_approval: Callable | None,
    on_tool_approval: Callable | None,
    auto_test: bool,
    test_cmd: list[str] | None,
    work_dir: Path,
    log_task_fn: Callable,
    extract_lesson_fn: Callable,
    session_key: str = "",
    persist: Callable[[], Awaitable[None]] | None = None,
) -> bool:
    """Execute one task with approval gate, self-review, and memory update.

    *persist* writes the runs registry durably; a routed step calls it to save
    its lane before dispatch (see ``_bind_lane``).
    """
    if not session_key:
        session_key = f"{SESSION_PREFIX}:{run.task_id}:task{task.index}"

    task.status = TaskStatus.IN_PROGRESS
    now = _time.time()
    if not task.created_at:
        task.created_at = now
    task.started_at = now

    # Approval gate
    if task.requires_approval or task.force_approval:
        run.last_task_time = _time.time()
        label = "🚧 GATE" if task.force_approval else "⏸️"
        safe_title, _ = redact_exfiltration_urls(task.title or "")
        safe_title, _ = redact_credentials(safe_title)
        await on_notify(
            f"{label} Task {task.index} requires approval",
            safe_title,
            run=run,
        )
        if on_approval:
            if run.source == "delivery":
                task.delivery_id = run.task_id
            approved = await on_approval(task)
            if approved and task.force_approval:
                sel().log_api_access(
                    caller="taskrunner",
                    operation="task.force_approval",
                    outcome="approved",
                    source="taskrunner",
                    resources=f"task-{task.index}",
                )
            if not approved:
                # Design: denial pauses (not fails) so user can edit and retry.
                # force_approval is user-controlled (single-principal, no ACL boundary) —
                # the gate re-triggers on resume requiring explicit re-approval, and
                # shutdown/cancellation denies by default via CancelledError.
                if task.force_approval:
                    sel().log_api_access(
                        caller="taskrunner",
                        operation="task.force_approval",
                        outcome="denied",
                        source="taskrunner",
                        resources=f"task-{task.index}",
                        error="user denied force_approval gate",
                    )
                else:
                    sel().log_api_access(
                        caller="taskrunner",
                        operation="task.approval",
                        outcome="denied",
                        source="taskrunner",
                        resources=f"task-{task.index}",
                        error="user denied approval gate",
                    )
                task.status = TaskStatus.PENDING
                task.error = ""
                run.status = "paused"
                run.error = (
                    "Observation paused. Resume after the release is ready."
                    if run.source == "delivery"
                    else f"Task {task.index} approval denied — paused for editing"
                )
                await on_notify(
                    f"⏸️ Task {task.index} denied",
                    (
                        run.error
                        if run.source == "delivery"
                        else "Paused for editing. Modify the task and Resume."
                    ),
                    run=run,
                )
                return False
        elif task.force_approval:
            # force_approval MUST block — cannot auto-approve
            logger.error(
                "Task %d has force_approval but no handler — blocking as failed", task.index
            )
            sel().log_api_access(
                caller="taskrunner",
                operation="task.force_approval",
                outcome="denied",
                source="taskrunner",
                resources=f"task-{task.index}",
                error="no approval handler configured",
            )
            task.status = TaskStatus.FAILED
            task.error = "force_approval task has no approval handler configured"
            task.finished_at = _time.time()
            # Prevent replanning around a security gate
            run.status = "failed"
            run.error = f"Task {task.index} denied: {task.error}"
            await on_notify(
                f"❌ Task {task.index} failed",
                "No approval handler configured for force_approval gate",
                run=run,
            )
            return False
        else:
            logger.warning("Task %d requires approval but no handler — auto-approving", task.index)

    run.current_task = task.index
    # A failed self-review retries the same live execution conversation. Keep
    # its route so headroom changes do not account that provider to a new lane.
    # A step resumed after a pause or restart restores the lane it was bound to.
    route = StepRoute.for_task(task) if run.route_steps else None
    route_kwargs: dict[str, Any] = (
        {"step_route": route, "persist": persist} if route is not None else {}
    )
    review_args: dict[str, str] = {}
    if run.source == "delivery" and run.branch_name:
        await delivery.verify_workspace(run)
        # Persist before dispatch: a reviewer failure may leave a committed but
        # unapproved edit at HEAD, which must still be in the retry's diff.
        if not task.checkpoint_base:
            task.checkpoint_base = (
                await git_coord._git(run.work_dir, "rev-parse", "--verify", "HEAD")
            ).strip()
        if persist:
            await persist()
        review_args["stage_base"] = task.review_base or task.checkpoint_base
    success = await execute_task(
        run,
        task,
        sessions,
        ctx,
        agent,
        on_tool_approval,
        auto_test,
        test_cmd,
        work_dir,
        on_notify,
        session_key,
        **route_kwargs,
    )
    run.last_task_time = _time.time()

    if success:
        committed = False
        if run.source == "delivery" and run.branch_name:
            await delivery.verify_workspace(run)
        if run.branch_name:
            try:
                sha = await git_coord.commit_step(run, task)
                committed = bool(sha)
                if run.source == "delivery":
                    task.checkpoint_head = (
                        sha
                        or (
                            await git_coord._git(run.work_dir, "rev-parse", "--verify", "HEAD")
                        ).strip()
                    )
            except Exception:
                if run.source == "delivery":
                    task.status = TaskStatus.FAILED
                    task.error = (
                        "Git checkpoint failed. Check the delivery worktree before retrying."
                    )
                    return False
                logger.debug("Git commit failed for task %d", task.index, exc_info=True)

        task.status = TaskStatus.REVIEWING
        review_ok = await self_review(run, task, sessions, agent, session_key, **review_args)
        if not review_ok:
            if run.source == "delivery" and not task.error.startswith("Self-review:"):
                task.status = TaskStatus.FAILED
                return False
            if committed and run.branch_name and run.source != "delivery":
                try:
                    await git_coord.revert_step(run)
                except Exception:
                    logger.debug("Git revert before retry failed", exc_info=True)
            task.status = TaskStatus.FAILED
            success = await execute_task(
                run,
                task,
                sessions,
                ctx,
                agent,
                on_tool_approval,
                auto_test,
                test_cmd,
                work_dir,
                on_notify,
                session_key,
                **route_kwargs,
            )
            if success:
                retry_committed = False
                if run.source == "delivery" and run.branch_name:
                    await delivery.verify_workspace(run)
                if run.branch_name:
                    try:
                        sha = await git_coord.commit_step(run, task)
                        retry_committed = bool(sha)
                        if run.source == "delivery":
                            task.checkpoint_head = (
                                sha
                                or (
                                    await git_coord._git(
                                        run.work_dir, "rev-parse", "--verify", "HEAD"
                                    )
                                ).strip()
                            )
                    except Exception:
                        if run.source == "delivery":
                            task.status = TaskStatus.FAILED
                            task.error = "Git checkpoint failed. Check the delivery worktree before retrying."
                            return False
                        logger.debug("Git commit after retry failed", exc_info=True)
                # The retry exists because the reviewer rejected the first
                # attempt, so it is reviewed as well. Accepting it unreviewed is
                # how a run reported "completed" for work the reviewer had just
                # said was missing.
                task.status = TaskStatus.REVIEWING
                if not await self_review(run, task, sessions, agent, session_key, **review_args):
                    if retry_committed and run.source != "delivery":
                        try:
                            await git_coord.revert_step(run)
                        except Exception:
                            logger.debug("Git revert after failed re-review failed", exc_info=True)
                    task.status = TaskStatus.FAILED
                    success = False

        if success:
            task.status = TaskStatus.PASSED
            # Done: no conversation left to keep on a lane. The runner's
            # post-step persist writes this.
            task.lane_id = task.lane_model = ""
            log_task_fn(history_key, run, task)
            result_preview = (task.result or "")[:500]
            await on_notify(
                f"✅ Task {task.index}/{len(run.tasks)}",
                f"{task.title}\n\n{result_preview}" if result_preview else task.title,
                run=run,
            )
    if not success:
        await on_notify(
            f"❌ Task {task.index}/{len(run.tasks)} failed",
            f"{task.title}\n{task.error}",
            run=run,
        )
        if run.source != "delivery":
            await extract_lesson_fn(task, run)

    task.finished_at = _time.time()
    return success


async def _reject_and_log(client, history, session_key, agent, event, *, metadata=None):
    """Reject a tool call and log the rejection."""
    await client.reject_tool(event.request_id)
    history.log_tool_invocation(
        session_key=session_key,
        agent=agent or "warding",
        source="taskrunner",
        tool_name=event.title,
        tool_kind=event.tool_kind,
        outcome="rejected",
        request_id=event.request_id,
        **({"metadata": metadata} if metadata else {}),
    )


async def execute_task(
    run: Project,
    task: Task,
    sessions: "SessionManager",
    ctx: "ContextBuilder | None",
    agent: str,
    on_tool_approval: Callable | None,
    auto_test: bool,
    test_cmd: list[str] | None,
    work_dir: Path,
    on_notify: Callable,
    session_key: str = "",
    *,
    step_route: StepRoute | None = None,
    persist: Callable[[], Awaitable[None]] | None = None,
) -> bool:
    """Execute a single task with retries and process recovery.

    Separate budgets:
    - Logic/test failures: up to MAX_RETRIES attempts
    - Process crashes (AcpProcessDied): up to MAX_RECOVERIES, normally free.
      Routed lane failures consume an attempt after tool use or exhausted free hops.
    """
    if not session_key:
        session_key = f"{SESSION_PREFIX}:{run.task_id}:task{task.index}"
    # Harness-router lane for this step when the run routes its steps (see
    # task_routing); None runs every attempt on the configured agent.
    route = (
        step_route
        if step_route is not None
        else (StepRoute.for_task(task) if run.route_steps else None)
    )
    recoveries = 0
    compactions = 0
    attempt = 0
    attempts_before_execution = task.attempts
    previous_error = ""
    consecutive_same_error = 0
    result_prefix = ""

    while attempt < MAX_RETRIES:
        attempt += 1

        if shutdown_event.is_set():
            task.status = TaskStatus.FAILED
            task.error = "Shutdown"
            return False

        task.status = TaskStatus.IN_PROGRESS
        task.attempts = attempt

        logger.info("Task %d/%d (attempt %d): %s", task.index, len(run.tasks), attempt, task.title)

        # Titles of tool calls this turn rejected for want of any approver. A
        # turn that ends after one is not evidence the task was done: the agent
        # stopped because it was refused, and nothing in this process can grant
        # the permission, so a retry or replan would be refused the same way.
        headless_rejected: list[str] = []
        _acquired = False
        # Whether this attempt ran a tool: a lane failure after that is not
        # a free move to another lane (see task_routing).
        _tool_ran = False
        try:
            await check_context(session_key, sessions)

            try:
                lane = await route.pick() if route is not None else None
            except RoutingError as exc:
                # Selection refused before a dispatch: do not fabricate a
                # provider failure, reset its session, or spend another attempt.
                task.attempts = attempt - 1 or attempts_before_execution
                task.status = TaskStatus.FAILED
                task.error = str(exc)
                return False
            task.harness = lane.harness if lane is not None else ""
            # Durable before the provider opens: a pause or crash from here on
            # resumes this step on this lane (and model), not a re-scored one.
            await _bind_lane(task, route, persist)
            client, is_new, _resumed = await sessions.open_task_session(
                f"{SESSION_PREFIX}:{run.task_id}:runtime",
                session_key,
                agent=agent or None,
                cwd=str(work_dir) if work_dir else None,
                **(
                    {"acp_backend_override": lane.harness, "model": lane.model}
                    if lane is not None
                    else {}
                ),
            )
            _acquired = True
            from warding.model_router.routing import ROLE_EXECUTION, apply_role_model

            # A routed lane runs its own model, spelled for its own harness; the
            # role pins are spelled for the configured agent (H12).
            if lane is None:
                await apply_role_model(client, ROLE_EXECUTION)

            task_prompt = await build_task_prompt(run, task, attempt, work_dir)
            if ctx:
                # Off-loop: build_message embeds the episodic query (blocking urllib).
                full_prompt, _ = await run_in_embed_pool(
                    ctx.build_message,
                    task_prompt,
                    is_new,
                    session_key,
                    agent=agent or None,
                    project=str(work_dir) if work_dir else None,
                    provider_type=WardingConfig.load().agent.provider,
                )
            else:
                full_prompt = task_prompt

            result_text = ""
            _chunk_count = 0
            _complete_event: LLMEvent | None = None
            # Wall clock for THIS turn only. The acp provider never assigns
            # TurnUsage.duration_ms, so the record builder falls back to this
            # local measurement (elapsed_ms). Bracket ONLY the stream: the prompt
            # build and episodic-query embed above are turn setup, not the turn,
            # and this loop re-runs per attempt so each row measures its own turn.
            _turn_t0 = _time.monotonic()
            async for event in client.stream(full_prompt):
                if event.kind == EVENT_TEXT_CHUNK:
                    result_text += event.text
                    _chunk_count += 1
                    if _chunk_count % 50 == 0:
                        task.result = redact_credentials(
                            redact_exfiltration_urls(result_prefix + result_text)[0]
                        )[0]
                    run.last_task_time = _time.time()
                    run.tokens_used += max(1, len(event.text) // 4)
                elif event.kind == EVENT_PERMISSION_REQUEST:
                    # Honor the user-configured auto-approve trust (hook
                    # TOOL_AUTO_APPROVE from hooks.auto_approve_tools) before the
                    # interactive prompt, so explicit trust is respected instead
                    # of always prompting.
                    _auto_approved = False
                    _auto_reason = ""
                    if ctx:
                        tool_result = ctx.hooks.on_tool_call(
                            event.title,
                            session_key=session_key,
                            agent=agent,
                            tool_kind=event.tool_kind,
                            raw_params=event.raw_tool_params,
                            command=event.shell_command,
                            is_shell=event.is_shell,
                        )
                        if tool_result.action == TOOL_DENY:
                            await client.reject_tool(event.request_id)
                            sel().log_tool_invocation(
                                session_key=session_key,
                                agent=agent or "warding",
                                source="taskrunner",
                                tool_name=event.title,
                                tool_kind=event.tool_kind,
                                outcome="denied",
                                request_id=event.request_id,
                                error="hook_deny",
                            )
                            continue
                        if tool_result.action == TOOL_AUTO_APPROVE:
                            _auto_approved = True
                            _auto_reason = "hook_auto_approve"

                    # Per-run trust toggle: the user explicitly opted THIS run into
                    # unattended execution via the dashboard. It is NOT the global
                    # SafetyOverride singleton (which would leak trust to every
                    # session); instead the authoritative grant is a task-scoped
                    # SafetyOverride grant (scope `taskrunner:{task_id}:autoapprove`)
                    # activated through the singleton's fail-closed audited
                    # `activate_scoped()` and TTL-bounded there (dashboard window,
                    # ≤24h ceiling) — so no independent approval state lives on the
                    # run, and it satisfies the backend-security-controls expiry rule.
                    # `run.auto_approve` is only the UI intent flag; the live decision
                    # is `is_scope_active()`, re-checked before EVERY approval and
                    # revoked the moment the grant lapses. It is deny-by-default (only a
                    # literal `true` enables it), dashboard source-gated, SEL-audited as
                    # `run_auto_approve`, and reset on crash-recovery. Compensating
                    # controls stay intact: hook deny-lists / sensitive-path blocks
                    # (handled above) still reject, and force_approval / requires_approval
                    # task gates (separate task-level path) still pause for approval.
                    if not _auto_approved and getattr(run, "auto_approve", False):
                        _scope = f"{SESSION_PREFIX}:{run.task_id}:autoapprove"
                        if safety_override().is_scope_active(_scope):
                            _auto_approved = True
                            _auto_reason = "run_auto_approve"
                            # Slide the grant forward on activity so an actively
                            # progressing run does not lose trust at the base TTL;
                            # still hard-capped at the 24h ceiling from first grant,
                            # so an abandoned (idle) run lapses as intended.
                            safety_override().renew_scoped(_scope, source="dashboard")
                        else:
                            # Grant lapsed / absent — clear BOTH trust representations
                            # together (intent flag + scoped grant, idempotent) and fall
                            # through to interactive / deny-by-default. Bounds unattended
                            # tool execution to the grant window.
                            run.auto_approve = False
                            safety_override().deactivate_scope(_scope)
                            sel().log_api_access(
                                caller="taskrunner",
                                operation="task.auto_approve_expired",
                                outcome="expired",
                                source="taskrunner",
                                resources=f"task-{task.index}",
                            )

                    # Mid-stream context check runs BEFORE authorization resolution:
                    # context management is orthogonal to approval and must fire even
                    # on the headless deny path, or overflow recovery (compact/reset)
                    # would be skipped whenever a tool is about to be rejected.
                    pct = client.context_usage_pct()
                    if pct >= _MID_STREAM_COMPACT_PCT:
                        await _reject_and_log(
                            client,
                            sel(),
                            session_key,
                            agent,
                            event,
                            metadata={"reason": "context_overflow", "pct": pct},
                        )
                        raise _ContextOverflow(pct)

                    # Positive-authorization resolution (deny-by-default shape):
                    # each path is explicit — no falsy-guard fall-through.
                    if _auto_approved:
                        approve_reason = _auto_reason or "hook_auto_approve"
                    elif on_tool_approval:
                        run.last_task_time = _time.time()
                        approved = await on_tool_approval(event)
                        if not approved:
                            await _reject_and_log(client, sel(), session_key, agent, event)
                            continue
                        approve_reason = "interactive_approved"
                    else:
                        # No interactive handler and no explicit hook auto-approve:
                        # the task runner is running headless (autonomous project /
                        # cron) with no positive authorization for THIS tool.
                        # Deny-by-default — reject. Tools the user explicitly trusts
                        # via hooks.auto_approve_tools still pass (handled above as
                        # TOOL_AUTO_APPROVE, independent of handler presence). We do
                        # NOT read approval_mode or safety_override here: raw config
                        # would bypass the SafetyOverride 24h TTL, and honoring the
                        # override would reintroduce the global-YOLO dependency this
                        # change deliberately avoids.
                        await _reject_and_log(
                            client,
                            sel(),
                            session_key,
                            agent,
                            event,
                            metadata={"reason": "headless_no_authorization"},
                        )
                        headless_rejected.append(event.title or event.tool_kind or "tool")
                        continue

                    await client.approve_tool(event.request_id)
                    # Approval authorizes workspace activity even when a native
                    # child emits no parent EVENT_TOOL_CALL notification.
                    _tool_ran = True
                    run.last_task_time = _time.time()
                    sel().log_tool_invocation(
                        session_key=session_key,
                        agent=agent or "warding",
                        source="taskrunner",
                        tool_name=event.title,
                        tool_kind=event.tool_kind,
                        outcome="approved",
                        request_id=event.request_id,
                        metadata={
                            "task": task.index,
                            "task_id": run.task_id,
                            "reason": approve_reason,
                            # Trust provenance: which launch surface granted this run.
                            # run_auto_approve is dashboard-gated at the API boundary.
                            "source": run.source,
                        },
                    )
                elif event.kind == EVENT_TOOL_CALL:
                    _tool_ran = True
                    # Fire PreToolUse hooks for auto-approved tools (informational only)
                    sel().log_tool_invocation(
                        session_key=session_key,
                        agent=agent or "warding",
                        source="taskrunner",
                        tool_name=event.title,
                        tool_kind=event.tool_kind,
                        outcome="auto_approved",
                        metadata={"task": task.index, "task_id": run.task_id},
                    )
                    await fire_tool_hooks(
                        get_global_hook_store(),
                        event.title,
                        event.tool_input,
                        parent_session_key=session_key or None,
                        agent_role=(agent or "warding"),
                    )
                elif event.kind == EVENT_SUBAGENT_ACTIVITY and event.tool_call_id:
                    # Text-only child activity and rejection notices are not tools.
                    _tool_ran = True
                elif event.kind == EVENT_COMPLETE:
                    _complete_event = event
                    break

            # A subscription harness can end a turn normally with its plan-limit
            # or login notice as the whole reply. On a routed step that ran no
            # tool, that reply is a lane failure, not a result, exactly as for a
            # routed subagent: the lane rests and the step moves for free.
            if lane is not None and not _tool_ran:
                notice = limit_notice_failure(result_text, harness=lane.harness)
                if notice:
                    raise HarnessLaneFailure(
                        notice, redact_credentials(redact_exfiltration_urls(result_text)[0])[0]
                    )

            final_result = result_prefix + result_text
            task.result = redact_credentials(redact_exfiltration_urls(final_result)[0])[0]
            sessions.record_success(session_key)
            sessions.check_context_usage(session_key, client)
            # ── Per-turn usage row: attribute task-runner spend. ──
            try:
                # circular import: reached while warding.slack.handler is still
                # initialising (dashboard/handlers/files.py imports is_tracked_channel
                # from it), so a module-scope import raises ImportError under the
                # suite's import order.
                from warding.dashboard.handlers.usage import (
                    persist_token_record_async,
                    read_context_tokens,
                    read_effective_agent,
                )

                _usage_cfg = WardingConfig.load()
                _used, _window = read_context_tokens(client)
                await persist_token_record_async(
                    session_key,
                    # Blank, not the global config model: open_task_session may
                    # have resolved a custom agent's own model, and an explicit
                    # value here would outrank model_source and record the
                    # global default instead of what actually ran.
                    "",
                    _complete_event,
                    provider=_usage_cfg.agent.provider,
                    surface=telemetry_channel_of(session_key),
                    agent=read_effective_agent(client) or agent or "",
                    context_used=_used,
                    context_window=_window,
                    elapsed_ms=int((_time.monotonic() - _turn_t0) * 1000),
                    model_source=client,
                )
            except Exception:
                logger.debug("usage row (taskrunner) persist failed", exc_info=True)

        except AcpProcessDied as died:
            if route is not None:
                previous_lane = route.lane
                free_move = await route.failed(died, tool_ran=_tool_ran)
                await _bind_lane(task, route, persist)
                if previous_lane is not None and route.lane is None:
                    # A new lane starts a new process; its move is governed by
                    # max_failover and the attempt budget, not same-lane recovery.
                    task.error = str(died)
                    await sessions.reset(session_key)
                    if free_move:
                        attempt -= 1
                    await on_notify(
                        f"Task {task.index}: switching agent",
                        f"{previous_lane.harness} is unavailable ({task.error[:120]}); "
                        "retrying on the next agent.",
                        run=run,
                    )
                    run.last_task_time = _time.time()
                    continue
            recoveries += 1
            partial = task.result or ""
            task.error = f"Process died (recovery {recoveries}/{MAX_RECOVERIES})"
            logger.warning(
                "Task %d: process died (recovery %d/%d), partial: %.200s",
                task.index,
                recoveries,
                MAX_RECOVERIES,
                partial,
            )
            await sessions.reset(session_key)

            if recoveries > MAX_RECOVERIES:
                task.status = TaskStatus.FAILED
                task.error = f"Process died {recoveries} times — giving up"
                return False

            if partial:
                task.error = (
                    f"Process crashed. Partial output before crash:\n"
                    f"{partial[:500]}\n\nContinue from where you left off."
                )
            await on_notify(
                f"💀 Task {task.index}: process died",
                f"Recovering ({recoveries}/{MAX_RECOVERIES})…",
                run=run,
            )
            run.last_task_time = _time.time()
            attempt -= 1
            continue

        except _ContextOverflow as cof:
            compactions += 1
            pct = cof.args[0] if cof.args else 0
            logger.warning("Task %d: context at %.0f%%, compacting mid-stream", task.index, pct)
            if compactions > MAX_RECOVERIES:
                task.status = TaskStatus.FAILED
                task.error = f"Context overflow {compactions} times — giving up"
                return False
            result_prefix += (
                f"⚠️ Context window {pct:.0f}% full — compressing conversation history. "
                "Accuracy may degrade due to summarized context.\n\n"
            )
            try:
                await client.compact()
                compact_result = await client.wait_for_compaction()
                if compact_result.get("type") == "completed":
                    logger.info("Task %d: compaction succeeded", task.index)
                else:
                    logger.warning(
                        "Task %d: compaction %s, resetting session",
                        task.index,
                        compact_result.get("type", "unknown"),
                    )
                    await sessions.reset(session_key)
            except Exception:
                logger.debug("Mid-stream compaction failed, resetting", exc_info=True)
                await sessions.reset(session_key)
            await on_notify(
                f"🗜️ Task {task.index}: context compressed",
                f"Context was {pct:.0f}% full — compacted to continue.",
                run=run,
            )
            run.last_task_time = _time.time()
            attempt -= 1
            continue

        except asyncio.CancelledError:
            raise
        except Exception as exc:
            task.error = str(exc)
            logger.warning("Task %d attempt %d failed: %s", task.index, attempt, exc)
            await sessions.record_failure(session_key)
            failed_harness = task.harness
            moved = await route.failed(exc, tool_ran=_tool_ran) if route is not None else False
            await _bind_lane(task, route, persist)

            # Reset session between retries to avoid StreamReader corruption
            # ("readuntil() called while another coroutine is already waiting")
            try:
                await sessions.reset(session_key)
            except Exception:
                logger.debug("Session reset between retries failed", exc_info=True)

            if moved:
                # Its lane hit a limit before doing anything: the next attempt
                # runs on another agent and does not count against the step.
                attempt -= 1
                await on_notify(
                    f"Task {task.index}: switching agent",
                    f"{failed_harness} is unavailable ({task.error[:120]}); "
                    "retrying on the next agent.",
                    run=run,
                )
                run.last_task_time = _time.time()
                continue

            if previous_error and task.error == previous_error:
                consecutive_same_error += 1
                should_fail = await _check_error_loop(
                    task,
                    consecutive_same_error,
                    on_notify,
                    run,
                )
                if should_fail:
                    return False
            else:
                consecutive_same_error = 0
            previous_error = task.error
            if attempt < MAX_RETRIES:
                continue
            task.status = TaskStatus.FAILED
            return False
        finally:
            if _acquired:
                sessions.release(session_key)

        if headless_rejected:
            task.status = TaskStatus.FAILED
            task.error = _headless_block_error(headless_rejected)
            # Fail the run, not just the task, so the runner neither retries nor
            # replans around a permission no one in this process can grant (the
            # same reason a force_approval gate without a handler fails the run).
            # The first task to fail it names the cause; a parallel sibling
            # blocked a moment later does not overwrite that.
            if run.status != "failed":
                run.status = "failed"
                run.error = f"Task {task.index} failed: {task.error}"
            return False

        if run.source == "delivery":
            if _complete_event is None or (_complete_event.stop_reason or "") not in (
                "",
                "end_turn",
                "stop",
                "completed",
            ):
                task.error = "Delivery stopped: agent did not finish normally."
                task.status = TaskStatus.FAILED
                return False
            issue = delivery.stage_error(task, _tool_ran)
            if issue:
                task.error = issue
                task.status = TaskStatus.FAILED
                return False

        # Run tests if configured
        if auto_test and test_cmd:
            test_ok, test_output = await run_tests(test_cmd, work_dir)
            if not test_ok:
                if route is not None:
                    # Test output may quote lane notices; this is an ordinary
                    # verification failure, not evidence of a harness outage.
                    await route.failed(RuntimeError("Task automatic tests failed"), tool_ran=True)
                task.error = f"Tests failed:\n{test_output}"
                logger.warning("Task %d tests failed (attempt %d)", task.index, attempt)
                # Same retry logic as main task failure above
                if previous_error and task.error == previous_error:
                    consecutive_same_error += 1
                    should_fail = await _check_error_loop(
                        task, consecutive_same_error, on_notify, run
                    )
                    if should_fail:
                        return False
                else:
                    consecutive_same_error = 0
                previous_error = task.error
                if attempt < MAX_RETRIES:
                    continue
                task.status = TaskStatus.FAILED
                return False

        if route is not None:
            await route.succeeded()
        task.status = TaskStatus.REVIEWING if run.source == "delivery" else TaskStatus.PASSED
        task.error = ""
        return True

    task.status = TaskStatus.FAILED
    return False


async def build_task_prompt(run: Project, task: Task, attempt: int, work_dir: Path) -> str:
    """Build the prompt for executing a task."""
    parts: list[str] = []

    role = (
        "You are an autonomous execution agent in a multi-task pipeline.\n"
        "Execute the current task precisely. Do not describe what you will do — just do it.\n"
    )
    if run.branch_name:
        role += (
            f"Your changes are tracked on git branch `{run.branch_name}`.\n"
            "A separate review agent will verify your work against the actual diff.\n"
            "Check what already exists before creating files — prior tasks may have created them.\n"
        )
    if attempt > 1:
        role += f"This is retry attempt {attempt}. Fix the previous error, don't start over.\n"
    parts.append(role)

    if run.branch_name:
        try:
            git_ctx = await git_coord.get_state_summary(run)
            if git_ctx:
                parts.append(git_ctx + "\n")
        except Exception:
            pass

    memory_text = run.memory.summary()
    if memory_text:
        parts.append(memory_text + "\n")

    # Full execution plan with grouping
    completed_indices = {t.index for t in run.tasks if t.status == TaskStatus.PASSED}
    groups = group_parallel_tasks(run.tasks, completed_indices)
    parts.append("## Full Execution Plan (follow strictly)\n")
    parts.append(
        "Execute ONLY what the current task describes. Do not skip ahead or combine tasks.\n"
    )
    for gi, group in enumerate(groups, 1):
        parallel = len(group) > 1
        label = f"### Group {gi}" + (" (parallel)" if parallel else "")
        parts.append(label)
        for t in group:
            if t.status == TaskStatus.PASSED:
                icon = "✅"
            elif t.index == task.index:
                icon = "🔄"
            else:
                icon = "⬜"
            dep_str = (
                f" (depends on: {', '.join(str(d) for d in t.depends_on)})" if t.depends_on else ""
            )
            line = f"{icon} {t.index}. {t.title}{dep_str}"
            if t.index == task.index:
                line += " ← YOU ARE HERE"
            parts.append(line)
            if t.description and t.description != t.title:
                parts.append(f"   {t.description[:200]}")
        parts.append("")

    if run.original_input:
        parts.append("## Original Context\n")
        parts.append(run.original_input[:2000])
        parts.append("")
    elif run.spec_content:
        parts.append("## Original Spec\n")
        parts.append(run.spec_content[:2000])
        parts.append("")

    parts.append(f"## Current Task ({task.index}/{len(run.tasks)})\n")
    parts.append(f"**{task.title}**\n\n{task.description}\n")

    if task.error and (attempt > 1 or run.source == "delivery"):
        parts.append(
            f"\n## Previous Attempt Failed (attempt {attempt - 1})\n"
            f"Error: {task.error}\n\nFix the error and try again.\n"
        )

    wd = run.work_dir or str(work_dir)
    if run.branch_name:
        parts.append(
            "\n## Instructions\n"
            f"**CRITICAL: All files MUST be created in `{wd}`.**\n"
            "Do NOT create files in ~/Downloads, ~/Desktop, or any other directory.\n"
            f"Use absolute paths starting with `{wd}/` for every file operation.\n"
            "Changes outside this directory will NOT be committed to git.\n"
            "Execute this task. Make the required code changes or run commands.\n"
            "Be precise and complete.\n"
        )
    else:
        parts.append(
            "\n## Instructions\n"
            f"Working directory: `{wd}`\n"
            "Create all files in this directory.\n"
            "Execute this task. Make the required code changes or run commands.\n"
            "Be precise and complete.\n"
        )

    if run.source == "delivery":
        parts.append(delivery.stage_context(run, task))
    return "\n".join(parts)


async def check_context(session_key: str, sessions: "SessionManager") -> None:
    """Compact the session if context usage is high.

    Routed through :meth:`SessionManager.compact_if_needed` — the same shared
    path gateway compaction uses — so the task runner inherits concurrent-
    trigger dedup, the failure/ineffective cooldown, turn-semaphore exclusion,
    the still-critical post-compaction reset, and skills-index reinjection,
    instead of bypassing them all with a direct ``provider.compact()``.
    A ``"busy"`` decline (a turn holds the semaphore) is final for
    this check: never fall back to a direct compact — the next check retries
    once the turn drains.
    """
    try:
        outcome = await sessions.compact_if_needed(session_key)
        if outcome not in ("absent", "below_threshold"):
            logger.info("TaskRunner: context check for %s — %s", session_key, outcome)
    except Exception:
        logger.debug("Context check failed", exc_info=True)


async def self_review(
    run: Project,
    task: Task,
    sessions: "SessionManager",
    agent: str,
    session_key: str = "",
    *,
    stage_base: str = "",
) -> bool:
    """Review task using a separate session that reads the actual git diff.

    In a run that routes its steps, the review is its own routed dispatch of
    kind ``review``, preferring a different agent than the one that did the
    work, on a per-step session key (parallel steps review at once, and each
    review must run on the lane it was accounted to).
    """
    route = (
        StepRoute("review", avoid=await asyncio.to_thread(_lanes_for, task.harness))
        if run.route_steps
        else None
    )
    review_key = f"{SESSION_PREFIX}:{run.task_id}:review"
    if route is not None:
        review_key = f"{review_key}{task.index}"
    _review_tool_ran = False

    def track_review_tool(_title: str, approved: bool, _blocked: bool) -> None:
        nonlocal _review_tool_ran
        _review_tool_ran = _review_tool_ran or approved or run.source == "delivery"

    try:
        diff = ""
        if run.source == "delivery" and stage_base:
            if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", stage_base):
                raise ValueError("Invalid saved delivery checkpoint")
            # Include the whole stage if a rejected checkpoint needed a second edit.
            diff = await git_coord._git(
                run.work_dir, "diff", "--no-ext-diff", "--no-textconv", stage_base, "HEAD", "--"
            )
        elif run.branch_name and run.source != "delivery":
            try:
                diff = await git_coord.get_step_diff(run)
            except Exception:
                pass

        if run.source == "delivery":
            prompt = delivery.review_prompt(run, task, diff)
        elif diff.strip():
            prompt = (
                "You are an independent review agent. You did NOT write this code.\n"
                "A separate execution agent made these changes. Your job: verify the diff\n"
                "matches the task intent. Flag real issues only — do not nitpick style.\n\n"
                f"Review this diff for task '{task.title}'.\n\n"
                f"## Task Description\n{task.description}\n\n"
                f"## Actual Diff\n```diff\n{diff[:8000]}\n```\n\n"
                "Check:\n"
                "1. Does the diff match the task description?\n"
                "2. Any obvious bugs, typos, or missing pieces?\n"
                "3. Any files that should have been changed but weren't?\n\n"
                'Respond with ONLY JSON: {"ok": true} or {"ok": false, "issue": "..."}\n'
            )
        else:
            prompt = (
                "You are a review agent verifying the execution agent's work.\n"
                f"Task {task.index}: {task.title}\n\n"
                "Review the changes. Check:\n"
                "1. Did it modify the correct files?\n"
                "2. Any obvious bugs or typos?\n"
                "3. Anything missing from the task description?\n\n"
                'Respond with ONLY JSON: {"ok": true} or {"ok": false, "issue": "..."}\n'
            )

        from warding.model_router.routing import ROLE_PLANNING, apply_role_model

        moved = True
        while moved:
            moved = False
            lane = await route.pick() if route is not None else None
            _review_tool_ran = False
            try:
                client, *_ = await sessions.open_task_session(
                    f"{SESSION_PREFIX}:{run.task_id}:runtime",
                    review_key,
                    agent=agent or None,
                    cwd=str(run.work_dir) if run.work_dir else None,
                    **(
                        {"acp_backend_override": lane.harness, "model": lane.model}
                        if lane is not None
                        else {}
                    ),
                )
                if lane is None:
                    await apply_role_model(client, ROLE_PLANNING)
                # Wall clock for the review turn (see execute_task): the acp
                # provider reports no duration, so this local measurement is the
                # fallback. Bracket ONLY the model stream, not open_task_session /
                # diff fetch / prompt build.
                _review_t0 = _time.monotonic()
                result = await _collect_review(
                    client,
                    prompt,
                    routed=lane is not None,
                    harness=lane.harness if lane is not None else "",
                    on_tool_gate=track_review_tool,
                    delivery_review=run.source == "delivery",
                )
                if run.source == "delivery" and _review_tool_ran:
                    raise ValueError("Independent delivery review must be tool-free")
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                if route is None:
                    raise
                # Only a review that has done no tool work may move for free.
                moved = await route.failed(exc, tool_ran=_review_tool_ran)
                if not moved:
                    logger.debug("Self-review failed", exc_info=True)
                    if run.source == "delivery":
                        task.error = "Independent review unavailable. Retry this stage."
                        return False
                    return True
                logger.info("Self-review for task %d: moving to another agent", task.index)
                sessions.release(review_key)
                await sessions.reset(review_key)

        # ── Per-turn usage row: self-review is a separate model turn. ──
        try:
            # circular import: reached while warding.slack.handler is still
            # initialising (dashboard/handlers/files.py imports is_tracked_channel
            # from it), so a module-scope import raises ImportError under the
            # suite's import order.
            from warding.dashboard.handlers.usage import (
                persist_token_record_async,
                read_context_tokens,
                read_effective_agent,
            )

            _rv_cfg = WardingConfig.load()
            _used, _window = read_context_tokens(client)
            await persist_token_record_async(
                review_key,
                # Blank — see the task site above; model_source reports what ran.
                "",
                provider_last_turn_usage(client),
                provider=_rv_cfg.agent.provider,
                surface=telemetry_channel_of(review_key),
                agent=read_effective_agent(client) or agent or "",
                context_used=_used,
                context_window=_window,
                elapsed_ms=int((_time.monotonic() - _review_t0) * 1000),
                model_source=client,
            )
        except Exception:
            logger.debug("usage row (self_review) persist failed", exc_info=True)

        if route is not None:
            await route.succeeded()
        if run.source == "delivery" and (
            not isinstance(result, dict) or not isinstance(result.get("ok"), bool)
        ):
            task.error = "No valid independent verdict. Retry this stage."
            return False
        if result and not result.get("ok", True):
            issue = result.get("issue", "Review found issues")
            task.error = f"Self-review: {issue}"
            logger.info("Self-review failed for task %d: %s", task.index, issue)
            run.memory.blockers.append(f"Task {task.index} review: {issue}")
            return False
        return True
    except Exception as exc:
        logger.debug("Self-review failed", exc_info=True)
        if route is not None:
            await route.failed(exc, tool_ran=_review_tool_ran)
        if run.source == "delivery":
            task.error = "Independent review unavailable. Retry this stage."
            return False
        return True  # don't block on review failure
    finally:
        sessions.release(review_key)
        await sessions.reset(review_key)


async def _collect_review(
    client: Any,
    prompt: str,
    *,
    routed: bool,
    delivery_review: bool = False,
    harness: str = "",
    on_tool_gate: Callable[[str, bool, bool], None] | None = None,
) -> dict | None:
    """The review turn's JSON verdict.

    On a routed lane a reply that is only the harness's limit or login notice
    raises ``HarnessLaneFailure``, so the review moves instead of passing; a
    real verdict is JSON and never matches a notice.
    """
    if not routed and not delivery_review:
        return await stream_and_collect_json(client, prompt)
    # The gate observer includes upstream-approved tool calls and is delivered
    # before errors propagate. Disable the inner transient replay: this caller
    # owns lane failover and must retain all tool activity from this turn.
    text = await stream_and_collect(
        client,
        prompt,
        approval_policy=(
            ToolApprovalPolicy.REJECT_ALL if delivery_review else ToolApprovalPolicy.AUTO_APPROVE
        ),
        on_tool_gate=on_tool_gate,
        retry_transient=False,
    )
    notice = limit_notice_failure(text, harness=harness) if routed else None
    if notice:
        raise HarnessLaneFailure(notice, redact_credentials(redact_exfiltration_urls(text)[0])[0])
    return parse_llm_json(text)


def _lanes_for(harness: str) -> tuple[str, ...]:
    """Lane ids on *harness* (for a review to avoid the agent that did the work)."""
    if not harness:
        return ()
    try:
        return tuple(
            lane.id for lane in routing_service.get_router().settings().lanes_for_harness(harness)
        )
    except Exception:
        logger.debug("routing settings unreadable for review lane avoidance", exc_info=True)
        return ()


# Grace period between SIGTERM and SIGKILL when reaping a timed-out test's
# process group.
_TEST_KILL_GRACE = 5.0


async def _reap_process_group(proc: asyncio.subprocess.Process) -> None:
    """Kill a spawned test process and its entire process tree.

    The child is spawned as a group/session leader (``start_new_session`` on
    POSIX, ``CREATE_NEW_PROCESS_GROUP`` on Windows), so reaping the whole tree —
    not just ``proc.pid`` — cleans up any shell wrapper or grandchildren it
    forked. Without this a test that exceeds ``TEST_TIMEOUT`` — or crashes the
    pump — would orphan processes that keep holding CPU/memory/file handles and
    locks, accumulating across runs.

    Routed through :mod:`platform_compat` so the tree kill is portable:
    ``killpg(getpgid)`` on POSIX (with the shim's broadcast-guard against
    signalling pgid<=1 / our own group) and ``taskkill /T /F`` on Windows.
    Sends SIGTERM to the tree, waits briefly, then escalates to SIGKILL; both
    signal calls tolerate an already-exited target.
    """
    if proc.returncode is not None:
        return
    pid = proc.pid
    if pid is None:
        return
    try:
        await platform_compat.kill_process_tree_async(pid, platform_compat.SIGTERM)
    except (ProcessLookupError, OSError):
        # Already gone, or a group we refuse to signal — nothing to escalate.
        return
    try:
        await asyncio.wait_for(proc.wait(), timeout=_TEST_KILL_GRACE)
        return
    except Exception:
        pass
    try:
        await platform_compat.kill_process_tree_async(pid, platform_compat.SIGKILL)
    except (ProcessLookupError, OSError):
        return
    try:
        await asyncio.wait_for(proc.wait(), timeout=_TEST_KILL_GRACE)
    except Exception:
        pass


def _close_proc_pipes(proc: asyncio.subprocess.Process) -> None:
    """Close the subprocess transport so its pipe fds are not leaked."""
    transport = getattr(proc, "_transport", None)
    if transport is not None:
        try:
            transport.close()
        except Exception:  # pragma: no cover — defensive
            logger.debug("run_tests: closing proc transport failed", exc_info=True)


async def run_tests(test_cmd: list[str], work_dir: Path) -> tuple[bool, str]:
    """Run the configured test command. Returns (success, output)."""
    # The test command and its working directory are both agent-influenced, so
    # route the spawn through the sandbox chokepoint: OS-level isolation plus a
    # credential-scrubbed environment.
    argv, env, cleanup = sandboxed_spawn_argv(list(test_cmd))
    proc: asyncio.subprocess.Process | None = None
    try:
        proc = await create_subprocess_limited(
            *argv,
            cwd=str(work_dir),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            env=env,
            # Lead a new session/process group so a timeout can signal the whole
            # tree (shell wrapper + any children) rather than just the top pid.
            # start_new_session is silently ignored on Windows, where
            # CREATE_NEW_PROCESS_GROUP makes the tree taskkill /T-reapable.
            start_new_session=platform_compat.IS_POSIX,
            creationflags=platform_compat.CREATE_NEW_PROCESS_GROUP,
        )
        stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=TEST_TIMEOUT)
        output = stdout.decode(errors="replace") if stdout else ""
        success = proc.returncode == 0
        if success:
            logger.info("TaskRunner: tests passed")
        else:
            logger.warning("TaskRunner: tests failed (rc=%d)", proc.returncode)
            if len(output) > 2000:
                output = "...\n" + output[-2000:]
        return success, output
    except asyncio.TimeoutError:
        logger.warning("TaskRunner: tests timed out after %ds", TEST_TIMEOUT)
        return False, f"Test timed out after {TEST_TIMEOUT}s"
    except FileNotFoundError:
        logger.debug("Test command not found, skipping tests")
        return True, "test command not found (skipped)"
    finally:
        # Reap the process group on EVERY exit path (timeout, crash, or normal
        # return where communicate() left the child alive) so orphaned test
        # processes cannot survive holding CPU/memory/fds/locks. Then close the
        # transport to avoid leaking pipe fds.
        if proc is not None:
            await _reap_process_group(proc)
            _close_proc_pipes(proc)
        if cleanup:
            Path(cleanup).unlink(missing_ok=True)
