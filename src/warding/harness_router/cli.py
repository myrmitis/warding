"""``warding route`` — see and use the harness router from a terminal.

    warding route                      lanes, windows, cooldowns, per-kind picks
    warding route pick KIND            rank every lane for one kind of work
    warding route run "PROMPT"         run one prompt on the routed harness
    warding route check [LANE ...]     start each harness once: installed? starts? (no prompt)
    warding route init                 write routing.json from the installed harnesses
    warding route clear [LANE]         lift a cooldown early

``route pick`` is the CLI twin of the ``route_task`` MCP tool; ``route run`` is
the terminal twin of ``spawn_run(harness="route")``.
"""

from __future__ import annotations

import argparse
import asyncio
import gc
import json
import logging
import os
import sys
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

from warding.harness_router.kinds import KIND_DESCRIPTIONS, TASK_KINDS
from warding.harness_router.lanes import routing_path, template_document
from warding.harness_router.ledger import lane_needs_login
from warding.harness_router.limits import LANE_FAILURES
from warding.harness_router.service import HarnessRouter, RoutingError

logger = logging.getLogger(__name__)

# Session-key prefix for `route run`; the provider gets a fresh workspace each run.
RUN_SESSION_PREFIX = "route-run"


def add_arguments(parser: argparse.ArgumentParser) -> None:
    sub = parser.add_subparsers(dest="route_action")
    status = sub.add_parser("status", help="Lanes, usage windows, cooldowns, per-kind picks")
    status.add_argument("--json", dest="as_json", action="store_true", help="Print JSON")

    pick = sub.add_parser("pick", help="Rank every lane for one kind of work")
    pick.add_argument("kind", choices=TASK_KINDS, help="Kind of work")
    pick.add_argument("--prefer", default="", help="Lane or harness to favor slightly")
    pick.add_argument("--json", dest="as_json", action="store_true", help="Print JSON")

    run = sub.add_parser("run", help="Run one prompt on the routed (or named) harness")
    run.add_argument("prompt", help="What to do")
    run.add_argument(
        "-k", "--kind", choices=TASK_KINDS, default="implement", help="Kind of work (routing)"
    )
    run.add_argument(
        "--harness",
        default="route",
        help="'route' (default), a lane id, or a harness name (claude, codex, …)",
    )
    run.add_argument("--cwd", default="", help="Working directory (default: current)")
    run.add_argument(
        "--no-prompt",
        dest="no_prompt",
        action="store_true",
        help="Deny tool permission requests instead of asking at the terminal",
    )

    check = sub.add_parser(
        "check", help="Start each harness once without a prompt: check local sign-in and startup"
    )
    check.add_argument("lanes", nargs="*", help="Lane ids (default: every enabled lane)")

    init = sub.add_parser("init", help="Write routing.json from the installed harnesses")
    init.add_argument("--force", action="store_true", help="Overwrite an existing routing.json")
    init.add_argument(
        "--all",
        dest="all_harnesses",
        action="store_true",
        help="Include every known harness, not only the installed ones",
    )

    clear = sub.add_parser("clear", help="Lift a lane's cooldown early")
    clear.add_argument("lane", nargs="?", default="", help="Lane id (default: every lane)")


def _warm_sandbox_probe() -> None:
    """Fill the sandbox probe cache before the event loop starts.

    The probe never runs on a running loop; a cold cache there reads as "no
    sandbox backend" and the harness spawn is refused. Blocking here, before
    ``asyncio.run``, is the CLI-path warm-up ``sandbox.warm_backend`` exists for.
    """
    try:
        from warding.sandbox import warm_backend

        warm_backend()
    except Exception:
        logger.debug("sandbox warm-up failed; spawn will re-probe", exc_info=True)


def run_route_command(args: argparse.Namespace) -> None:
    action = getattr(args, "route_action", None) or "status"
    router = HarnessRouter()
    if action in ("run", "check"):
        _warm_sandbox_probe()
    if action == "status":
        _print_status(router, as_json=getattr(args, "as_json", False))
    elif action == "pick":
        _print_pick(router, args.kind, prefer=args.prefer, as_json=args.as_json)
    elif action == "run":
        code = _run_sync(router, args)
        if code:
            raise SystemExit(code)
    elif action == "check":
        code = asyncio.run(_check(router, list(args.lanes)))
        if code:
            raise SystemExit(code)
    elif action == "init":
        _init(router, force=args.force, all_harnesses=args.all_harnesses)
    elif action == "clear":
        cleared = router.clear_cooldown(args.lane or None)
        print("cleared: " + (", ".join(cleared) if cleared else "nothing was resting"))
    else:
        print(f"unknown route action: {action}", file=sys.stderr)
        raise SystemExit(2)


