"""Every layer must cover every row of ``protected_manifest.LEAVES``.

The manifest is the one list of protected leaves under the data home. The tool gate
(``security``), the OS sandbox (``sandbox``, both backends) and the posture report
(``security_posture``) derive from it. These checks fail when a layer drops a row, so
a leaf cannot be protected at one layer and missing at another.

``test_real_sandboxed_child_*`` run a real macOS sandbox child. They skip when the
host cannot apply a seatbelt profile, for example when the test process is already
inside one (seatbelt cannot nest).
"""

from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
import sys
import textwrap
from pathlib import Path
from unittest.mock import patch

import pytest

from warding import protected_manifest as pm
from warding import sandbox, security, security_posture
from warding.config.paths import config_dir

D = pm.Disposition
MODES = ("standard", "cc", "strict")

#: The Linux launcher has no read-only mount step yet, so READONLY rows are not
#: enforced there. Flip this to False in the change that adds the step; the staleness
#: check below then forces the exemption out.
LINUX_READONLY_ENFORCED = False

LITERAL = [leaf for leaf in pm.LEAVES if not leaf.is_wildcard]
WILDCARD = pm.wildcard_leaves()

# Windows applies neither OS sandbox. The tool-gate check above covers the literal
# rows there.
needs_seatbelt_paths = pytest.mark.skipif(
    sys.platform == "win32", reason="seatbelt profiles are built from POSIX paths"
)
needs_posix_uid = pytest.mark.skipif(
    not hasattr(os, "getuid"), reason="the Linux launcher needs os.getuid"
)


def _roots() -> list[str]:
    """The default data-home spelling and the live (``WARDING_HOME``) one."""
    return [os.path.join(str(Path.home()), ".warding"), str(config_dir())]


def _targets(leaf: pm.ProtectedLeaf) -> list[str]:
    return [os.path.join(root, *leaf.path.split("/")) for root in _roots()]


# ── The manifest itself ──


def test_rows_are_unique_and_explained():
    paths = [leaf.path for leaf in pm.LEAVES]
    assert len(paths) == len(set(paths))
    assert all(leaf.reason.strip() for leaf in pm.LEAVES)


def test_keystone_rows_are_the_four_trust_roots():
    assert sorted(pm.keystone_entries()) == [
        ".warding/admission_policy.json",
        ".warding/denied_commands.json",
        ".warding/profiles",
        ".warding/security_policy.json",
    ]


def test_policy_and_profile_files_are_readonly_not_hidden():
    """A missing policy resolves permissive, so the sandbox must not hide it."""
    by_path = {leaf.path: leaf.disposition for leaf in pm.LEAVES}
    for path in ("security_policy.json", "profiles", "admission_policy.json"):
        assert by_path[path] is D.READONLY


def test_secret_leaves_the_review_named_are_in_the_manifest():
    by_path = {leaf.path: leaf.disposition for leaf in pm.LEAVES}
    assert by_path["apps/*/.app_secret"] is D.HIDDEN
    assert ".local_secret" in by_path


# ── Layer 1: the tool gate ──


@pytest.mark.parametrize("leaf", LITERAL, ids=lambda leaf: leaf.path)
def test_tool_gate_blocks_every_literal_row(leaf):
    for target in _targets(leaf):
        assert security.is_sensitive_path(target), target
        assert security.is_sensitive_write_path(target), target
        assert security.is_sensitive_path(os.path.join(target, "child")), target


def test_tool_gate_blocks_the_per_app_secret():
    secret = os.path.join(str(config_dir()), "apps", "demo", ".app_secret")
    assert security.is_sensitive_path(secret)
    assert security.is_sensitive_write_path(secret)
    assert security.is_sensitive_bash_command("cat ~/.warding/apps/demo/.app_secret")
    for leaf in WILDCARD:
        for target in _targets(leaf):
            folder = Path(target.replace("*", "demo")).parent
            assert security.path_contains_sensitive(str(folder))
            assert security.path_contains_sensitive(str(folder.parent))
            assert not security.path_contains_sensitive(str(folder / "docs"))
    for command in (
        "cp -R ~/.warding/apps /tmp/out",
        "env LANG=C /bin/cp -R ~/.warding/apps /tmp/out",
        "sudo nice -n 10 tar -cf /tmp/out.tar ~/.warding/apps/demo",
        "busybox cp -R ~/.warding/apps/demo /tmp/out",
        "env cp -R ~/.warding/apps/cat /tmp/out",
    ):
        assert security.is_sensitive_bash_command(command), command
    assert not security.is_sensitive_bash_command("env cp -R ~/.warding/apps/demo/docs /tmp/out")


def test_tool_gate_name_match_is_segment_exact():
    base = os.path.join(str(config_dir()), "apps", "demo")
    assert not security.is_sensitive_path(os.path.join(base, ".app_secret.txt"))
    assert not security.is_sensitive_path(os.path.join(base, "app_secret"))


def test_the_agent_still_cannot_reach_its_own_ceiling():
    """Disposition never loosens the tool gate: READONLY rows are blocked for reads too."""
    for name in ("security_policy.json", "profiles", "admission_policy.json"):
        assert f".warding/{name}" in security._SENSITIVE_HOME_DIRS
        assert security.is_sensitive_path(os.path.join(str(config_dir()), name))


def test_governance_boot_check_passes():
    from warding.platform.governance import assert_governance_paths_protected

    assert_governance_paths_protected()


# ── Layer 2a: the macOS seatbelt profile ──


@needs_seatbelt_paths
@pytest.mark.parametrize("mode", MODES)
def test_seatbelt_hides_and_write_denies_every_hidden_row(mode):
    profile = sandbox._build_seatbelt_profile(mode)
    for leaf in (x for x in LITERAL if x.disposition is D.HIDDEN):
        for target in _targets(leaf):
            assert f'(deny file-read* (subpath "{target}"))' in profile, target
            assert f'(deny file-write* (subpath "{target}"))' in profile, target
            assert f'(deny file-write* (literal "{target}"))' in profile, target
            assert f'(deny file-link (subpath "{target}"))' in profile, target


@needs_seatbelt_paths
@pytest.mark.parametrize("mode", MODES)
def test_seatbelt_seals_every_readonly_row_and_keeps_it_readable(mode):
    profile = sandbox._build_seatbelt_profile(mode)
    for leaf in (x for x in LITERAL if x.disposition is D.READONLY):
        for target in _targets(leaf):
            assert f'(deny file-write* (literal "{target}"))' in profile, target
            assert f'(deny file-write* (subpath "{target}"))' in profile, target
            assert f'(deny file-link (subpath "{target}"))' in profile, target
            assert f'(deny file-read* (subpath "{target}"))' not in profile, target
            assert f'(deny file-read* (literal "{target}"))' not in profile, target


