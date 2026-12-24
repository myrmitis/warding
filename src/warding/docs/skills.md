# Skills

Skills are markdown files that give Warding specialized knowledge for specific
workflows. They live in `~/.warding/skills/` as `SKILL.md` files.

## How Skills Work

- **Always-on skills**: full content injected into every session (use sparingly)
- **On-demand skills**: summary loaded at session start; full content read when
  the topic comes up
- **Triggered skills**: automatically loaded when the user's message matches
  trigger words (≥70% word overlap)

## Reviewing a public registry skill

Discovery still shows candidates. The dashboard preview displays **untrusted, live**
publisher text for inspection. An agent receives only a candidate ID and a
review requirement until the operator pins that source. Installation and agent
fetch use the public GitHub archive at the approved commit. They never use the
live preview as authorization or fall back to a branch. Private repositories
can continue to use your separately managed local skill directories.

For an existing installation under `skills/skillsh/`, keep the files in place
and review their origin independently. Unpinned copies stay off the agent
catalog. Existing built-ins, private skills and project consent are separate.

1. Verify the GitHub owner and repository from the publisher. Inspect the
   skill directory at a full commit, including scripts and dependencies. Test
   candidates only in a disposable environment without credentials or network.
2. Compute the digest from that reviewed directory. For each regular file in
   ascending order of relative UTF-8 path bytes, append the POSIX path, one
   NUL byte, its lowercase SHA-256 hex digest and one LF. SHA-256 of that byte
   stream is the bundle digest. Do not derive a grant from an installed copy or
   a preview. The source directory must contain `SKILL.md`. No links, generated
   caches or nested Git metadata are accepted.
3. As operator, add the approval to `skillsh-policy.json` in the Warding data
   home. Use the preview key or the existing install's `skillsh/<slug>` key.
   Replace every example value before saving. Keep policy and revocation files
   on a filesystem agents cannot modify. Use an atomic replacement.

```json
{
  "version": 1,
  "pins": {
    "skillsh/owner-repo-demo": {
      "source": "owner/repo/demo",
      "path": "skills/demo",
      "commit": "<40 lowercase hex characters>",
      "sha256": "<64 lowercase hex characters>"
    }
  }
}
```

4. Install from Discover or retry a fetch. For an existing installation, a
   matching tree becomes available on the next loader decision. A changed
   helper, invalid policy or unavailable pinned archive prevents admission.
   Review every update before replacing a pin. Registration assumes an
   archive up to 32 MiB and a selected bundle up to 5 MiB. Use `"path": "."`
   only for a reviewed repository whose entire root constitutes the skill.

### Emergency withdrawal

The packaged publisher list blocks known unsafe repositories before a download
and on each public skill load. To deny another publisher, put
`{"version":1,"sources":["owner/repository"]}` in
`~/.agents/trust/blocked-sources.json` or alongside the operator revocation
file below. Preserve existing denials. Keep each directory operator-owned
and read-only for workers. An observed file must stay available. Replace it
atomically with a reviewed list, using an empty array to remove local denials.
The packaged baseline still applies.

When unpacking a reviewed tar archive with Python, use
`python3 -m tarfile --filter data -e archive.tar project`. Interpreter
defaults vary, so Warding requires this filter for Python tar extraction.
Choose a project directory outside policy locations. For inline Python,
use an explicit project destination for recursive copies and extraction.
Pass `filter="data"` when unpacking tar files. Warding checks common
command forms, including 7-Zip output directories. A shell check cannot
constrain arbitrary programs. Keep the OS sandbox enabled and mount the
operator policy directory read-only for workers.

Remove the pin, or put the source slug, full ID or local skill key in
`~/.agents/trust/revoked.json`. For example, `{"version":1,"skills":["demo"],"digests":[]}`
withdraws the matching name. Add any reviewed public bundle digest to
`digests` to withdraw it across registered aliases. The optional absolute
file named by `MYRMITIS_SKILL_REVOCATIONS` adds denials. An invalid document or
a missing explicitly configured file suspends skill delivery until repaired.
A standalone system may omit the default document. Once a gateway has observed
it, removing the file or its parent suspends skill delivery until it is restored.
To require the policy across restarts, set `MYRMITIS_SKILL_REVOCATIONS` to the
absolute path of the required file.

Check the gateway log for withheld bundles and the security event log for
denied admission. New catalog and load decisions honor revocation immediately.
End affected sessions and inspect any running jobs separately. Removal cannot
undo a past read or revoke credentials. Other tools, native harness loaders
and files accessed directly outside Warding require their own controls.

## Skill Structure

```
~/.warding/skills/
├── my-skill/
│   └── SKILL.md
├── utils/
│   └── url-shortener/
│       ├── SKILL.md
│       └── shorten.sh    # auxiliary scripts
└── code/
    └── git-workflow/
        └── SKILL.md
```

Each skill is a directory containing at least `SKILL.md`. Nested directories
are supported.

## SKILL.md Format

```markdown
---
name: my-skill
description: What this skill does (shown in summaries)
always: false
triggers: keyword1, keyword2, multi word trigger
---

# Skill Content

Instructions, examples, and reference material that the agent reads
when this skill is activated.
```

### Frontmatter Fields

| Field | Required | Description |
|-------|----------|-------------|
| `name` | Yes | Display name |
| `description` | Yes | One-line summary (shown in skill listings) |
| `always` | No | `true` to inject full content every session |
| `triggers` | No | Comma-separated trigger phrases. A match injects this skill's full content into the turn. Prefix with `!` for negative triggers (e.g. `!test` excludes when "test" appears) |
| `inject_on_trigger` | No | Defaults to `true`. For skills installed outside a project checkout, set to `false` when the skill is an *offer* rather than a mandate: a match then contributes only a one-line pointer naming the skill and its path, and the agent reads the file if it applies. Saves the skill's full size on every match, at the cost of the read being the agent's choice — so leave it at the default for a procedure that must be followed whenever its topic comes up. Project-checkout skills always inject through the confined reader, even when this field is `false`, so the agent never receives a mutable checkout path to follow directly. |

## Creating Skills

### Via Dashboard

Overview → Skills tab → "+ New" button → enter name and content.

### Via Chat

Ask Warding: "Create a skill called X that does Y"

### Manually

Create `~/.warding/skills/my-skill/SKILL.md` with frontmatter and content.

## Built-in Skills

Warding ships with built-in skills that are synced from the project's
`skills/` directory on startup. These cover common workflows like URL
shortening, code search, and writing assistance.

## Skill Sources (Priority Order)

1. `$WARDING_PROJECT_DIR/skills/` — project-level (edit without rebuilding)
2. Built-in skills bundled in the Python package

Both are synced into `~/.warding/skills/` on startup. Newer source files
overwrite older ones (mtime-based). User-created skills in
`~/.warding/skills/` persist as long as they don't share a name with a
project-level or built-in skill — if they do, the source version wins when
it's newer.