# ── status / pick ──


def _fmt_until(until: float) -> str:
    left = max(0, int(until - time.time()))
    hours, rem = divmod(left, 3600)
    return f"{hours}h{rem // 60:02d}m" if hours else f"{rem // 60}m{rem % 60:02d}s"


def _print_status(router: HarnessRouter, *, as_json: bool) -> None:
    status = router.status()
    if as_json:
        print(json.dumps(status, indent=2))
        return
    source = "routing.json" if status["source"] == "config" else "auto-detected (no routing.json)"
    print(f"Harness router: {'on' if status['enabled'] else 'OFF'} — lanes from {source}")
    if status["path"]:
        print(f"  config: {status['path']}")
    for warning in status["warnings"]:
        print(f"  ! {warning}")
    if not status["lanes"]:
        print("\nNo lanes. Install at least one harness, e.g.:")
        print("  Claude Code: npm i -g @anthropic-ai/claude-code && claude   (log in)")
        print("  Codex:       npm i -g @openai/codex && codex login")
        print("  OpenCode:    npm i -g opencode-ai && opencode auth login   (OpenRouter)")
        return
    print()
    header = f"  {'lane':<14} {'harness':<9} {'billing':<12} {'window':>9} {'24h':>5}  state"
    print(header)
    for row in status["lanes"]:
        if not row["enabled"]:
            state = "disabled"
        elif not row["installed"]:
            state = "not installed"
        elif row.get("needs_login"):
            state = "needs login (sign in, then verify with a named run)"
        elif row["cooldown_until"]:
            state = f"resting {_fmt_until(row['cooldown_until'])} ({row['cooldown_reason']})"
        else:
            state = "eligible"
        cap = row["window_limit"] or "?"
        window = f"{row['window_used']}/{cap}"
        model = f" model={row['model']}" if row["model"] else ""
        print(
            f"  {row['id']:<14} {row['harness']:<9} {row['billing']:<12} {window:>9} "
            f"{row['day_used']:>5}  {state}{model}"
        )
        if row["last_error"] and row["cooldown_until"]:
            print(f"  {'':<14} last error: {row['last_error'][:120]}")
    if status["unrouted_installed"]:
        print("\n  installed but not in routing.json: " + ", ".join(status["unrouted_installed"]))
    print("\nCurrent pick per kind:")
    for kind in status["kinds"]:
        print(f"  {kind:<9} → {status['preview'].get(kind) or '(none)'}")
    print('\nUse: warding route run -k <kind> "<prompt>"   ·   warding route pick <kind>')


def _print_pick(router: HarnessRouter, kind: str, *, prefer: str, as_json: bool) -> None:
    decision = router.decide(kind, prefer=[prefer] if prefer else ())
    if as_json:
        print(json.dumps(decision.to_dict(), indent=2))
        return
    print(f"{kind}: {KIND_DESCRIPTIONS.get(kind, '')}")
    if decision.lane:
        print(f"pick: {decision.lane.id} — {decision.reason}")
    else:
        print(f"no lane: {decision.reason}")
    for cand in decision.candidates:
        mark = "→" if decision.lane and cand.lane.id == decision.lane.id else " "
        state = cand.excluded or "ok"
        if cand.excluded == "cooldown":
            state = f"resting {_fmt_until(cand.cooldown_until)} ({cand.note})"
        print(
            f" {mark} {cand.lane.id:<14} score {cand.score:.3f}  affinity {cand.affinity:.2f}  "
            f"headroom {cand.headroom:.0%}  {cand.lane.billing:<12} {state}"
        )


# ── run ──


def _run_sync(router: HarnessRouter, args: argparse.Namespace) -> int:
    try:
        return asyncio.run(_run(router, args))
    except KeyboardInterrupt:
        print("\ninterrupted", file=sys.stderr)
        return 130


def _make_provider(lane: Any, cwd: str) -> Any:
    from warding.config import WardingConfig
    from warding.config.loader import build_provider_factory

    factory = build_provider_factory(WardingConfig.load())
    return factory(
        f"{RUN_SESSION_PREFIX}:{uuid.uuid4().hex[:8]}",
        agent="warding",
        cwd=cwd or None,
        model_override=lane.model or None,
        acp_backend_override=lane.harness,
    )


