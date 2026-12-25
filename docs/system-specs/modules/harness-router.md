# Harness router — send each task to the subscription that should do it

**This is the change-control contract for `src/warding/harness_router/`.**
Read it before changing that package, the `harness` / `kind` fields on
`spawn_run`, or the per-session `acp_backend_override` factory seam. Update it
in the same commit when behavior documented here changes.

Warding docks coding-agent harnesses from one registry — Claude Code, Codex
(ChatGPT), Cursor, Grok Build, OpenCode (OpenRouter and every other provider it
logs into), and the rest of `acp/runtimes.py`. Each is reached through a plan
or account the operator already pays for. Chat sessions run the one harness
`agent.acp_backend` names; the harness router decides which installed harness
takes each unit of work handed to a spawned subagent. It **chooses a harness**; it never
forwards provider traffic, stores a key, or reads a harness's credentials. The
chosen harness runs with its own login, exactly as `agent.acp_backend` would.

**Chat selection is independent of routing eligibility.**
`agent.acp_backend` defaults to `auto`: the runtime registry selects the first
installed runtime, with optional kiro-cli last. A lane's `enabled: false`
excludes that lane from routed work; it does not change the chat backend or
the registry's auto preference. Installation detection does not verify a
subscription or successful login. An operator whose Kiro subscription is
disabled should keep its routing lane disabled and explicitly select an
installed, authenticated alternative for chat when Kiro must not be selected.

Related: [harness-parity](harness-parity.md) (what an added harness may and may
not change), [model-router](model-router.md) (the model plane, which this does
not touch), [subagent](subagent.md) (where routed work runs), [mcp](../../architecture/mcp.md).

## Vocabulary

| Term | Meaning |
|---|---|
| **Harness** | An ACP backend id from `acp/types.py`, spelled for operators (`kiro` for the empty backend). |
| **Lane** | One subscription or account reached through one harness: `id`, `harness`, `billing`, `weight`, `window_hours`, `window_limit`, `daily_limit`, optional `model`, per-kind `affinity`. Two lanes may share a harness (an OpenCode lane on a cheap OpenRouter model for bulk work, another on a strong one for review). |
| **Kind** | What the work is: `plan`, `implement`, `debug`, `review`, `test`, `research`, `docs`, `quick`, `bulk` (`kinds.TASK_KINDS`). The calling agent names it as an enum; the router never guesses it from free text. |
| **Billing** | `subscription` (flat plan with a usage window), `free`, or `metered` (pay per token). |
| **Ledger** | `<data home>/routing/ledger.json`: per-lane dispatch timestamps, outcome counters, cooldown deadline, the harness that produced or cleared the cooldown reason, the lane's event sequence and the sequence of the event that set the cooldown, and a truncated, credential-redacted last error. Never prompts or keys. |

## Objective

Maximum useful work from what the operator already pays for:

1. **Spend flat-rate quota first.** Unused subscription quota is lost at reset,
   so metered lanes compete at `METERED_FACTOR` (0.6) of their score.
2. **Spread load by headroom.** A lane's dispatches in its rolling window are
   compared with its capacity (`window_limit` when stated, else `weight ×
   NOMINAL_WINDOW_DISPATCHES`). A lane near its cap yields to one with room.
3. **Match the task.** Affinity for the kind decides between lanes with similar
   headroom.
4. **Rest a lane in trouble.** A lane resting after a lane-level failure is
   excluded until its cooldown ends; a lane past `daily_limit` is excluded; a
   lane at `window_limit` falls behind every lane with room (`EXHAUSTED_FACTOR`)
   but is not excluded, since a stated limit may be conservative.