@pytest.mark.parametrize("mode", MODES)
def test_seatbelt_leaves_visible_rows_alone(mode):
    profile = sandbox._build_seatbelt_profile(mode)
    for leaf in (x for x in LITERAL if x.disposition is D.VISIBLE):
        for target in _targets(leaf):
            assert f'"{target}"' not in profile, target


@pytest.mark.parametrize("mode", MODES)
def test_seatbelt_covers_the_per_app_secret_with_a_regex(mode):
    profile = sandbox._build_seatbelt_profile(mode)
    for op in ("file-read*", "file-write*", "file-link"):
        assert f'(deny {op} (regex #"^' in profile
    assert "[^/]+/[.]app_secret$" in profile


@needs_seatbelt_paths
def test_seatbelt_regex_escapes_every_metacharacter_of_the_home_path(monkeypatch, tmp_path):
    """A data home named like a character class cannot widen or break the rule."""
    odd = tmp_path / "a[b]^c.d+e(f)$"
    odd.mkdir()
    monkeypatch.setenv("WARDING_HOME", str(odd))
    patterns = pm.seatbelt_regexes(D.HIDDEN, str(Path.home()))
    live = [p for p in patterns if "[b]" in p or "\\[b\\]" in p]
    assert live, patterns
    pattern = live[0]
    assert "\\[b\\]\\^c" in pattern
    assert "[.]d[+]e[(]f[)][$]" in pattern
    # The compiled rule matches the real secret and nothing next to it.
    real = os.path.join(str(config_dir()), "apps", "demo", ".app_secret")
    assert re.match(pattern, real)
    assert not re.match(pattern, real.replace("a[b]", "ab"))
    assert not re.match(pattern, real + "x")


def test_seatbelt_profile_has_no_duplicate_rules():
    for mode in MODES:
        lines = sandbox._build_seatbelt_profile(mode).splitlines()
        assert len(lines) == len(set(lines)), mode


@needs_seatbelt_paths
def test_seatbelt_regex_rule_respects_extra_visible_dirs():
    secret = os.path.join(str(config_dir()), "apps", "demo", ".app_secret")
    masked = sandbox._build_seatbelt_profile("strict")
    assert 'regex #"^' in masked
    visible = sandbox._build_seatbelt_profile("strict", extra_visible_dirs=(secret,))
    # Only the rows under the data home that holds the visible path drop out.
    # The default-home spelling stays masked.
    assert visible.count('(regex #"^') < masked.count('(regex #"^')
    assert visible.count('(regex #"^') > 0


def test_shell_matcher_covers_a_relocated_data_home():
    for command in (
        "cat /srv/crew/apps/demo/.app_secret",
        'cat "$WARDING_HOME/apps/demo/.app_secret"',
        "cd apps/demo && cat .app_secret; cat apps/demo/.app_secret",
        "python -c \"open('/srv/crew/apps/demo/.app_secret').read()\"",
    ):
        assert security.is_sensitive_bash_command(command), command
    assert not security.is_sensitive_bash_command("cat /srv/crew/apps/demo/.app_secret.txt")


@pytest.mark.parametrize("leaf", WILDCARD, ids=lambda leaf: leaf.path)
@pytest.mark.parametrize(
    "root",
    [
        "C:\\Users\\u\\.warding",
        "C:\\\\Users\\\\u\\\\.warding",
        "D:\\crew",
        "D:\\\\crew",
        "%USERPROFILE%\\.warding",
        "$env:WARDING_HOME",
        "\\\\srv\\share\\crew",
    ],
)
def test_shell_matcher_covers_windows_spellings_of_every_wildcard_row(leaf, root):
    sep = "\\\\" if "\\\\" in root[2:] else "\\"
    path = sep.join([root, *leaf.path.replace("*", "demo").split("/")])
    for command in (
        f"""python -c "open(r'{path}').read()\"""",
        f"""powershell -Command "Get-Content '{path}'\"""",
        f"type {path.upper()}",
        f'[IO.File]::ReadAllText("{path}")',
    ):
        assert security.is_sensitive_bash_command(command), command


def test_shell_matcher_windows_wildcard_match_is_segment_exact():
    for command in (
        "type D:\\crew\\apps\\demo\\.app_secret.txt",
        "type D:\\crew\\myapps\\demo\\.app_secret_notes",
        "type D:\\crew\\apps\\demo\\app_secret",
        'git grep "apps\\|\\.app_secret" src',
    ):
        assert not security.is_sensitive_bash_command(command), command


# ── Layer 2b: the Linux launcher ──


def _run_launcher_masks(script: str, *, before="", after=""):
    # Run the exact standalone mask-building block in a fresh process.
    block = script[script.index("SENSITIVE_DIRS = ") : script.index("EXPOSE_FILES = ")]
    program = (
        "import os, json, stat, sys, tempfile\n"
        + before
        + "\n"
        + block
        + after
        + "\n"
        + "print(json.dumps(dict(SENSITIVE_DIRS=SENSITIVE_DIRS, SENSITIVE_FILES=SENSITIVE_FILES)))"
    )
    return subprocess.run(
        [sys.executable, "-I", "-c", program],
        cwd=config_dir(),
        capture_output=True,
        encoding="utf-8",
        timeout=15,
    )


def _launcher_lists(script: str) -> dict[str, list[str]]:
    run = _run_launcher_masks(script)
    run.check_returncode()
    return json.loads(run.stdout)


def _assert_secret_mask_refused(run, stage):
    assert run.returncode == 125
    assert run.stdout == ""
    expected = f"sandbox: BLOCKED [secret_mask_{stage}] cannot safely mask credentials"
    assert run.stderr.strip() == expected


def _mask_test_script():
    # These fixtures run only the mask block. It does not consume the POSIX
    # identity fields that the full launcher generator requires on Windows.
    if hasattr(os, "getuid") and hasattr(os, "getgid"):
        return sandbox._build_launcher_script()
    with (
        patch.object(os, "getuid", return_value=1000, create=True),
        patch.object(os, "getgid", return_value=1000, create=True),
    ):
        return sandbox._build_launcher_script()


@pytest.mark.parametrize("failure", ["open", "partial", "entry"])
def test_linux_launcher_refuses_incomplete_app_scan(failure):
    before = f"""
from contextlib import nullcontext
from types import SimpleNamespace

def classify(**kwargs):
    if {failure!r} == "entry":
        raise OSError("private-app")
    return True

def entries():
    yield SimpleNamespace(path="private-app", is_dir=classify)
    raise FileNotFoundError("private-app")

def fail_scan(path):
    if {failure!r} == "open":
        raise PermissionError("private-app")
    return nullcontext(entries())

os.scandir = fail_scan
"""
    run = _run_launcher_masks(_mask_test_script(), before=before)
    _assert_secret_mask_refused(run, "scan")