@dataclass
class _TurnProgress:
    """What a streamed turn has already done, readable after it raised.

    ``produced`` records text reaching stdout. ``tool_ran`` includes approvals
    and observed tools without a matching refusal: ACP can announce a pending
    call before it requests permission. Session-scoped ids keep a parent's
    refusal from hiding an unrelated child's work. Id-less activity cannot be
    disproved, so it conservatively prevents replay.
    """

    produced: bool = False
    approved_tool: bool = False
    observed_tools: set[tuple[str, str]] = field(default_factory=set)
    refused_tools: set[tuple[str, str]] = field(default_factory=set)

    @property
    def tool_ran(self) -> bool:
        return self.approved_tool or any(
            not key[1] or key not in self.refused_tools for key in self.observed_tools
        )


async def _stream_once(
    provider: Any, prompt: str, *, interactive: bool, progress: _TurnProgress
) -> str:
    """Stream one turn to stdout, recording progress as it goes. Returns the reply text."""
    from warding.cli_chat import _answer_permission, _build_tool_gate, _require_complete_turn
    from warding.providers.base import (
        EVENT_COMPLETE,
        EVENT_PERMISSION_REQUEST,
        EVENT_SUBAGENT_ACTIVITY,
        EVENT_TEXT_CHUNK,
        EVENT_TOOL_CALL,
    )

    gate = None
    reply: list[str] = []
    async for event in provider.stream(prompt):
        if event.kind == EVENT_TEXT_CHUNK:
            progress.produced = progress.produced or bool(event.text)
            reply.append(event.text)
            print(event.text, end="", flush=True)
        elif event.kind == EVENT_PERMISSION_REQUEST:
            if gate is None:
                gate = _build_tool_gate("warding")
            # A refused call never ran, so only an approval marks the turn as
            # having done work.
            if await _answer_permission(provider, event, interactive=interactive, gate=gate):
                progress.approved_tool = True
            else:
                progress.refused_tools.add(
                    (getattr(event, "sub_session_id", ""), getattr(event, "tool_call_id", ""))
                )
        elif event.kind == EVENT_TOOL_CALL or (
            event.kind == EVENT_SUBAGENT_ACTIVITY and event.tool_call_id
        ):
            progress.observed_tools.add(
                (getattr(event, "sub_session_id", ""), getattr(event, "tool_call_id", ""))
            )
        elif event.kind == EVENT_COMPLETE:
            # Providers can finish the stream normally after a refusal or cancellation.
            # Never turn that into a success or replay a partial turn on another agent.
            _require_complete_turn(event)
            break
    else:
        raise RuntimeError("agent stream ended without a completion")
    print()
    return "".join(reply)


async def _run(router: HarnessRouter, args: argparse.Namespace) -> int:
    from warding.harness_router.connect import STATUS_NEEDS_LOGIN, STATUS_UNKNOWN, ProbeResult
    from warding.harness_router.limits import HarnessLaneFailure, limit_notice_failure

    kind = args.kind
    cwd = args.cwd or os.getcwd()
    interactive = not args.no_prompt and sys.stdin.isatty() and sys.stdout.isatty()
    try:
        resolution = router.resolve(args.harness, kind=kind)
    except RoutingError as exc:
        print(f"route: {exc}", file=sys.stderr)
        return 2
    lane = resolution.lane
    tried: list[str] = []
    max_hops = router.settings().max_failover
    while True:
        tried.append(lane.id)
        why = resolution.decision.reason if resolution.decision and len(tried) == 1 else ""
        print(
            f"[route] {lane.id} ({lane.label}) · {kind}" + (f" · {why}" if why else ""),
            file=sys.stderr,
        )
        # This attempt's own ticket: a failover attempt records a new one.
        # A named run can prove a previous sign-in refusal obsolete. Keep the
        # exact prior record so a refusal arriving during the turn still wins.
        prior = router.probes.load().get(lane.harness) if not resolution.routed else None
        ticket = router.record_dispatch(lane.id, kind)
        provider = None
        progress = _TurnProgress()
        try:
            provider = _make_provider(lane, cwd)
            await provider.start()
            reply = await _stream_once(
                provider, args.prompt, interactive=interactive, progress=progress
            )
            notice = (
                limit_notice_failure(reply, harness=lane.harness) if not progress.tool_ran else ""
            )
            if notice:
                raise HarnessLaneFailure(notice, reply)
            if not interactive and progress.refused_tools:
                # Some adapters return end_turn with a natural-language refusal.
                # A script must not mistake that for the requested action running.
                raise RuntimeError("tool permission denied; not all requested actions ran")
        except (KeyboardInterrupt, asyncio.CancelledError):
            raise
        except Exception as exc:
            failure = router.record_failure(lane.id, exc=exc, harness=lane.harness)
            can_move = (
                resolution.routed
                and failure in LANE_FAILURES
                and len(tried) <= max_hops
                and (
                    not (progress.produced or progress.tool_ran)
                    or isinstance(exc, HarnessLaneFailure)
                )
            )
            nxt = router.next_lane(kind, tried) if can_move else None
            if nxt is None:
                print(f"\n[route] {lane.id} failed ({failure}): {exc}", file=sys.stderr)
                return 1
            print(
                f"\n[route] {lane.id} unavailable ({failure}); moving to {nxt.id}", file=sys.stderr
            )
            lane = nxt
            continue
        finally:
            try:
                if provider is not None:
                    await provider.shutdown()
            except Exception:
                logger.debug("route run: provider shutdown failed", exc_info=True)
            gc.collect()
        router.record_success(lane.id, harness=lane.harness, dispatch_seq=ticket)
        if prior is not None and prior.status == STATUS_NEEDS_LOGIN:
            try:
                router.probes.save(ProbeResult(lane.harness, STATUS_UNKNOWN), expected=prior)
            except OSError:
                logger.warning("could not update the connection check for %s", lane.harness)
        return 0


