# Warding

**Switch agents. Keep your place.**

Warding brings your coding agents together in one Mac app.

## Positioning

For developers who want a second pair of eyes without reconstructing a task
in another chat. One agent writes, the other reviews, and you decide what
goes back. Second opinion works in either direction between Codex and Claude
Code. Share the selected Git diff and goal, not the author’s transcript.
Each finding links to a line in that revision. If the patch changes, review
the new revision before requesting fixes.

The original agent keeps its conversation, model menu and capacity meter.
Changing the default for new chats still leaves existing conversations alone.

## Who it is for

Start with a Mac, an installed agent and its existing login. Try a small
review while you watch. Warding is not a hosted workspace or a promise of
safe unattended work. Approvals are opt-in: set `agent.approval_mode` to
`interactive` for gated tool calls. Native operations can bypass the gate.

## What it is

1. **The docked harness, and a router for subagents.** A registry of ACP
   runtimes (`src/warding/acp/runtimes.py`): Cursor, Claude Code (via the ACP
   project's `claude-agent-acp` adapter, fetched with `npx` on first run),
   Codex, Kimi, DeepSeek Harness, Goose, Grok, OpenCode, Pi, Droid, and
   kiro-cli last and optional. `agent.acp_backend` defaults to `auto`; pin an
   id to choose. Each chat keeps its original harness; schedules, memory and channels stay when you switch. Spawned
   subagents can be routed to another installed harness by the harness router
   (flat-rate quota before metered, task kind, cooldown after a usage limit or
   failed login); it picks a harness and never forwards provider traffic.
   Verification status per harness is the matrix in
   [README](README.md#the-harness-you-choose-and-where-subagents-go); OpenCode
   and the router are registered and unit-tested, not verified at runtime.
2. **The desk.** The gateway this tree inherited: web dashboard, CLI, ten chat
   apps (five with approve buttons, WhatsApp typed, four chat-only), cron with
   a template gallery, a walk-away task runner with checkpoints, subagents,
   memory, lessons and skills, Agent Worlds, 21 built-in apps, 18 themes, 12
   dashboard languages.
3. **The charter.** The four articles in
   [README](README.md#the-rules-it-cant-open): a keystone policy the agent
   cannot read or write, credential redaction, an HMAC-chained audit log, and
   `POLICY ∩ PROFILE` at Warding's own gate. Scope and fail-open rows are in
   [`SECURITY.md`](SECURITY.md).
4. **A model catalog that lists names.** `warding up` starts a loopback
   listener (`src/warding/model_router/`) that serves `/health` and
   `/catalog`. Completion routes answer `501`. It forwards nothing, holds no
   keys, and is never a headline. The docked harness answers with the models
   it already serves. If the listener is down, the gateway still runs.

## Offers

One [free Mac beta](https://warding.dev/quickstart/), by Myrmitis, with a
[source path](https://warding.dev/source/) for the CLI and browser dashboard.
No checkout, signup or paid setup. Provider fees and limits still apply.

## What it is not

- **Not a parallel-agent GUI.** Chat runs the one harness you choose; the
  router picks a harness for each spawned subagent, which runs in the
  background, not in a pane you watch. If you are at the keyboard watching
  several agents, use a tool built for that.
- **Not a model router.** The catalog lists names; it forwards no traffic and
  takes no provider keys.
- **Not a hosted service.** No account with us, no cloud sessions, no
  multi-user or team features today. Single owner per install.
- **Not audited.** Unaudited by a third party; say so wherever the charter is
  described.

## CLI

`warding` is the CLI, the one console script.

| Command | Role |
|---|---|
| `warding setup` | Install agent config, pick the harness, mark first run complete. |
| `warding up` | Dock the agent and serve the dashboard on loopback. |
| `warding planes` | The docked harness and the catalog in one snapshot (`--json`). |
| `warding doctor --quick` | Verify the install without serving. |
| `warding service install` | Run the same gateway as a systemd unit or launchd agent. |
| `warding chat`, `run`, `cron`, `spawn` | Chat, walk-away tasks, schedules, subagents. |
| `warding route` | The harness router: lanes, cooldowns, the pick per kind of work (`status`, `pick`, `run`, `check`, `init`, `clear`). |
| `warding security events`, `audit`, `verify` | Read and verify the audit log. |
| `warding policy show`, `validate`, `explain` | Inspect the policy and profiles. |
| `warding router catalog` | The names-only model catalog. |

In development, not yet in the tree: `warding charter` (render the effective
policy as articles), `warding audit verify` (one-command chain status and
export), `warding switch <runtime>` (change harness with a carried-over list).

```json
{
  "agent": {
    "provider": "acp",
    "acp_backend": "auto"
  }
}
```

## Identifiers

Python package `warding`. Data-home env `WARDING_HOME`; the CLI uses `~/.warding`
and the packaged Mac app uses `~/.warding-desktop`. GitHub slug `myrmitis/warding`. Electron package name
`warding-desktop`. Site: https://warding.dev.

## Authority

Identity and envelope: [`WORKING_BRIEF.md`](WORKING_BRIEF.md). Agent overlay:
[`WARDING.md`](WARDING.md). Name decision:
[ADR 0008](docs/adr/0008-product-rename-warding.md). Harness facts:
[`TREE.md`](TREE.md). Provenance:
[`docs/provenance/README.md`](docs/provenance/README.md).