`score = billing_factor × (0.6 × affinity + 0.4 × headroom)` (+ a small bonus
for a caller's `prefer`). Scoring (`router.decide`) is pure over settings,
ledger snapshot and the installed set, so it is deterministic and testable
without spawning anything. Ties break by lane order in `routing.json`.

Default affinities live in `profiles.HARNESS_PROFILES`: Claude Code leads plan,
review and docs; Codex leads implement, debug and test; Grok leads research;
Cursor leads quick edits; OpenCode is metered and favours bulk. They are a
starting point for a zero-config install, not a benchmark — `routing.json`
overrides any of them per lane.

## Lanes and `routing.json`

`<data home>/routing.json` holds `enabled`, `max_failover` (default 2),
`route_tasks` (default `false`; see § Task-runner steps) and a `lanes` list. It carries no credentials. With no file, every installed harness
becomes one lane with its built-in profile (`source: "auto"`), and that set
tracks installs without a restart. A present-but-unparseable file degrades to
the detected lanes with a warning: routing is never the reason a gateway cannot
start. Invalid lanes are skipped with a warning, never guessed at. `warding
route init` writes a template from the installed harnesses.

```json
{
  "enabled": true,
  "max_failover": 2,
  "lanes": [
    {"id": "claude-max", "harness": "claude", "billing": "subscription", "weight": 3},
    {"id": "chatgpt-pro", "harness": "codex", "billing": "subscription", "weight": 3},
    {"id": "cursor-pro", "harness": "cursor", "billing": "subscription"},
    {"id": "supergrok", "harness": "grok", "billing": "subscription"},
    {"id": "openrouter", "harness": "opencode", "billing": "metered",
     "model": "openrouter/deepseek/deepseek-v4", "daily_limit": 200}
  ]
}
```

A lane's `model` is spelled for **its own harness** and is sent only to that
harness (H12). A routed subagent never inherits `agent.role_models.subagent`,
which is spelled for the configured default harness.

## Failure classes and cooldowns (`limits.py`)

| Class | Examples | Rest when no reset is stated |
|---|---|---|
| `usage_limit` | "usage limit reached", "5-hour limit", "Insufficient credits" | 60 min |
| `rate_limit` | 429, "rate limit", "overloaded", `AcpTurnStalled` (a harness silent while retrying its provider) | 2 min |
| `auth` | `AcpAuthRequired`, "Authentication required", "run /login" | 30 min |
| `unavailable` | harness binary missing, "is not installed" | 10 min |
| `other` | an ordinary task failure | none — it would fail on any lane |

A stated reset ("try again in 2 hours 5 minutes", "resets 3pm", Claude's
`|<epoch>` suffix) wins over the default, clamped to `[30 s, 8 days]`. Clock
times are read in the host's local zone.

A success clears a lane's cooldown only when its dispatch was recorded after
the failure that set it. A run already in flight when another run hit the limit
counts as a completed run but leaves that rest alone, because finishing its
turn, writing its usage row or passing its tests says nothing about a limit
reached after it started; a later dispatch's success, or `route clear`, lifts
it. `record_dispatch` returns the lane's next event sequence as a ticket, the
success hands it back, and the ledger compares it with the cooldown's sequence
in the same locked write, so the order holds across processes. A dispatch the
ledger could not record (ticket `UNRECORDED_DISPATCH`, 0) clears nothing; a
caller with no ticket clears as before. Sequences are seeded from the
microsecond clock, so a ticket issued before the ledger lost its history (a
corrupt file, a writer that predates these fields) clears nothing unless the
loss lands within that ticket's clock tick; such a writer's own successes still
clear unconditionally. That writer drops both sequences from every lane it
rewrites, so the next recorded dispatch on a lane whose cooldown has no
sequence stamps it first: that dispatch's success and later ones clear it,
older tickets do not.

Some harnesses end a turn normally with the limit notice as the whole reply.
`limit_notice_failure` recognizes short whole failure replies
(`LIMIT_NOTICE_MAX_CHARS`) on a turn that ran no tools. Usage-limit and auth
notices must start the reply. Codex additionally recognizes its exact
`exceeded retry limit, last status: <code> <reason>` notice (a standard HTTP
status and its reason, with no appended explanation) and a complete JSON
provider error with `type: "error"`, an integer HTTP error `status`, and an
`error` object containing string `type` and `message`. These additional
signatures are scoped to the Codex harness. Quoted, fenced, malformed,
explanatory and long responses remain answers, as do ordinary mentions of
HTTP 429 or rate limits. The broader exception classifier is not applied to
successful output.

Codex HTTP 429 failures use `rate_limit` and its short default backoff; that
class is not evidence of exhausted subscription capacity or of the underlying
cause. A structured 429 explicitly typed `insufficient_quota` is
`usage_limit`, and HTTP 401 is `auth`. Other provider request errors,
including unsupported-model HTTP 400, are `other`: failed dispatches with
no inferred cooldown or free lane failover. The explicit failure class wins
over incidental error words in the provider's message.

## Dispatch

### Subagents (`spawn_run`)

`spawn_run` takes `harness` (batch-wide) or `harnesses[]` (one per task), and
`kind` / `kinds[]`. `harness` is `route` (the router picks), a lane id, or a
harness name. The gateway's `POST /api/spawn` resolves it **before** the
submission is counted, so a refusal is an ordinary 400 with a `code`. The
response carries `route` (lane, harness, model, kind, routed, reason).

`SubagentInfo` gains `harness`, `lane`, `route_kind`, `routed`. In `_run_inner`
a set `harness` becomes the factory kwarg `acp_backend_override` and forces the
dedicated-process path (the parent's shared runtime is a different harness).
`state.json` persists `harness` and `lane`, and `continue_conversation`
continues on them: a conversation lives in the harness that ran it.

`SubagentManager._run_accounted` wraps `_run_inner` for a run with a lane:

- records a dispatch, then the outcome, in the ledger;
- on a lane-level failure of a **routed** run with no tool activity, not a
  continuation, not user-stopped, and within `max_failover` hops, tears the
  session down and re-runs on `router.next_lane(kind, tried)`, firing
  `subagent_retrying` with `{lane, harness, failed_lane}` and a
  `subagent.harness_failover` SEL record;
- an explicit pin (`routed=False`) never moves; its failure still rests the lane.

A run with no lane passes straight through: the unrouted path is unchanged.

### Task-runner steps

Opt-in with `route_tasks: true`; off, every step runs on the configured agent
exactly as before (invariant 2). The run fixes the choice when it first
executes (`Project.route_steps`, persisted). `task_routing.StepRoute` applies the
subagent rules to a step, with two differences that follow from a step being
retried by the task runner rather than re-run from scratch:

- the planner names the step's kind (`Task.kind`; unnamed routes as
  `implement`), and the self-review is its own dispatch of kind `review` that
  prefers a lane on a different harness than the one that did the work;
- a lane-level failure always releases the lane, so the next attempt goes to
  the next best one. It is a free move (not counted as an attempt) only before
  any tool ran and within `max_failover` moves per step; after tool use (including approved child permissions and child tool notifications) it
  costs an attempt instead of being refused, because the task runner retries
  the step with the previous error in the prompt either way.

As for routed subagents, a turn that ends normally with only the harness's
limit or login notice as its reply (`limit_notice_failure`) and ran no tool is a
lane failure (`HarnessLaneFailure`), not a result. Notice text is credential and
exfiltration-URL redacted before it enters exceptions or logs. A routed review that fails at
lane level moves to the next lane for free in the same way; any other review
failure stays non-blocking. The review collector observes native child tools
by their tool-call ids too, so a review that performed child tool work is not
replayed on another harness; text-only child activity does not count.

A step also keeps its lane across a pause or gateway restart: the executor
saves the lane and its model on the task (`Task.lane_id`, `Task.lane_model`)
before every dispatch, and `StepRoute.for_task` restores them instead of
re-scoring headroom that the step's own dispatch already reduced. The router
never swaps the saved lane for another provider. (Task-step sessions are
stateless, so a resumed step is a fresh conversation on that lane, not a native
session reload.) If it is gone, disabled,
re-pointed at another harness, not installed, resting, or at its daily cap, the
resume fails closed with `RoutingError` (`lane_unavailable` / `daily_cap`) and
records no dispatch. A step that fell back to the configured agent resumes there.
A restored lane's first lane-level failure costs an attempt, since it may have
worked already. Contract and persistence: [taskrunner](taskrunner.md) § Step
Routing.

A step keeps its lane across ordinary retries, runs on a dedicated provider for
the lane's harness and model (`open_task_session(acp_backend_override=,
model=)`), and never receives a role-model pin (H12). Each sticky retry checks
the lane's current hard daily dispatch cap before reserving usage; reaching the
cap refuses the retry without moving its conversation to another lane.
Selection refusal is terminal without a fabricated dispatch outcome, another
attempt, or a live-session reset. Execution success is recorded only after its
automatic verification tests pass, with that attempt's dispatch ticket and the
harness it ran on, so it lifts only a cooldown recorded before the attempt was
dispatched, and only while the lane still runs that harness; red tests record
an ordinary failed attempt on the same lane, never a harness outage inferred from test-output prose. Cross-lane process moves are governed by
`max_failover` and the task attempt budget, not ordinary process recovery.
Initially no eligible lane runs the step on the configured agent unless a
hard daily cap excluded a candidate; budget refusal never falls back unaccounted. After a lane failure, exhausting the
eligible lanes fails the step rather than retrying a cooling harness without
lane accounting. Dispatches and outcomes go to the same ledger as
other routed work. Parallel step selection and dispatch recording share a
process-local transaction, so each gateway step reserves its usage before the
next step scores the ledger; model execution remains parallel. The ledger is
shared with subagents, so a limit hit by a step rests that lane for every later decision.
This transaction serializes task steps in this process only; existing subagent
resolve/dispatch calls and other processes do not share its reservation lock.
Contract for the runner side: [taskrunner](taskrunner.md) § Step Routing.

### The provider-factory seam

`WardingConfig.create_provider_factory()`'s closure takes an optional
`acp_backend_override`. Absent, the configured `agent.acp_backend` is used
exactly as before. Present, `resolve_acp_backend_override` maps `kiro` to `""`
and **raises** on an unknown value — an override is an explicit per-call choice,
and running a different harness than the one named is what H3/H8 forbid. The
warm pool is bypassed with decision `bypass_harness`: pooled processes run the
configured backend and a claim only re-keys and re-models them.

The model the factory hands the provider is scoped to the harness that will run
it, never to the configured default (H12). A caller's `model_override` — the
lane's own model, spelled for its harness — wins outright, passed through
untouched except on the kiro namespace, where a canonical registry key is
translated with `model_registry.to_acp_id`. With no explicit pick, a **named**
Kiro pin (the named kiro agent's model slot) is allowed whenever the target
harness is in the kiro namespace (`ACP_BACKENDS_KIRO_MODELS`, kiro + kas), while
the configured global `agent.model` applies only when the target harness is the
configured one — so an override onto kiro from a Codex-configured install does
not inherit the Codex model, and a foreign **configured** harness keeps the
`agent.model` the operator pinned, spelled for that harness, while the value
derived from the kiro agent spec is never sent to it. No model id crosses a
distinct harness identity in either direction. `auto` is resolved once, at
provider creation, with `acp.runtimes.select_runtime`: the provider receives the
**concrete** backend, so the model namespace and the running harness come from a
single decision. `auto` is retained, and no model inherited, only when no
runtime resolves.

**Caution.** Because the provider now receives the concrete backend, an existing
session persisted under `auto` may see a single provider-switch replay after
upgrade. Live behavior is unverified.

### Terminal (`warding route run`)

Automatic routing and the pick previews exclude every lane of a harness with a recorded `needs_login` probe. A routed sign-in failure also excludes its own lane while the ledger records that failure for its current harness. Waiting out a cooldown is not proof of sign-in. Explicit targets stay available: sign in, then run `warding route run --harness LANE "Reply OK"`. Success clears the earlier refusal, not one received during the turn. A new connection check can replace a probe but cannot prove a failed prompt now works. “Eligible” is not a guarantee that an account has quota.

Both one-shot chat and route commands fail on an incomplete stream or abnormal stop, including cancellation. A noninteractive routed run also exits nonzero on a declined tool request, even when the adapter finishes with a written explanation. A refusal is not itself a reason to retry on another lane.

Runs one prompt on the resolved lane with the same failover rules, streaming to
stdout. Tool permission requests are asked at the terminal when both ends are a
TTY, else denied (`--no-prompt` forces deny). It warms the sandbox probe before
the event loop starts, because the probe never runs on a live loop. Approved
permissions, tool-call notifications and native child tool activity all mark
tool work: failure notices cannot replay those turns. Refused permissions and
text-only child notifications do not imply a tool ran. A pending tool
notification followed by a refusal is excluded by its session-scoped call
id; that refusal cannot erase earlier text, another child's work or an
approved tool. Id-less tool activity remains conservative evidence of work.

## Connecting harnesses (`connect.py`)

Warding never performs a sign-in and never sees a credential. "Connecting" an
agent means running that agent's own login command, then probing it.

- `HARNESS_SETUP` holds the install and login shell commands and a docs URL for
  the featured subscriptions (Claude Code, Codex, Cursor, Grok Build, OpenCode).
  Claude's install names `@agentclientprotocol/claude-agent-acp` too: Warding
  drives Claude Code through that adapter, which the `claude` CLI does not ship.
  Other registry harnesses show their runtime `login_hint` instead.
- `probe_harness` starts the harness exactly as a session would (provider
  factory, sandboxed, `acp_backend_override`) and runs `initialize` +
  `session/new`. **No prompt is sent, so a probe spends no plan quota.** The
  outcome is one of `connected`, `needs_login`, `not_installed` (including a
  missing adapter), `timeout`, `error`, and is persisted with a redacted,
  truncated detail and the models the harness advertised (`advertised`, its own
  ids, at most `PROBE_MODELS_MAX`) in `<data home>/routing/harnesses.json`.
  `warding route check` and the dashboard share it. The complete read/merge/
  atomic-replace transaction holds `platform_compat.file_lock` on the stable
  sibling `harnesses.lock`, shared by all harnesses and store instances.
  Concurrent completions retain each harness and its advertised model ids.
- **A probe does not verify sign-in.** A harness can open a session on an
  expired login and fail only at the first prompt: claude-agent-acp has probed
  `connected` while a routed prompt on it failed with "OAuth session expired".
  So `warding route check` prints a `connected` probe as `auth unverified`,
  names `warding route run --harness LANE` as the verifier, and exits 0. It
  prints `needs_login` with the login command, and exits 1, when the lane's
  ledger `cooldown_reason` is still `auth` and the ledger's `harness` is the
  lane's current harness: a success dispatched after the failure, or `route
  clear`, empties that reason, so it means no prompt dispatched on that harness
  after a failed sign-in has worked, even after the rest expired. A lane id
  reassigned to another harness, or a record that names no harness, stays
  `auth unverified`. The ledger is read after that
  lane's probe returns, so a routed run that ends during a minutes-long probe
  counts. An ordinary task failure retains
  both the cooldown reason and its producing harness; it cannot attribute an
  older sign-in failure to the harness that ran that task. A success from a
  harness the lane no longer runs (a run that outlived a reassignment) counts as
  a completed run but leaves the failure state alone, because it says nothing
  about the harness the lane runs now; a success on the current harness,
  dispatched after the failure, clears it, whichever harness recorded it. The
  ledger resolves the lane's current
  harness itself, while it holds its lock, so a reassignment and a failure
  recorded for the new harness cannot land between the lookup and the write.
  The stored probe
  status stays `connected`; the gates below read it as "the harness starts".
- **A refused start records `needs_login`.** When a spec-family harness answers
  the handshake with ACP's `auth_required` (`AcpAuthRequired` carrying its
  `backend`), the chat turn, the eager session start and the side-chat turn each
  save a `needs_login` probe result for that harness. `/api/models` and Settings
  > Agents & plans read it, so a signed-out agent says so before and after the
  first send instead of showing nothing. That is the only thing they record: the
  Kiro prerequisite latch (`mark_signed_out`) belongs to kiro-cli and KAS alone,
  so Codex being signed out never marks kiro-cli signed out. The record is replaced
  by the next probe: Check in Agents & plans, the model picker's Check again,
  `warding route check`, or a session that advertises models and **started after
  the record** (`SessionManager.provider_started_at`, the time the session was
  registered, which happens only after its start succeeded). A session that was
  already resident when the refused start happened holds a list an earlier login
  produced, so `/api/models` ignores it while a `needs_login` record is newer and
  keeps answering `auth_required`; a session whose start time is unknown is
  treated the same way.
- `service.check_harness` (probe now) and `service.verified_connection` (reuse a
  `connected` probe younger than `max_age_secs`, else probe) hold one lock per
  harness, so a double-clicked Check or a burst of gated requests starts one
  process. The dashboard's readiness gate uses the latter; see below.
- Settings ▸ **Agents & plans** (`website/src/pages/settings/AgentsPanel.tsx`)
  renders one card per agent: status, Install / Sign in (typed into the
  dashboard's dock terminal, or copied when the terminal is off), Check, and the
  lane controls (use for routing, billing, plan size, window limit, model),
  plus the current pick per kind. On first load it probes every installed agent
  that was never checked. Every displayed word is a catalog key; commands and
  statuses are machine data. A `needs_login` card shows the "Needs sign-in" badge,
  Sign in and the command row, and never the probe's own `detail` (an older record
  can still hold a raw JSON-RPC error); `error` and `not_installed` still show it.
  The task-step routing switch writes `routing.json`, not the main config
  hierarchy. Its `routing.route_tasks` UI key supports direct Settings links
  and highlighting; the drift guard validates this separate namespace against
  routing.json's editable fields and parser, not the main config schema.
- The first-run gate shows the same panel in compact form above the Kiro steps,
  with **Continue with these agents** once any agent is connected
  (`POST /api/kiro-prerequisite/complete-with-agents`). kiro-cli is optional. The
  compact form carries no chat harness picker: first-run leaves `agent.acp_backend`
  on `auto`.

## Choosing the chat harness

Chat runs one harness, `agent.acp_backend`. Two dashboard surfaces read and write
it. Settings ▸ **Agents & plans** opens with a **Chat harness** radio group;
routing (below it) only decides where subagent tasks go, and the description says
so. The composer's harness chip opens the same choice as a menu (see
[the chat names its harness](#the-chat-names-its-harness) below). Both save
through `useSetChatHarness` (`website/src/hooks/useChatHarness.ts`), so they share
one write, one error wording and one refetch rule.

**The list is the gateway's, never the page's.** `GET /api/routing/harnesses`
carries a `chat` block, built by `HarnessRouter.chat_view`:

| Field | Meaning |
|---|---|
| `configured` | `agent.acp_backend` read fresh (not the session manager's copy, which moves only at the next cold start), spelled for operators: `auto`, a harness id, `kiro` for kiro-cli (never the empty backend string) |
| `selected` | What a new chat runs now. `auto` resolves with `acp.runtimes.select_runtime`, the provider factory's own rule; `""` when nothing is installed |
| `choices[]` | `id`, `label` (product name, untranslated), `installed` (`true` / `false` / `null`), `status`, `setup` (`install`, `login`, `docs_url`, or `null`), `hint`; the `auto` entry also carries `resolves_to`, the harness `auto` would pick now (`""` when none is installed), which stays the same whichever harness is configured |

`choices` is `auto` (`label: ""`, `installed: null`, `status: ""`; the dashboard
words it), then the featured harnesses (listed not-installed rather than hidden,
so the operator sees what to install), every other installed harness, **the Kiro
harness unconditionally** (H1: it stays selectable whatever the host has), and the
configured harness when it is none of those (KAS). Membership is the
`ACP_BACKENDS_SELECTABLE` test (`lanes.is_routable_harness`) and nothing else, so
a name the loader would degrade to `auto` is never offered. `installed` is `null`
for a harness outside the runtime registry (KAS has no install probe) and the
dashboard leaves it selectable. `status` is the last probe (`connected`,
`needs_login`, `error`, `timeout`) or `unknown` when never probed, and
`not_installed` whenever `installed` is `false`, whatever an older probe recorded.

**The write is the existing validated config path**, `PATCH /api/config/warding`
with `{"path": "agent.acp_backend", "value": "<id>"}`. Its validator is
`resolve_acp_backend_override`, the one `warding config set agent.acp_backend`
runs, so the two cannot disagree: an unknown harness is refused `400` with
`code: "unknown_harness"` and nothing is written (the loader would otherwise
degrade it to `auto` silently, H3). A non-string value is refused with the same
code. Neither path refuses a harness for being uninstalled or signed out: the
dashboard control disables an uninstalled entry with its reason (Kiro included,
because a chat on it could not start), and keeps a signed-out one selectable with
its `setup.login` command beside it, because signing in after choosing is the
usual order and the harness reports its own failure on the turn. After the file
write the handler calls `SessionManager.refresh_defaults()` (best effort: a failed
rebuild is logged and the next cold start retries, see
[session.md](session.md#harness-changes-on-disk)), so the models list and the
warm pool follow at once and no restart is needed.

**What changes, and what does not.** The setting applies to NEW chats. A chat
that is open keeps the harness its process runs (an ACP session cannot be moved
to another agent) until it ends, and the page says so. The write lands in
`config.json`; `config.local.json` outranks it, so the page re-reads the merged
value after saving and says when an overlay kept a different harness.

### The chat names its harness

`DashboardState.serialize_slot` adds
`harness: {"id", "label"} | null` to every slot, read from
`_ChatSlot._harness_backend`: the backend of the slot's latest turn's live
provider (`providers.acp.provider_backend`, positive on the client's backend
string, both provider shapes). A turn whose session failed to start (a harness
that is not signed in) records `SessionManager.targeted_backend()`, the concrete
backend the cold start targeted (read after it adopted a changed config), so the
failure card and the label name the same harness. `targeted_backend` is not
`resolved_backend`: that one answers kiro-cli when `auto` finds no installed
runtime, which is a routing fallback and not an attempt, so the label would name
a harness nothing started. Here that case, an unreadable config and a provider
that cannot name its backend all leave the label null, and the null replaces a
previous session's value rather than keeping it. The label is never a guess from
config, which has moved on once `agent.acp_backend` changes under an open chat.
A change is pushed with `push_slots_update()` at once, from the turn's session
acquisition and from the eager spawn once its session has survived the
deleted-slot and changed-binding checks (a session removed by either runs nothing,
so it is never labelled); the browser's snapshot predates the session, and the
next ordinary update could be the end of a long response. Not persisted; a
restart has nothing to say until the next turn starts a process.

The composer shows the label in a chip beside the model
(`data-testid="composer-harness"`, `ComposerHarnessPicker`). On a shelf narrower
than 440px the chip collapses to a `Cpu` mark. Its accessible name and tooltip
are "Running on {name}". A chat with no turn yet has no label, so the chip names
`chat.selected` instead, with the tooltip "New chats start on {name}". A pick
drains the warm pool, so that chat's first message starts on the new pick.

The chip opens a menu (`composer-harness-menu`) with every `chat.choices` entry as
a `menuitemradio` (`composer-harness-<id>`). Not-installed entries are disabled.
A `needs_login` entry is marked "Needs sign-in" and stays selectable. `auto` shows
the harness it resolves to. The menu stays open after a pick, so the check mark
moves in view. When the chat already runs on a harness, the menu says that the
pick applies to new chats and that this chat stays on its harness. The chip keeps
naming the harness the chat actually runs on. When the gateway returns no `chat`
block, the chip is the plain label with no menu. The E2E gate covers the menu in
`website/playwright/composer-harness.spec.ts`.

## The dashboard on a non-Kiro agent

The session manager resolves the harness new dashboard turns run on
(`SessionManager.resolved_backend()`: `agent.acp_backend` with `auto` resolved
through `acp.runtimes.resolve_backend`, cached for 60 s). Everything that used to
assume kiro-cli reads it:

| Surface | kiro-cli / KAS | Any other agent |
|---|---|---|
| Regenerate, edit-resend, rewind, `/v1/chat/completions` | Kiro prerequisite gate | `verified_connection` (5 min, 45 s budget); 503 `harness_not_connected` unless `connected` |
| `/api/models` | `kiro-cli --list-models` | that agent's advertised models: session or probe; `auto` first; 503 `harness_models_pending` while neither exists; 503 `auth_required` (with `harness`, `agent`, `login`) when no current list exists and the last start was refused for want of a sign-in (a resident session's list counts only if the session started after that refusal) |
| `/api/sessions/usage` | Kiro credit scrape | `{"available": false, "reason": "harness_not_kiro"}` (pill hidden) |
| Task runner steps | shared `AcpRuntime` | one dedicated provider per step on the configured agent |
| Background one-liners | `_bg` runtime session | provider-backed `_ProviderBgSession` |

Membership is `ACP_BACKENDS_KIRO_READINESS` (gates) and
`ACP_BACKENDS_ACP_RUNTIME` (runtime hosting), both positive sets (H5/H6). An
unreadable active backend answers kiro-cli, which keeps the fail-closed Kiro
gate.

## Surfaces

| Surface | What |
|---|---|
| `warding route` / `route status [--json]` | Lanes, windows, 24h use, cooldowns and last error, current pick per kind |
| `warding route pick KIND` | Rank every lane for a kind (twin of `route_task`) |
| `warding route run [-k KIND] [--harness T] PROMPT` | One prompt on the routed lane, with failover |
| `warding route check [LANE…]` | Start each harness once (initialize + session/new, no prompt): installed? starts? A start reads `auth unverified`; a lane whose last routed run failed sign-in reads `needs_login` |
| `warding route init [--force] [--all]` | Write `routing.json` from the installed harnesses |
| `warding route clear [LANE]` | Lift a cooldown early |
| MCP `route_task(kind, prefer?)` | Read-only ranking for the agent splitting the work |
| MCP `spawn_run(harness, harnesses[], kind, kinds[])` | Routed or pinned dispatch |
| `GET /api/routing/status` | Same payload as `route status --json` |
| `GET /api/routing/decide?kind=&role=&prefer=&exclude=` | One decision; "no lane" is a 200 with `code: no_lane` |
| `POST /api/routing/cooldown/clear {lane?}` | Clear one lane with `{"lane":"codex"}` or all lanes with `{}`. Invalid input returns `400` and leaves cooldowns intact. |
| `GET /api/routing/harnesses` | Every connectable agent: installed, last probe, setup commands, its lane, picks per kind, and the `chat` block (the chat harness and its choices) |
| `POST /api/routing/harnesses/{harness}/check` | Probe one agent now (one at a time per agent) and record the result |
| `PUT /api/routing/settings` | Change routing.json switches (`route_tasks`); `400` `invalid_settings_edit` on an unknown field or non-boolean value. Same materialize/refuse rules as the lane edit |
| `PUT /api/routing/harnesses/{harness}/lane` | Edit that agent's lane (`enabled`, `billing`, `weight`, `window_limit`, `daily_limit`, `model`) in `routing.json`; `400` `invalid_lane_edit` on a bad value. A missing file is materialized from the detected lanes; a broken one is refused, never overwritten |

The router owns the usage ledger. Callers clear cooldowns or read a detached usage snapshot through the router.

`/api/routing` is a mixed internal path (MCP secret or dashboard cookie).
Handlers do their file I/O off the event loop.

## Invariants

1. **Choose, never forward.** No provider traffic, keys, or credential reads.
   OpenRouter reaches Warding as the OpenCode harness logged into it.
2. **Unrouted is unchanged.** No lane ⇒ `_run_inner` directly; no override ⇒
   the configured backend; the Kiro path gains no conditional (H13). Task-runner
   steps route only when `route_tasks` is on.
3. **Explicit beats routed.** A named lane or harness never silently moves.
4. **Only lane failures move work, only before activity.** An ordinary task
   failure never rests a lane; a run that executed a tool never re-runs.
5. **Accounting never fails a run.** Ledger and settings errors are logged and
   swallowed; a corrupt ledger starts fresh, and dispatches already in flight
   then cannot clear a cooldown.
6. **No secrets at rest.** The ledger stores redacted, truncated error text.

Pinned by `test/test_harness_router.py`, `test/test_harness_router_notices.py`,
`test/test_harness_probe_store.py`, `test/test_harness_readiness_gate.py`,
`test/test_task_routing.py`, and the per-harness cases in `test/test_session.py`.
Those are unit and integration tests with the harness faked; no routed run on a
live harness, and no OpenCode session, is recorded as verified yet.