# ── check ──

# What `route check` prints for a probe that started the harness. The probe sends
# no prompt, and a harness can open a session on an expired sign-in and fail only
# at the first prompt, so a clean start is not evidence that the sign-in works.
CHECK_AUTH_UNVERIFIED = "auth unverified"


async def _check(router: HarnessRouter, lane_ids: list[str]) -> int:
    from warding.harness_router.connect import (
        STATUS_CONNECTED,
        STATUS_NEEDS_LOGIN,
        STATUS_NOT_INSTALLED,
        login_hint,
        probe_harness,
        setup_for,
    )

    settings = router.settings()
    installed = router.installed(refresh=True)
    lanes = [ln for ln in settings.lanes if ln.enabled and (not lane_ids or ln.id in lane_ids)]
    if not lanes:
        print("no lanes to check (see `warding route status`)")
        return 1
    worst = 0
    unverified = False
    for lane in lanes:
        print(f"  {lane.id:<14} starting…", end="", flush=True)
        result = await probe_harness(
            lane.harness, installed=lane.harness in installed, model=lane.model
        )
        router.probes.save(result)
        status = result.status
        detail = result.detail or (f"{result.models} models" if result.models else "")
        if status == STATUS_CONNECTED:
            # A success or `route clear` empties a lane's cooldown reason and a later
            # lane failure replaces it, so an auth reason still on the lane means its
            # last lane failure was a failed sign-in and no prompt has worked since,
            # even once the rest is over. A clean start cannot contradict that. It
            # counts only for the harness that recorded it: a lane id reassigned to
            # another harness, or a record naming none, stays "auth unverified".
            # Read after the probe, which can take minutes: a routed run that ended
            # meanwhile has already changed the answer.
            used = router.usage_snapshot().get(lane.id)
            if lane_needs_login(used, lane.harness):
                status = STATUS_NEEDS_LOGIN
                detail = "the harness starts, but its last routed run failed sign-in"
            else:
                status = CHECK_AUTH_UNVERIFIED
                detail = f"started, {detail}" if detail else "started"
        print(f"\r  {lane.id:<14} {status:<16} {detail}")
        if status == CHECK_AUTH_UNVERIFIED:
            unverified = True
            continue
        worst = 1
        setup = setup_for(lane.harness)
        if status == STATUS_NEEDS_LOGIN:
            print(f"  {'':<14} log in: {setup.login if setup else login_hint(lane.harness)}")
        elif status == STATUS_NOT_INSTALLED:
            print(f"  {'':<14} install: {setup.install if setup else login_hint(lane.harness)}")
    if unverified:
        print(f"\n{CHECK_AUTH_UNVERIFIED}: the check sends no prompt, so it cannot see an")
        print("expired sign-in. To verify a lane with one prompt:")
        print('  warding route run --harness LANE "reply ok"')
    return worst


# ── init ──


def _init(router: HarnessRouter, *, force: bool, all_harnesses: bool) -> None:
    from warding.atomic_write import atomic_write
    from warding.harness_router.profiles import HARNESS_PROFILES

    path = routing_path()
    if path.exists() and not force:
        print(f"{path} exists; pass --force to overwrite")
        raise SystemExit(1)
    installed = list(router.installed(refresh=True))
    names = installed
    if all_harnesses:
        names = installed + [h for h in HARNESS_PROFILES if h not in installed]
    doc = template_document(names)
    if all_harnesses:
        for lane in doc["lanes"]:
            lane["enabled"] = lane["harness"] in installed
    atomic_write(path, json.dumps(doc, indent=2) + "\n")
    print(f"wrote {path} with {len(doc['lanes'])} lane(s): " + ", ".join(names or ["(none)"]))
    print("edit weight / window_limit / billing per lane to match your plans.")
