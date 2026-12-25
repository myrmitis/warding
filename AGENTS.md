# Rules for AI Assistants

**This file is a ROUTER, not a manual.** It carries only the rules whose violation
causes damage before a pointer could be read. Everything else is a link you MUST
open before touching that subsystem: see
[Read before you touch](#read-before-you-touch). The frontend has its own router,
[`website/AGENTS.md`](website/AGENTS.md).

**Product overlay:** this checkout is **Warding** (`myrmitis/warding`).
Read [`WARDING.md`](WARDING.md) (the overlay, with the NO-SAY list) and
[`WORKING_BRIEF.md`](WORKING_BRIEF.md) before any product, brand, CLI, or
model-catalog change. Product / architecture / roadmap overlays:
[`PRODUCT.md`](PRODUCT.md), [`ARCHITECTURE.md`](ARCHITECTURE.md),
[`ROADMAP.md`](ROADMAP.md). The package, CLI, data home and environment prefix
all carry the product name (`warding`, `~/.warding`, `WARDING_*`).

**Progress and memory:** GitHub issues own status for bugs, features, and
stories; ADRs ([`docs/adr/`](docs/adr/README.md)) own the *why*;
[`docs/TASK_MAP.md`](docs/TASK_MAP.md) is a dated local handoff for work in
flight. The task map carries the session start/finish steps; the operator's
`~/dev/memory/INDEX.md` is a reference, not authority. Record work in place —
commit and push only when explicitly authorized.

## Read before you touch

Load the doc for the row you are working in **before** you change code. The code
wins when they disagree (see [Specification management](#specification-management)).

| If you are touching… | Read first |
|---|---|
| `platform/`, editions, CPP seam, governance | [platform-context](docs/system-specs/modules/platform-context.md) + [governance](docs/system-specs/modules/governance.md) |
| `security.py`, `hooks.py`, denied commands, sensitive paths | [security](docs/system-specs/modules/security.md) + [sel](docs/system-specs/modules/sel.md) |
| the security model as a whole, threat boundaries | [security-deep-dive](docs/architecture/security-deep-dive.md) |
| `computer_use/` | [computer-use](docs/system-specs/modules/computer-use.md) |
| `acp/`, kiro-cli transport, providers | [acp-client](docs/system-specs/modules/acp-client.md) + [providers](docs/system-specs/modules/providers.md) |
| `model_router/`, built-in catalog (no provider forwarding) | [model-router](docs/system-specs/modules/model-router.md) |
| `harness_router/`, `routing.json`, routed `spawn_run`, `warding route` | [harness-router](docs/system-specs/modules/harness-router.md) + [harness-parity](docs/system-specs/modules/harness-parity.md) |
| the product overlay (`WARDING.md`), product identity, the thesis | [`WARDING.md`](WARDING.md) + [`WORKING_BRIEF.md`](WORKING_BRIEF.md) + [`PRODUCT.md`](PRODUCT.md) |
| adding or adapting an agent harness (BYO, KAS, claude seam) | [harness-parity](docs/system-specs/modules/harness-parity.md) (invariants) + [harness-parity-gate](docs/ci/harness-parity-gate.md) (CI) |
| sessions, slots, session keys, PIDs | [session](docs/system-specs/modules/session.md) + [history](docs/system-specs/modules/history.md) |
| session summaries, the chat summary panel, intent extraction | [session-summary](docs/system-specs/modules/session-summary.md) |
| memory, embeddings, vectors, lessons, skills, hooks | [memory-skills-hooks](docs/system-specs/modules/memory-skills-hooks.md) |
| MCP servers or tools (adding, changing, statelessness) | [mcp](docs/architecture/mcp.md) |
| apps, App Kit, manifests, app agents | [app-kit-platform](docs/system-specs/modules/app-kit-platform.md) + [app-kit/](docs/app-kit/README.md) |
| artifacts, companion chat | [artifacts](docs/system-specs/modules/artifacts.md) |
| cron, learn, dashboard handlers | [learn-cron-dashboard](docs/system-specs/modules/learn-cron-dashboard.md) |
| Slack, Discord, any channel, messaging, approvals | [messaging](docs/system-specs/modules/messaging.md) + [slack-gateway](docs/system-specs/modules/slack-gateway.md) |
| subagents, spawn, orphan recovery | [subagent](docs/system-specs/modules/subagent.md) |
| task runner | [task](docs/system-specs/modules/task.md) + [taskrunner](docs/system-specs/modules/taskrunner.md) |
| `workflows/` (the dynamic-workflow engine) | [workflows](docs/system-specs/modules/workflows.md) + [workflow-gates](docs/system-specs/modules/workflow-gates.md) |
| themes | [themes](docs/system-specs/modules/themes.md) + [theming-contract](website/docs/theming-contract.md) |
| anything under `website/` | [`website/AGENTS.md`](website/AGENTS.md) |
| user-facing strings, dates, numbers, sort order | [i18n-catalog](website/docs/i18n-catalog.md) (authoring) + [i18n-gates](docs/ci/i18n-gates.md) (CI) |
| tests: flakes, speed, fixtures, sharding, side effects, conftest isolation | [testing-conventions](docs/system-specs/common/testing-conventions.md) + the [writing-tests](src/warding/builtin_skills/warding-dev/writing-tests/SKILL.md) skill |
| browser E2E | [e2e-gate](docs/ci/e2e-gate.md) |
| CI, PR flow, review gates | [ci-and-reviews](docs/ci/ci-and-reviews.md) + [CONTRIBUTING.md](CONTRIBUTING.md) |
| constants, magic numbers, where a limit lives | [code-style](docs/system-specs/common/code-style.md) |
| injected `[Cron notification]` / `[Subagent completion event]` | [injected-messages](docs/system-specs/common/injected-messages.md) |
| build, install, dev mode | [CONTRIBUTING.md](CONTRIBUTING.md) + [install](docs/guides/install.md) |
| Windows / cross-platform process, signal, lock, metrics | [windows-install](docs/guides/windows-install.md) + the shim table below |
| a release, or `CHANGELOG.md` | [release](docs/build/release.md) |
| errors, retries, user-facing failure text | [error-handling](docs/system-specs/common/error-handling.md) |

## Never re-introduce (scrubbed internals)

This repo is a public OSS tree. Never re-add:

- **Build/infra:** vendor-internal build systems, reviewer-routing files and
  private package registries. setuptools + public PyPI / public npm only.
- **Services/auth:** vendor-specific SSO or federated login, managed tunnels,
  hosted telemetry ids, and integrations with private MCP, ticketing or
  document services.

- **OSS-flipped defaults:** always-on in-process embeddings, Piper TTS by default,
  a default-open Slack enterprise gate, lazy STT extras.
- **Removed surfaces:** the Channels app is hidden from the App Store and the
  Board app is removed. Do not restore them.
- Generate brand assets through `assets/brand/build.py`.

- Explain changes to `scripts/company-name-allowlist.txt` in the PR.

Keep scrubbed internal identifiers out of documentation too.

## Security invariants (do NOT weaken)

- **`CONTRACT_VERSION` stays pinned at 1 pre-launch.**

- Do not introduce `computer_use.*` governance scopes, approval ordinals, or pointer permits.

## Model selection

Do not introduce hardcoded model fallbacks outside the registry and declared seam exceptions.

- Resolve caller-selected models with `acp.client.resolve_usable_model`; reject unavailable explicit user selections.
- **Pickers** MUST list options from `GET /api/models` (the advertised set), never
  a static in-code list.

- **Entitlement check:** always the shared predicate
  `acp.client.model_is_unusable(id, advertised)` (with `advertised_model_ids(...)`);
  an empty/unknown advertised set means "allow". Never hand-roll a membership test.

## Harness parity: runtime selection and capability boundaries

- **An added harness ADAPTS, it does not widen.** It may only fit itself to the
  seams the Kiro harness already runs through: no new conditional, required
  argument, awaited step, or failure mode on the Kiro path, and no collapsing a
  per-harness literal (spawn argv, `PROTOCOL_VERSION`, client capabilities) into
  one form every harness accepts. A harness that cannot land without changing the
  Kiro path does not land yet.

- Require evidence before adding a harness to a capability or sandbox membership set.

- **Registration is additive at the seam** — `platform/interfaces.py`'s
  `ProviderRegistry`, a v1 addition with no `CONTRACT_VERSION` bump. A new
  provider capability lands on the `LLMProvider` ABC with a safe default, never
  as a `hasattr` probe on the Kiro path.

## Specification management

- **Code is the source of truth** (owner decision, 2026-11-22; shared rule in
  [laqaer/agent-config](https://github.com/laqaer/agent-config/blob/main/AGENTS.md)).
  Specs that describe the code drift from it and mislead agents.
- MUST read the relevant spec under `docs/system-specs/modules/` before changing
  the code it covers. Treat it as orientation, then check it against the code.
- MUST NOT add new prose that describes how the code works. Express a design in
  names, types, invariants and tests. A short comment may give a reason the code
  cannot show.
- When a change makes a spec wrong, delete or cut the wrong text in the SAME
  commit. Do not rewrite it at greater length. Keep invariant ids (such as `H7`),
  security boundaries and authority limits, because tests and reviews cite them.
- Put a task's plan or spec in its issue or PR.

- MUST NOT create additional markdown files unless explicitly instructed.
- Do not add new task specs to `docs/task-specs/`. It is an archive, never
  current context.

## Git

- Do NOT proactively `git commit`. Commit only when asked.
- Do NOT `git push` unless the user explicitly says to push. Being asked to commit
  is NOT permission to push.
- `main` is the default branch; changes land through a GitHub PR. Full flow:
  [CONTRIBUTING.md](CONTRIBUTING.md).
- **Merges (owner decision, 2026-10-14):** agents may squash-merge a PR once
  `PR Readiness` passes and no check fails. The owner does not review each PR.
  Do not approve your own PR, and never push to `main` directly.

```
<type>: <summary — max 72 chars, imperative, lowercase, no period>

<body — what and why, not how; wrapped at 72>
```

Types: `feat`, `fix`, `refactor`, `docs`, `test`, `chore`, `ci`, `build`, `revert`.
One logical change per commit.

## Release Changelog

> **Releasing or promoting a version? Read `docs/build/release.md` first.** It is
> the authority on the channel model, version stamping, and the **RC → stable
> promotion runbook** — including why anything a stable user will see (a clean
> version number, a finalized changelog) must be baked into the RC bytes *before
> the RC is cut*, since promotion never rebuilds. This section covers only the
> changelog rules.

`CHANGELOG.md` is written **only when a version is bumped**, and everything
already in it is immutable. Two halves enforce that: the
`changelog-is-written-at-version-bump-only` rule in `REVIEW_RULES.yaml` applies the
judgment a reviewer has to make (is this a commit dump? should this PR be touching
the file at all?), and `scripts/check_changelog_history.py` enforces what needs no
reading — every section the base documents as shipped survives byte-identical, and
the file contains **only** shipped sections. The parser that renders it is
`src/warding/changelog.py`.

- **Your feature PR does not touch `CHANGELOG.md`.** The release PR writes the
  section covering everything that shipped. A per-PR changelog line is how the
  file grows into something nobody reads, and how it acquires an `## [Unreleased]`
  section that then has to be untangled at release time. The commit subject is
  the record until a bump names it.

Format:

- A two-to-four line opening paragraph naming the release's theme. Not a count of
  commits.
- Then `###` subsections grouped by **what the reader gets**, ordered most
  interesting first. Never group by commit type: nobody opens a changelog looking
  for the refactors.
- Each bullet is `- **Short name** — what the user can now do`, one or two lines,
  in plain language and the present tense.
- Describe the capability, not the mechanism. No commit hashes, PR numbers, file
  paths, module names, or internal vocabulary.
- **Never generate the section from a commit dump.** A list of commit subjects, a
  `Bug Fixes (88 total)` header, or a trailing `and 65 more (see commit log)` is
  the failure mode this format exists to prevent. Fixes that are invisible to the
  reader are simply left out; fixes that are visible are described as an outcome
  and folded into the subsection they belong to.
- **Name the breaking changes first.** A `### Before you upgrade` section leads
  when the release removes a capability, raises a floor (a minimum Node or Python
  version), changes a default, or alters behaviour a user has configured around.
  This is the part of a changelog with no substitute: a reader can discover a new
  feature later, but a withdrawn one costs them an outage.
- **A closing `### Notable fixes` section is allowed, and is not a commit dump.**
  It exists so a reader can check whether their particular annoyance is gone,
  written as what is now true ("Teams retries a rate-limited message instead of
  dropping it"). Past roughly twenty items, group them by area into short prose
  paragraphs under a bolded lead rather than a flat bullet list — eighty bullets
  is a wall nobody scans. What makes it a dump instead is a total count, a bare
  commit subject, a scope prefix, or an "and N more" tail; it carries none of
  those, and a fix nobody would notice does not earn a line.
- **The split, not a line budget, is what keeps it readable.** The showcase body
  carries new surfaces, new capabilities, and perceptible performance changes;
  everything fix-shaped goes to the grouped tail. A body growing past the
  previous release's is a signal to move items into the tail or group them
  harder — not a licence to keep adding, and not a reason to drop a real change.
  A release covering substantially more shipped work will be longer, and that is
  correct; an unedited one is not.
- **Verify coverage against the commit range, not against your memory of it.**
  Partition `git log <last-tag>..HEAD` and account for every commit, because the
  omissions are systematic rather than random: a change whose subject names one
  subsystem while touching a shared surface is exactly what a keyword or path
  scan misses, and nothing downstream ever reports it. It is also systematically
  biased *against* the release's headline: the PR that lands a large surface is
  the least likely to have spent effort on a changelog line, so an accumulated
  file over-represents small fixes and omits the features people upgraded for.
- **The section ends with `### Contributors`**, crediting everyone whose code
  shipped in it — `@handle`, alphabetical by username case-insensitively, bots
  left out. Derive it from the release's own range rather than by hand:
  `gh api repos/myrmitis/warding/releases/generate-notes -f tag_name=<tag>
  -f previous_tag_name=<last-tag>` names the author of every merged PR, so nobody
  is dropped for having a quiet commit subject. **This belongs to the changelog
  only.** A GitHub Release page renders its own contributor block from the tag
  range, natively, whatever its body says — so putting a list in the release notes
  duplicates it on the page, immediately above GitHub's own. The changelog needs
  its own because that copy is what ships inside the wheel and what the
  dashboard's Releases page reads, where no such block exists.

## Testing policy: E2E over unit

Owner policy (2026-10-16, shared in `~/.agents/AGENTS.md`): do not add unit or
integration tests on your own initiative, and no TDD unless asked. Prove a
change by driving the product the way a user does.

- New coverage goes to the E2E layer: `python setup.py test_e2e` (the
  [e2e-gate](docs/ci/e2e-gate.md): real gateway, fake backend, Playwright
  dashboard suite). A user-visible change to the CLI, gateway or dashboard
  extends that suite, not `test/test_*.py`.
- Existing pytest coverage stays and must pass (`python -m pytest`, below).
  Never delete, skip, weaken or `xfail` a test to go green; if one is wrong,
  say so and stop. Tests that pin security invariants (above) are a contract.
- Exception, ask first: pure logic with a clear spec (policy intersection,
  parsers, model-registry resolution). When the owner asks for a test at any
  level, write exactly that; the `writing-tests` skill then governs how.

## The gate before you commit

Format only files touched by the task; keep broad formatting changes separate.

Frontend: `cd website && npm run build && npm run test`. Faster loops (testmon,
`--lf`, single-file runs) are in
[testing-conventions](docs/system-specs/common/testing-conventions.md). A
multi-test `--override-ini` MUST keep `-n auto --dist loadgroup
--max-worker-restart=2`, because a bare override silently drops `--dist loadgroup`
and scatters `@pytest.mark.xdist_group` tests into flaky races.

Never fix a flake with a rerun, a longer `sleep`, or a weakened assertion. Read
[testing-conventions](docs/system-specs/common/testing-conventions.md) § Determinism
for the five flake classes and the one correct fix for each. In particular, a timing
test that asserts algorithmic **complexity** must assert the shape, not a duration —
deterministically where the code has structure to observe (pin the linear path, require
an identical invocation trace when the input doubles), and by a generously-bounded
doubling ratio only where it does not: absolute ceilings split by Python version (CI
enables coverage on 3.12 only), and tight timed ratios false-red on shared runners.

Put shared test isolation in root `conftest.py` when both collected test trees need it.

- **A child process inherits pytest's CWD, the repo root**, so a spawn that may create a
  file needs `cwd=` under `tmp_path` — and the assertion must be scoped to where that
  child actually ran, not to where you hoped it wrote.
- **A singleton with a daemon thread beats every filesystem cleanup.** It captures the
  directory the first caller resolved and re-creates it after a test's own teardown
  deleted it, so the fix is a session-scoped directory owned by no test, never tidier
  cleanup.
- **A stub is not a stop: SPY on a `shutdown`/`close`/`stop` and delegate.** A stub that
  only records leaves the thing running for the whole worker. Replacing the metrics
  provider's `shutdown` left an OpenTelemetry exporter thread alive, and because that SDK
  reinstalls it in every fork child via `os.register_at_fork`, the sandbox probe's child
  became multithreaded — `unshare(CLONE_NEWUSER)` implies `CLONE_THREAD` and fails EINVAL
  there, which was cached as "this host has no sandbox backend" and failed every later
  sandboxed spawn closed. 19 red tests, none of them a metrics test.

## Code style

| Rule | Requirement |
|---|---|
| Type hints | Use `from __future__ import annotations`. |
| Imports | `import logging` + `logger = logging.getLogger(__name__)` |
| Async | `asyncio` throughout; `async def` for all I/O |
| Dataclasses | `@dataclass` for data containers |
| Constants | No hardcoded strings or values in business logic; every limit has an owning module. Index: [code-style](docs/system-specs/common/code-style.md) |
| Comments | Explain **behavior and rationale (the why)**: invariants, edge cases, units, non-obvious constraints. NOT a task log: no PR/issue numbers, review-round markers, incident dates, milestone tags, or commit SHAs. No "previously/used to/we now" narration, state current behavior in present tense. Don't restate what the code plainly does. `_vendor/` and pragmas are exempt. |
| Icons | **Never use emojis in the UI.** Use `lucide-react` with `className="lucide-inline"`. |
| User-facing strings | Localize user-visible strings and date/number/sort formatting; backend non-2xx JSON needs a machine-readable `code`. |

## Cross-platform: route POSIX calls through `platform_compat`

| Need | Use (`platform_compat`) | NOT |
|------|--------------------------|-----|
| File lock | `file_lock(fd, exclusive=)` / `acquire_lock`+`release_lock` / `try_acquire_lock` | `fcntl.flock` |
| Liveness probe | `pid_exists(pid)` / `pid_liveness(pid)` | `os.kill(pid, 0)` (kills on Windows!) |
| Kill a process | `kill_pid(pid, sig)` | `os.kill(pid, sig)` |
| Kill a tree | `kill_process_tree(pid, sig)` | `os.killpg(os.getpgid(pid), sig)` |
| Parent PID | `get_ppid(pid)` | `/proc` read / libproc |
| Match process cmdline (substring count, never an identity check) | `process_matches(pid, needles)` | `/proc/<pid>/cmdline` / `ps` |
| Process argv for an identity check before a signal | `process_argv(pid)`, compared element by element | a substring of the cmdline (any path or argument value matches) |
| Process start time (PID-reuse guard) | `process_start_time(pid)` | `/proc/<pid>/stat` / `ps -o lstart=` (both answer `None` on Windows, so the guard silently never confirms) |
| Signals | `platform_compat.SIGKILL` / `SIGTERM` | `signal.SIGKILL` (undefined on Windows) |
| Spawn isolation | `start_new_session=IS_POSIX` + `creationflags=CREATE_NEW_PROCESS_GROUP` | bare `start_new_session=True` |
| Re-exec the current Python module | `reexec_python_module(module, args)` | `os.execv(sys.executable, [sys.executable, ...])` (breaks when the Windows interpreter path contains spaces) |
| Race-free Job object assignment | `creationflags \|= CREATE_SUSPENDED`, then `apply_job_limits`, then `resume_process_main_thread` | assigning a job to an already-running child (descendants it already spawned escape) |
| Fork-bomb / memory ceiling on a spawned tree | `sandbox.apply_windows_resource_ceiling(pid)` after the spawn, alongside `cgroup_scope_argv` | `cgroup_scope_argv` alone (a no-op on Windows, so no ceiling at all) |
| File mode | `chmod_safe(path, mode)` / `fchmod_safe(fd, mode)` | `os.chmod` / `os.fchmod` (no `os.fchmod` on Windows) |
| Owner-only secret (fail-loud) | `restrict_to_owner(path)` | `os.chmod(path, 0o600)` under `if IS_POSIX` (silent no-op leaves secrets world-readable) |
| Owner-only secret directory (fail-loud, inheritable) | `restrict_dir_to_owner(path)`; `make_owner_only_dir(path)` to also create it (its tighten step is best-effort) | `restrict_to_owner(path)` on a directory (its Windows grants carry no `(OI)(CI)`, so files created inside land on the default DACL, not owner-only; its `0o600` also drops the execute bit a directory needs) |
| Directory link | `symlink_or_junction(target, link)` | `os.symlink` (`WinError 1314` without elevation) |
| Detect/remove a dir link | `is_link_or_junction(path)` / `unlink_link_or_junction(path)` | `path.is_symlink()` (misses a Windows junction) |
| Process RSS (live) / peak RSS / CPU | `proc_rss_bytes()` / `proc_peak_rss_bytes()` / `proc_cpu_seconds()` | `resource.getrusage` (`ru_maxrss` is a high-water mark, never a live reading, and its unit is KiB on Linux but bytes on macOS) |
| Available host memory | `host_available_mib()` (0 = unknown, never 0 = no memory) | `/proc/meminfo` directly (Linux-only, so the bound built on it silently vanishes on macOS and Windows) |
| FD soft limit | `raise_nofile_soft_limit(n)` | `resource.setrlimit` |
| Port to PID | `find_listening_pids(port)` / `listening_pid_tool_available()`; `find_port_listeners(port)` when ownership must be scoped to the local address actually probed | `lsof` directly |
| Spawn a system tool (`ps`, `lsof`, `netstat`, `taskkill`) | `trusted_system_bin(name)`, treating `None` as "unavailable" | a bare argv name (resolved through a `PATH` that can lead with same-uid-writable dirs) |
| strftime no-pad | `strftime(dt, "%-I")` | bare `dt.strftime("%-I")` (`ValueError` on Windows) |

Verify process, signal, file-lock, and metrics changes on macOS + Linux. Frontend:
Chrome, Firefox, Safari, Edge, using standard Web APIs and guarding the rest.
Windows specifics: [windows-install](docs/guides/windows-install.md).

## LLM-facing capabilities

- **MCP-first.** A new LLM-facing CLI command MUST also ship as an MCP tool
  (`mcp_cron.py` / `mcp_core.py`): kiro-cli calls MCP tools reliably and may refuse
  to run a CLI command via bash. There is exactly one deliberate exception,
  `warding computer call`, a human debug harness rather than a capability; do not
  add another without reading [mcp](docs/architecture/mcp.md). Do NOT add regex to
  match natural-language variants, the LLM interprets NL.
- **MCP tools MUST be stateless.** One server process serves many sessions and
  sub-agents, so no module global may hold per-caller data. Resolve identity per
  call, and use `_resolve_session_key_strict()` for anything that mutates or
  targets a specific session (the lenient resolver walks process ancestors and a
  sub-agent would resolve to its parent slot). Durable state lives behind a gateway
  endpoint keyed by session. Why, plus the `ask_question` reference
  implementation: [mcp](docs/architecture/mcp.md).
- A shipped feature, tool, or doc must reference a packaged skill.

## Injected messages are not the user

`[Cron notification from "job"]`, `[Subagent completion event]`, and
`[auto-nudge cycle N]` arrive from automation, not from a human. Process them; do
not answer them as if a user typed them. The user may not be present. Envelope
formats: [injected-messages](docs/system-specs/common/injected-messages.md).

## Documentation hub

Read [docs/HUB.md](docs/HUB.md) before material changes. Update the affected decisions, release records and runbooks in the same PR/commit, and link the issue, exact revision, tests and deployment boundary. Do not refresh code descriptions; see [Specification management](#specification-management). Automatic `docs/updates/` receipts prove only source pushes. Follow the [shared standard](https://github.com/laqaer/agent-config/blob/main/docs/documentation-hub.md); never copy secrets or customer data into documentation.