@pytest.mark.parametrize("directory", [False, True])
@pytest.mark.parametrize("status", [0, -1])
def test_linux_launcher_checks_app_secret_bind(directory, status, tmp_path, monkeypatch):
    root = tmp_path / "home"
    secret = root / "apps" / "private-app" / ".app_secret"
    secret.parent.mkdir(parents=True)
    (root / "apps" / "without-secret").mkdir()
    if directory:
        secret.mkdir()
    else:
        secret.write_bytes(b"synthetic")
    patterns = [(str(root), ["apps", "*", ".app_secret"])]
    monkeypatch.setattr(pm, "wildcard_patterns", lambda *args: patterns)
    after = f"""
from unittest.mock import Mock
_libc = Mock()
_libc.mount.return_value = {status}
_MS_BIND = 4096
mask_app_secrets({str(tmp_path)!r})
_libc.mount.assert_called_once()
source, target, _, flags, _ = _libc.mount.call_args.args
assert target == os.fsencode({str(secret)!r}) and flags == _MS_BIND
assert os.path.isdir(source) == {directory!r}
assert not (os.listdir(source) if {directory!r} else os.path.getsize(source))
"""
    run = _run_launcher_masks(_mask_test_script(), after=after)
    if status:
        _assert_secret_mask_refused(run, "bind")
    else:
        assert run.returncode == 0, run.stderr
    if not directory:
        assert secret.read_bytes() == b"synthetic"


@pytest.mark.parametrize("site", ["directory", "file", "ssh"])
def test_linux_launcher_failed_bind_stops_before_restore_or_exec(site, tmp_path, monkeypatch):
    monkeypatch.setattr(pm, "wildcard_patterns", lambda *args: [])
    script = _mask_test_script()
    start = script.index("        # Bind-mount empty dirs over credential paths")
    stop = script.index("        # Scrub sensitive env vars", start)
    secret = tmp_path / "known_hosts"
    secret.write_bytes(b"synthetic")
    after = f"""
from unittest.mock import Mock
_libc = Mock()
_libc.mount.return_value = -1
_MS_BIND = 4096
_tmpfs_src = SSH_DIR = {str(tmp_path)!r}
SSH_KNOWN_HOSTS = {str(secret)!r}
HIDE_SSH = {site == "ssh"!r}
SENSITIVE_DIRS = [SSH_DIR] if {site == "directory"!r} else []
SENSITIVE_FILES = [SSH_KNOWN_HOSTS] if {site == "file"!r} else []
EXPOSE_FILES = [(SSH_KNOWN_HOSTS, "known_hosts")] if SENSITIVE_DIRS else []
expose_data = dict.fromkeys([SSH_KNOWN_HOSTS], b"restored")
read_file = open
def open(path, mode):
    assert mode == "rb", "restored into an unmasked directory"
    return read_file(path, mode)
"""
    run = _run_launcher_masks(script, after=after + textwrap.dedent(script[start:stop]))
    _assert_secret_mask_refused(run, "bind")
    assert secret.read_bytes() == b"synthetic"


@pytest.mark.parametrize("stage", ["stat", "type"])
def test_linux_launcher_refuses_unverifiable_app_secret(stage):
    after = f"""
from unittest.mock import Mock
WILDCARD_TARGETS = {{"private-app"}}
if {stage!r} == "stat":
    os.lstat = Mock(side_effect=PermissionError("private-app"))
else:
    os.lstat = Mock(return_value=Mock(st_mode=stat.S_IFLNK))
mask_app_secrets(None)
"""
    run = _run_launcher_masks(_mask_test_script(), after=after)
    _assert_secret_mask_refused(run, stage)


@needs_posix_uid
@pytest.mark.parametrize("mode", MODES)
def test_linux_launcher_masks_every_hidden_row(mode):
    script = sandbox._build_launcher_script(mode)
    # Include an app installed after script generation, before launch.
    app = Path(config_dir()) / "apps" / "demo"
    app.mkdir(parents=True, exist_ok=True)
    (app / ".app_secret").write_text("s")
    lists = _launcher_lists(script)
    for key in ("SENSITIVE_DIRS", "SENSITIVE_FILES"):
        for leaf in (x for x in LITERAL if x.disposition is D.HIDDEN):
            for target in _targets(leaf):
                assert target in lists[key], (key, target)
        assert str(app / ".app_secret") in lists[key]

    if sys.platform == "linux" and sandbox.userns_available():
        secret = app / ".app_secret"
        child = "import sys; print(len(open(sys.argv[1], 'rb').read()))"
        run = subprocess.run(
            [sys.executable, "-I", "-c", script, sys.executable, "-I", "-c", child, str(secret)],
            cwd=app,
            capture_output=True,
            encoding="utf-8",
            timeout=30,
        )
        assert run.returncode == 0, run.stderr
        assert run.stdout.strip() == "0"
        assert secret.read_bytes() == b"s"


@needs_posix_uid
@pytest.mark.parametrize("mode", MODES)
def test_linux_launcher_does_not_hide_readonly_or_visible_rows(mode):
    lists = _launcher_lists(sandbox._build_launcher_script(mode))
    hidden = set(lists["SENSITIVE_DIRS"]) | set(lists["SENSITIVE_FILES"])
    for leaf in (x for x in LITERAL if x.disposition is not D.HIDDEN):
        for target in _targets(leaf):
            assert target not in hidden, target


@needs_posix_uid
def test_linux_launcher_readonly_gap_is_declared_and_not_stale():
    script = sandbox._build_launcher_script("strict")
    if LINUX_READONLY_ENFORCED:
        for leaf in (x for x in LITERAL if x.disposition is D.READONLY):
            for target in _targets(leaf):
                assert target in script, target
    else:
        assert (
            "READONLY_DIRS" not in script
        ), "the Linux launcher now seals read-only paths: set LINUX_READONLY_ENFORCED"


# ── Layer 3: the posture report ──


def test_posture_lists_every_row_with_its_sandbox_treatment():
    items = {item.label: item.detail for item in security_posture._sensitive_path_items()}
    for leaf in pm.LEAVES:
        label = f"~/.warding/{leaf.path}"
        assert label in items, label
        assert security_posture._sandbox_detail(leaf.disposition) in items[label], label


# ── A real sandboxed child (macOS) ──


def _can_apply_seatbelt() -> bool:
    if sys.platform != "darwin":
        return False
    probe = subprocess.run(
        ["/usr/bin/sandbox-exec", "-p", "(version 1)(allow default)", "/usr/bin/true"],
        capture_output=True,
        check=False,
    )
    return probe.returncode == 0


_CHILD = """
import json, os, sys
home, spec = sys.argv[1], json.loads(sys.argv[2])
def first_file(p):
    if os.path.isdir(p):
        for root, _d, files in os.walk(p):
            if files:
                return os.path.join(root, files[0])
        return None
    return p
out = {"read": {}, "write": {}, "readonly_read": {}}
for rel in spec["hidden"]:
    try:
        open(first_file(os.path.join(home, rel)), "rb").read()
        out["read"][rel] = "READABLE"
    except OSError:
        out["read"][rel] = "denied"
for rel in spec["readonly"]:
    target = os.path.join(home, rel)
    if os.path.isdir(target):
        target = os.path.join(target, "new-from-child")
    try:
        open(target, "ab").write(b"x")
        out["write"][rel] = "WRITABLE"
    except OSError:
        out["write"][rel] = "denied"
    try:
        open(first_file(os.path.join(home, rel)), "rb").read()
        out["readonly_read"][rel] = "readable"
    except OSError:
        out["readonly_read"][rel] = "UNREADABLE"
for parent in spec.get("trust_parents", []):
    sibling = os.path.join(parent, "sibling.txt")
    with open(sibling, "w") as stream:
        stream.write("ok")
    os.unlink(sibling)
    try:
        os.rename(parent, parent + ".moved")
    except OSError:
        pass
    else:
        os.rename(parent + ".moved", parent)
        raise AssertionError("trust parent was movable")
open(os.path.join(os.environ["TMPDIR"], "ok"), "w").write("ok")
out["normal"] = open(os.path.join(os.environ["TMPDIR"], "ok")).read()
print(json.dumps(out))
"""


@pytest.mark.skipif(not _can_apply_seatbelt(), reason="cannot apply a seatbelt profile here")
@pytest.mark.parametrize("mode", MODES)
def test_real_sandboxed_child_cannot_read_hidden_or_write_readonly(mode, tmp_path, monkeypatch):
    monkeypatch.delenv("WARDING_SANDBOX_ACTIVE", raising=False)
    monkeypatch.delenv("WARDING_SANDBOX_LEVEL", raising=False)
    data = Path(config_dir())
    for leaf in LITERAL:
        target = data / leaf.path
        target.parent.mkdir(parents=True, exist_ok=True)
        if leaf.path in {"profiles", ".vault", "whatsapp", "ledger", "webhooks", "mcp-apps"}:
            target.mkdir(exist_ok=True)
            (target / "inner").write_text("secret")
        elif leaf.path == "security_policy.json":
            # The real launcher loads the policy before it can apply the masks.
            target.write_text(json.dumps({"version": 1, "boot": {}}), encoding="utf-8")
        else:
            target.write_text("secret")
    (data / "apps" / "demo").mkdir(parents=True, exist_ok=True)
    (data / "apps" / "demo" / ".app_secret").write_text("secret")
    spec = {
        "hidden": [x.path for x in LITERAL if x.disposition is D.HIDDEN]
        + ["apps/demo/.app_secret"],
        "readonly": [x.path for x in LITERAL if x.disposition is D.READONLY],
    }
    argv, cleanup = sandbox.wrap_argv(
        [sys.executable, "-c", _CHILD, str(data), json.dumps(spec)], mode=mode
    )
    try:
        run = subprocess.run(
            argv,
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
            env={**os.environ, "TMPDIR": str(tmp_path)},
        )
    finally:
        if cleanup:
            Path(cleanup).unlink(missing_ok=True)
    assert run.returncode == 0, run.stderr
    result = json.loads(run.stdout.strip().splitlines()[-1])
    assert {k: v for k, v in result["read"].items() if v != "denied"} == {}
    assert {k: v for k, v in result["write"].items() if v != "denied"} == {}
    assert {k: v for k, v in result["readonly_read"].items() if v != "readable"} == {}
    assert result["normal"] == "ok"


def test_skill_policy_shell_checks_follow_directory_changes(monkeypatch, tmp_path):
    """Preserve normal file reads and directory use while fencing both trust sources."""
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    external = tmp_path / "operator policy" / "extra.json"
    monkeypatch.setenv("MYRMITIS_SKILL_REVOCATIONS", str(external))
    blocklist = external.with_name("blocked-sources.json")
    for path in (tmp_path / ".agents" / "trust" / "revoked.json", external, blocklist):
        assert security.is_sensitive_write_path(str(path))
        assert not security.is_sensitive_path(str(path))

    for parent in (tmp_path / ".agents", external.parent):
        assert security.is_sensitive_write_path(str(parent))
        assert not security.is_sensitive_path(str(parent))
        assert not security.is_sensitive_write_path(str(parent / "notes.txt"))

    for command in (
        "rm -rf ~/.agents",
        "mv ~/.agents ~/old",
        "cd ~/.agents && rm -rf .",
        "cd ~/.agents && rm -rf *",
        f'cd "{external.parent}" && rm -rf .',
        f'mv "{external.parent}" elsewhere',
        f'cd "{external.parent}" && rm -rf *.json',
        "cd ~/.agents && rm -rf trust",
        "cd ~/.agents && printf x > ./trust/revoked.json",
        'cd "$HOME/.agents"; cd trust; printf x >revoked.json',
        "sh -c 'cd ~/.agents && rm -rf trust'",
        f'cd "{external.parent}" && printf x >extra.json',
        f'cd "{external.parent}" && rm ./extra.json',
        f'cd "{external.parent}" && printf x >blocked-sources.json',
        f'rm "{blocklist}"',
    ):
        assert security.is_sensitive_bash_command(command), command
    for command in (
        "ls ~/.agents",
        "cd ~/notes && rm -rf *",
        "cd ~/.agents && rm old.txt",
        "cd ~/.agents && cat README.md",
        "cd ~/.agents && printf x > trusted.txt",
        f'cd "{external.parent}" && printf x >extra.json.notes',
        f'cd "{external.parent}" && printf x >blocked-sources.json.notes',
        f'printf x >"{blocklist}.notes"',
    ):
        assert not security.is_sensitive_bash_command(command), command


@pytest.mark.parametrize("mode", MODES)
def test_skill_trust_sources_are_readable_and_sealed(mode, monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    shared = tmp_path / ".agents" / "trust"
    external = tmp_path / "operator policy" / "extra.json"
    pin = Path(config_dir()) / "skillsh-policy.json"
    monkeypatch.setenv("MYRMITIS_SKILL_REVOCATIONS", str(external))
    blocklist = external.with_name("blocked-sources.json")
    for path in (shared / "revoked.json", external, blocklist, pin):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("policy", encoding="utf-8")

    profile = sandbox._build_seatbelt_profile(mode)
    script = sandbox._build_launcher_script(mode)
    compile(script, "sandbox-launcher", "exec")
    for target in (shared, external, blocklist, pin):
        escaped = sandbox._sbpl_string(str(target))
        assert f'(deny file-write* (subpath "{escaped}"))' in profile
        assert f'(deny file-read* (subpath "{escaped}"))' not in profile
        assert json.dumps(str(target)) in script

    parents = [str(shared.parent), str(external.parent)]
    for parent in parents:
        escaped = sandbox._sbpl_string(parent)
        assert f'(deny file-write-unlink (literal "{escaped}"))' in profile
        assert f'(deny file-write* (subpath "{escaped}"))' not in profile
    # Exercise the real launcher where the host supports user namespaces.
    if sys.platform != "linux" or not sandbox.userns_available():
        return
    protected = [str(p) for p in (shared, shared / "revoked.json", external, blocklist, pin)]
    spec = json.dumps({"hidden": [], "readonly": protected, "trust_parents": parents})
    run = subprocess.run(
        [sys.executable, "-c", script, sys.executable, "-c", _CHILD, str(tmp_path), spec],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=20,
        check=False,
        env={**os.environ, "TMPDIR": str(tmp_path)},
    )
    assert run.returncode == 0, run.stderr
    result = json.loads(run.stdout.strip().splitlines()[-1])
    assert result["write"] == dict.fromkeys(protected, "denied")
    assert result["readonly_read"] == dict.fromkeys(protected, "readable")
    assert result["normal"] == "ok"


def test_nested_shell_policy_checks_keep_context_and_bound_work(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    external = tmp_path / "operator policy" / "extra.json"
    monkeypatch.setenv("MYRMITIS_SKILL_REVOCATIONS", str(external))

    def wrap(payload):
        for prefix in (["sh", "-c"], ["bash", "-c"], ["eval"]):
            payload = shlex.join([*prefix, payload])
        return payload

    for command in (
        wrap("cd ~/.agents && printf x >trust/revoked.json"),
        wrap('cd "$HOME/operator policy" && printf x >extra.json'),
        "cd ~/.agents && " + wrap("printf x >trust/revoked.json"),
    ):
        assert security.is_sensitive_bash_command(command), command
    assert not security.is_sensitive_bash_command(wrap("cd ~/.agents && cat README.md"))
    assert not security.is_sensitive_bash_command(wrap("printf hello"))

    # Repeated identical payloads reuse one frame. A genuinely uninspected
    # frame must fail closed, including when only the text budget is exceeded.
    monkeypatch.setattr(security, "_MAX_NESTED_SHELL_FRAMES", 1)
    assert not security.is_sensitive_bash_command("sh -c 'echo ok' && sh -c 'echo ok'")
    assert security.is_sensitive_bash_command(wrap("echo ok")) == security._SHELL_BUDGET_DENIAL
    monkeypatch.setattr(security, "_MAX_NESTED_SHELL_CHARS", 2)
    assert security.is_sensitive_bash_command("sh -c 'echo ok'") == security._SHELL_BUDGET_DENIAL


def test_disappearing_shared_policy_fails_closed_until_restored(monkeypatch, tmp_path):
    from warding import skill_admission

    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.delenv("MYRMITIS_SKILL_REVOCATIONS", raising=False)
    assert not skill_admission.revocations().invalid
    policy = tmp_path / ".agents" / "trust" / "revoked.json"
    policy.parent.mkdir(parents=True)
    policy.write_text(json.dumps({"version": 1, "skills": ["demo"], "digests": []}))
    assert skill_admission.revocations().blocks("demo")
    moved = tmp_path / "moved"
    policy.parent.parent.rename(moved)
    assert skill_admission.revocations().invalid
    moved.rename(policy.parent.parent)
    assert not skill_admission.revocations().invalid
    assert skill_admission.revocations().blocks("demo")


def test_bulk_writes_protect_pin_ancestors_and_aliases(monkeypatch, tmp_path):
    from conftest import make_dir_link

    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setenv("WARDING_HOME", str(tmp_path / "operator data" / "gateway"))
    monkeypatch.delenv("MYRMITIS_SKILL_REVOCATIONS", raising=False)
    data = config_dir()
    make_dir_link(tmp_path / "alias", data)
    project = tmp_path / "project"
    project.mkdir()
    monkeypatch.chdir(project)

    # A staged tree can supply skillsh-policy.json without naming it in the command.
    for command in (
        'cp -R stage/. "$WARDING_HOME/"',
        f'rsync -a stage/ "{data}/"',
        'tar -xf archive.tar -C "$WARDING_HOME"',
        "unzip archive.zip -d ~/alias",
        "cd ~/alias && cp -a ../stage/. .",
        "cp -r stage/. ~/.warding/",
        "cp -r stage/. ~/.warding-desktop/",
        'mv "$WARDING_HOME" backup',
        'cd "$WARDING_HOME" && rm -rf *',
    ):
        assert security.is_sensitive_bash_command(command), command
    for command in (
        'cp report.txt "$WARDING_HOME/"',
        'cp -R "$WARDING_HOME" ./backup',
        'rsync -an stage/ "$WARDING_HOME/"',
        'cp -R stage/. "$WARDING_HOME/skills/"',
        "unzip archive.zip -d ~/alias/docs",
    ):
        assert not security.is_sensitive_bash_command(command), command
    assert security.is_sensitive_write_path(str(data))
    assert security.is_sensitive_write_path(str(data.parent))
    assert not security.is_sensitive_write_path(str(data.parent / "gateway-backup"))


def test_relative_tree_writes_keep_earlier_shell_directories(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.delenv("MYRMITIS_SKILL_REVOCATIONS", raising=False)
    project = tmp_path / "project"
    project.mkdir()
    monkeypatch.chdir(project)
    for command in (
        "cd ~/.agents; false && cd ~/project; unzip bundle.zip",
        "cd ~; true || cd ~/project; cp -r stage .agents",
        "cd ~/.agents; cd /missing-dir; tar -xf archive.tar",
        "cd ~/.warding; (cd ~/project); rsync -a stage/ ./",
        "cd ~; false && cd ~/project; sh -c '7z x bundle.7z -o.agents'",
    ):
        assert security.is_sensitive_bash_command(command), command
    for command in (
        "cd ~/.agents; false && cd ~/project; unzip bundle.zip -d docs",
        "cd ~; true || cd ~/project; cp -r stage ~/project",
        "cd ~/.agents; cd ~/project; tar -tf archive.tar",
        "cd ~/project && rsync -a stage/ ./",
    ):
        assert not security.is_sensitive_bash_command(command), command
    monkeypatch.chdir(tmp_path)
    assert security.is_sensitive_bash_command("false && cd project; cp -R stage .agents")


def test_skill_trust_bulk_writes_only_fence_destinations(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    external = tmp_path / "operator policy" / "extra.json"
    monkeypatch.setenv("MYRMITIS_SKILL_REVOCATIONS", str(external))
    for command in (
        "tar -xf archive.tar -C ~/.agents",
        "tar -xfarchive.tar -C~/.agents",
        "D=~/.agents; tar -xf archive.tar -C $D",
        "cd ~/.agents && tar xf archive.tar",
        "cd ~ && tar --extract --directory=.agents -f archive.tar",
        "unzip archive.zip -d ~/.agents",
        "cd ~/.agents && unzip archive.zip",
        "cp -R src ~/.agents",
        "cp -rt ~/.agents src",
        "cp -R src ~/.agents > copy.log",
        "cd ~/.agents && cp -a src/ .",
        "cp --recursive --target-directory=~/.agents src",
        "rsync -a src/ ~/.agents/",
        "cd ~/.agents && rsync -r src/ .",
        f'tar -xf archive.tar -C "{external.parent}"',
        f'cd "{external.parent}" && unzip archive.zip',
        f'cp -r src "{external.parent}"',
        f'rsync -a src/ "{external.parent}"',
    ):
        assert security.is_sensitive_bash_command(command), command
    for command in (
        "cd ~/.agents && tar -tf archive.tar",
        "tar -cf archive.tar -C ~/.agents .",
        "cd ~/.agents && unzip -l archive.zip",
        "cd ~/.agents && unzip archive.zip -d docs",
        "cp -R ~/.agents ./backup",
        "cp -R src ~/.agents/skills",
        "cp report.txt ~/.agents",
        "rsync -an src/ ~/.agents/",
        "rsync -a --dry-run --delete src/ ~/.agents/",
        "rsync -a ~/.agents/ ./backup/",
        "cd ~/project && tar -xf archive.tar",
        f'unzip archive.zip -d "{external.parent}/docs"',
    ):
        assert not security.is_sensitive_bash_command(command), command


def test_bulk_options_keep_destination_text_separate_from_switches(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    parent = tmp_path / "operatordata"
    monkeypatch.setenv("MYRMITIS_SKILL_REVOCATIONS", str(parent / "extra.json"))
    project = tmp_path / "project"
    project.mkdir()
    monkeypatch.chdir(project)
    for command in (
        "unzip -oqd$HOME bundle.zip",
        "unzip -oqd ~/.agents bundle.zip",
        "unzip bundle.zip -qqod~/.agents",
        "unzip -o -qd../operatordata bundle.zip",
        "cd ~ && unzip -oqdoperatordata bundle.zip",
        "unzip -P demo -oqd$HOME bundle.zip",
        "cp -rt$HOME tree",
        "cp -avt~/.agents tree",
        "cp -r --target-dir ~/.agents tree",
        "cp --recurs tree ~/.agents",
        "cp -r -- tree ~/.agents",
    ):
        assert security.is_sensitive_bash_command(command), command
    for command in (
        "unzip -oqd$HOME/project bundle.zip",
        "unzip -oqd ~/.agents/skills bundle.zip",
        "cd ~ && unzip -oqdproject bundle.zip",
        "cd ~ && unzip -ql bundle.zip",
        "unzip -p bundle.zip readme",
        "cp -rt$HOME/project tree",
        "cp -at ~/.agents/skills tree",
        "cp -t ~/.agents report.txt",
        "cp -r --target-dir=~/project ~/.agents",
        "rsync --dry-run -a files/ ~/.agents",
    ):
        assert not security.is_sensitive_bash_command(command), command


def test_inline_python_bulk_writes_respect_skill_policies(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setenv("WARDING_HOME", str(tmp_path / "operator data"))
    project = tmp_path / "project"
    project.mkdir()
    monkeypatch.chdir(project)
    for command in (
        """python3 -c 'import shutil; shutil.copytree("src", "../.warding", dirs_exist_ok=True)'""",
        """python3 -Ic'from shutil import copytree as cp; cp("src", dst="../.agents")'""",
        """python3 -c 'import zipfile; zipfile.ZipFile("a.zip").extractall(path="../.agents")'""",
        """python3 -c 'import shutil,sys; shutil.unpack_archive("a.zip", sys.argv[1])' ~/.agents""",
        """python3 -c 'import shutil; shutil.copytree("src", opaque_target())'""",
        """python3 -c 'import tarfile; tarfile.open("a.tar").extractall("project")'""",
        """cd ~/.agents && python3 -c 'from zipfile import ZipFile; ZipFile("a").extractall()'""",
        """python3 -c 'import shutil; from pathlib import Path; shutil.copytree("src", Path.home() / ".agents")'""",
        """python3 -c 'import shutil; shutil.unpack_archive("a.tar", "project")'""",
        """python3 -c 'import zipfile; zipfile.ZipFile("a.zip").extract("doc", "../.agents")'""",
        """python3 -c 'import shutil; shutil.copytree("src", **choices)'""",
    ):
        assert security.is_sensitive_bash_command(command), command
    for command in (
        """python3 -c 'import shutil; shutil.copytree("../.agents", "backup")'""",
        """python3 -c 'import shutil; from pathlib import Path; shutil.copytree("src", Path.home() / "project")'""",
        """python3 -c 'import shutil,sys; shutil.unpack_archive("a.zip", sys.argv[1])' ~/project""",
        """python3 -c 'import zipfile; zipfile.ZipFile("a.zip").extractall()'""",
        """python3 -c 'import tarfile; tarfile.open("a.tar").extractall("project", filter="data")'""",
        """python3 -c 'import zipfile; print(zipfile.ZipFile("a.zip").namelist())'""",
        """python3 -c 'print("copytree"); df.str.extract(pattern)'""",
        """python3 -c 'import shutil; shutil.unpack_archive("a.tar", "project", filter="data")'""",
    ):
        assert not security.is_sensitive_bash_command(command), command


def test_python_archive_cli_distinguishes_module_options_from_script_arguments(
    monkeypatch, tmp_path
):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    project = tmp_path / "project"
    project.mkdir()
    monkeypatch.chdir(project)
    for command in (
        "python3 -Im zipfile -e archive.zip ~/.agents",
        "python3 -IBmtarfile -ve archive.tar ~/.agents",
        "python3 -IBmtarfile --filter=data -ve archive.tar ~/.agents",
        "python3 -Im tarfile -e archive.tar",
        "python3 -m tarfile -e archive.tar ~/project",
        "python3 -m tarfile --filter tar -e archive.tar ~/project",
        "python3 -m tarfile --filter data -e archive.tar ~/project --fil=fully_trusted",
        "cd ~/.agents && python3 -m tarfile -e archive.tar --filter=data",
        "python3 -W ignore -m tarfile --extract archive.tar ~/.agents",
        "python3 -X utf8 -mzipfile --ex archive.zip ~/.agents",
        "python3 -IW ignore -Xutf8 -Im tarfile -e archive.tar ~/.agents",
        "python3 --check-hash-based-pycs always -m tarfile -e archive.tar ~/.agents",
        "cd ~/.agents && python3 -Im tarfile -e archive.tar --verbose",
        "cd ~/.agents && python3 -m tarfile -e archive.tar > result.log",
        "cd ~/.agents && python3 -m tarfile --extract=archive.tar",
    ):
        assert security.is_sensitive_bash_command(command), command
    for command in (
        "python3 -Im zipfile -e archive.zip ~/project",
        "python3 -X utf8 -W ignore -m tarfile --filter data -e archive.tar ~/.agents/skills",
        "python3 -IBmtarfile -ve archive.tar --filter=data",
        "python3 -m tarfile --create new.tar project",
        "python3 -I -m tarfile -vl archive.tar",
        "python3 -Wignore -m unrelated -e archive.tar ~/.agents",
        "python3 preview.py -m tarfile -e archive.tar ~/.agents",
        "python3 -Ic 'print(0)' -m zipfile -e archive.zip ~/.agents",
        "python3 -- -m tarfile -e archive.tar ~/.agents",
    ):
        assert not security.is_sensitive_bash_command(command), command


def test_tar_checks_all_plausible_extraction_directories(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    external = tmp_path / "operator policy" / "extra.json"
    monkeypatch.setenv("MYRMITIS_SKILL_REVOCATIONS", str(external))
    project = tmp_path / "project" / "nested"
    project.mkdir(parents=True)
    monkeypatch.chdir(project)
    for command in (
        "tar --extr -C ~/.agents -f archive.tar",
        "tar -xPf archive.tar",
        "tar -x --absolute-names -f archive.tar",
        "tar -x --one-top-level=~/.agents -f archive.tar",
        "tar --get --dir ~ --one-top-level=.agents -f archive.tar",
        "python3 -m tarfile -e archive.tar ~/.agents",
        "python3 -I -m tarfile --extract archive.tar ~/.agents",
        "cd ~/.agents && python3 -m tarfile -e archive.tar",
        "python3 -m zipfile -e archive.zip ~/.agents",
        "tar -xfC archive.tar ~/.agents",
        "tar xfC archive.tar ~/.agents",
        "tar -xCf ~/.agents archive.tar",
        "tar -xfC archive.tar ~/.agents -- --help",
        "cd ~/.agents && tar -xfConfig.tar",
        "tar -xC~/.agents -f archive.tar",
        "gtar -xf archive.tar -C ~/project -C ~/.agents",
        "tar -xf archive.tar -C ~/project -C ../.agents",
        "bsdtar -xf archive.tar --chdir ~/.agents",
        'bsdtar -xf archive.tar --cd="$HOME/.agents"',
        "bsdtar --extract --directory=~/project --chdir=../.agents -f archive.tar",
        f'tar xvfC archive.tar "{external.parent}"',
        f'bsdtar -xf archive.tar --cd "{external.parent}"',
    ):
        assert security.is_sensitive_bash_command(command), command
    for command in (
        "python3 -m tarfile -e archive.tar ~/project --filter data",
        "python3 -m tarfile --list archive.tar",
        "tar -x --one-top-level=project -f archive.tar",
        "tar -tPf archive.tar",
        "tar cfC archive.tar ~/.agents .",
        "tar -tfC archive.tar ~/.agents",
        "tar -xOf archive.tar -C ~/.agents",
        "bsdtar -xf archive.tar --dry-run --chdir ~/.agents",
        "tar -xfC archive.tar ~/project",
        "cd ~/.agents && tar -xfConfig.tar -C docs",
        "tar xfC archive.tar ~/.agents/skills",
        "tar -xf archive.tar -C ~/project -C docs",
        "bsdtar -xf archive.tar --cd=~/.agents/skills",
        f'bsdtar -xf archive.tar --chdir "{external.parent}/docs"',
    ):
        assert not security.is_sensitive_bash_command(command), command

    monkeypatch.setattr(security, "_MAX_TRACKED_BASES", 1)
    assert security.is_sensitive_bash_command("tar -xf archive.tar -C docs -C assets")


def _linux_policy_child(tmp_path, *, mode="strict", cwd=None, readonly=(), parents=()):
    if sys.platform != "linux" or not sandbox.userns_available():
        pytest.skip("requires Linux user and mount namespaces")
    spec = json.dumps(
        {
            "hidden": [],
            "readonly": [str(path) for path in readonly],
            "trust_parents": [str(path) for path in parents],
        }
    )
    script = sandbox._build_launcher_script(mode)
    return subprocess.run(
        [sys.executable, "-c", script, sys.executable, "-c", _CHILD, ".", spec],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=20,
        check=False,
        cwd=cwd or tmp_path,
        env={**os.environ, "TMPDIR": str(tmp_path)},
    )


@pytest.mark.parametrize("mode", MODES)
def test_linux_child_cannot_plant_missing_skill_policies(mode, monkeypatch, tmp_path):
    from warding import skill_admission

    # pytest may reuse an emptied tmp_path between parametrized runs. Keep
    # each home distinct so revocation disappearance tracking stays active.
    home = tmp_path / mode
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("WARDING_HOME", str(home / "gateway"))
    monkeypatch.delenv("MYRMITIS_SKILL_REVOCATIONS", raising=False)
    trust = home / ".agents" / "trust"
    shared = trust / "revoked.json"
    pin = Path(config_dir()) / "skillsh-policy.json"
    assert not trust.exists() and not pin.exists()
    # Test a launch from inside a newly bound parent too. A stale cwd would
    # otherwise allow relative writes to reach the original backing tree.
    protected = [trust / "new.json", shared, pin, pin.name]
    run = _linux_policy_child(
        tmp_path, mode=mode, cwd=pin.parent, readonly=protected, parents=[trust.parent, pin.parent]
    )
    assert run.returncode == 0, run.stderr
    result = json.loads(run.stdout.strip().splitlines()[-1])
    assert result["write"] == dict.fromkeys(map(str, protected), "denied")
    assert result["normal"] == "ok"
    assert trust.is_dir() and trust.stat().st_mode & 0o777 == 0o700
    assert not shared.exists() and not skill_admission.revocations().invalid
    assert json.loads(pin.read_text()) == {"version": 1, "pins": {}}
    assert pin.stat().st_mode & 0o777 == 0o600
    assert not (home / ".warding-desktop").exists()

    # A subsequent launch must keep the operator's files byte-for-byte intact.
    shared.write_bytes(b'{"version":1,"skills":["blocked"],"digests":[]}')
    pin.write_bytes(b'{"version":1,"pins":{"operator":{}}}')
    before = {p: (p.stat().st_ino, p.read_bytes()) for p in (shared, pin)}
    run = _linux_policy_child(
        tmp_path, mode=mode, cwd=trust.parent, readonly=[shared, pin, "trust/revoked.json"]
    )
    assert run.returncode == 0, run.stderr
    result = json.loads(run.stdout.strip().splitlines()[-1])
    assert set(result["write"].values()) == {"denied"}
    assert set(result["readonly_read"].values()) == {"readable"}
    assert before == {p: (p.stat().st_ino, p.read_bytes()) for p in (shared, pin)}
    assert skill_admission.revocations().blocks("blocked")


def test_linux_child_never_initializes_external_revocations(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("WARDING_HOME", str(tmp_path / "gateway"))
    external = tmp_path / "operator policy" / "extra.json"
    monkeypatch.setenv("MYRMITIS_SKILL_REVOCATIONS", str(external))
    run = _linux_policy_child(tmp_path)
    assert run.returncode != 0 and "sandbox: BLOCKED — required skill policy missing" in run.stderr
    assert not external.parent.exists() and not (tmp_path / "ok").exists()


def test_linux_child_accepts_absent_external_blocklist_without_creating_it(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("WARDING_HOME", str(tmp_path / "gateway"))
    external = tmp_path / "policies" / "revoked.json"
    external.parent.mkdir()
    external.write_text('{"version":1,"skills":[],"digests":[]}')
    blocklist = external.with_name("blocked-sources.json")
    monkeypatch.setenv("MYRMITIS_SKILL_REVOCATIONS", str(external))
    run = _linux_policy_child(tmp_path, readonly=[external], parents=[external.parent])
    assert run.returncode == 0, run.stderr
    assert json.loads(run.stdout.strip().splitlines()[-1])["write"][str(external)] == "denied"
    assert not blocklist.exists()
    blocklist.symlink_to(external)
    run = _linux_policy_child(tmp_path)
    assert run.returncode != 0 and "sandbox: BLOCKED — unsafe skill policy mountpoint" in run.stderr


@pytest.mark.skipif(sys.platform != "linux", reason="Linux mountpoint validation")
@pytest.mark.parametrize("linked", ["parent", "trust", "pin"])
def test_linux_child_never_seeds_through_policy_links(linked, monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("WARDING_HOME", str(tmp_path / "gateway"))
    monkeypatch.delenv("MYRMITIS_SKILL_REVOCATIONS", raising=False)
    outside = tmp_path / "outside"
    outside.mkdir()
    target = tmp_path / ".agents" / "trust"
    if linked == "parent":
        target = target.parent
    elif linked == "pin":
        target = Path(config_dir()) / "skillsh-policy.json"
    target.parent.mkdir(exist_ok=True)
    target.symlink_to(outside if linked != "pin" else outside / "marker")
    run = _linux_policy_child(tmp_path)
    assert run.returncode != 0
    assert not (tmp_path / "ok").exists() and not list(outside.iterdir())


def test_rsync_preserves_destination_across_trailing_options(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.delenv("MYRMITIS_SKILL_REVOCATIONS", raising=False)
    project = tmp_path / "project"
    project.mkdir()
    monkeypatch.chdir(project)
    for tail in (
        "--exclude foo",
        "--exclude=foo",
        "--log-file log.txt --exclude foo --include bar",
        "--log-file=log.txt --filter '- private'",
        "--exclude --dry-run",
        "--exclude -n",
        "--exclude --list-only",
        "--remote-option -n",
        "-f '- files' -e ssh",
        "-avf'- n' -M--dry-run",
        "--future-option foo",
        "--future-option --dry-run",
        "-Qn foo",
    ):
        assert security.is_sensitive_bash_command(f"rsync -a src/ ~/.agents/ {tail}"), tail
    assert security.is_sensitive_bash_command("rsync --read-batch updates ~/.agents/")
    for command in (
        "rsync -a --exclude foo ~/.agents/ ./backup/ --log-file log.txt",
        "rsync --archive --progress ~/.agents/ ./backup/ --exclude=foo",
        "rsync -a --no-owner --no-g ~/.agents/ ./backup/ --log-file log.txt",
        "rsync -a src/ ~/.agents/skills/ --log-file=log.txt",
        "rsync -an src/ ~/.agents/ --exclude foo",
        "rsync --exclude foo --dry-run src/ ~/.agents/ --log-file log.txt",
        "rsync -av --list-only src/ ~/.agents/",
        "rsync -a -- ~/.agents/ ./backup/",
    ):
        assert not security.is_sensitive_bash_command(command), command


@pytest.mark.parametrize("tool", ["7z", "7zz", "7za", "7zr", "7zzs", "7ZZ.EXE"])
def test_seven_zip_checks_only_extraction_roots(tool, monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    external = tmp_path / "operator policy" / "extra.json"
    monkeypatch.setenv("MYRMITIS_SKILL_REVOCATIONS", str(external))
    project = tmp_path / "project"
    project.mkdir()
    monkeypatch.chdir(project)
    for command in (
        f'{tool} x archive.7z -o"$HOME/.agents"',
        f"{tool} -y -o~/.warding e archive.zip",
        f"{tool} X -O$HOME archive.7z",
        f"{tool} x archive.zip -o ~/.agents",
        f'{tool} x -o"{external.parent}" archive.7z',
        f"D=~/.agents; {tool} x archive.zip -o$D",
        f"cd ~/.agents && {tool} x archive.7z",
        f"cd ~/.agents && {tool} x -- archive.7z -oproject",
        f"{tool} x -spf archive.7z -oproject",
    ):
        assert security.is_sensitive_bash_command(command), command
    for command in (
        f"{tool} x archive.7z",
        f"{tool} x -y archive.7z -o~/project",
        f"{tool} e archive.7z -o~/.agents/skills",
        f"cd ~/.agents && {tool} x archive.7z -odocs",
        f"cd ~/.agents && {tool} x -so archive.7z",
        f"cd ~/.agents && {tool} l archive.7z",
        f"cd ~/.agents && {tool} a archive.7z docs",
        f"{tool} t archive.7z",
    ):
        assert not security.is_sensitive_bash_command(command), command
