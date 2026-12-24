"""Operator-owned pins for public registry skills and shared emergency revocation.

Discovery is a search operation. Admission verifies all installed files, including
helper code, against a digest computed from an independently reviewed checkout.
A valid registry response cannot create an approval.
"""

from __future__ import annotations

import hashlib
import io
import json
import logging
import os
import re
import shutil
import stat
import tempfile
import zipfile
import zlib
from dataclasses import dataclass
from functools import lru_cache
from importlib.resources import files as package_files
from pathlib import Path, PureWindowsPath

from warding import protected_manifest
from warding.config.paths import config_dir
from warding.platform_compat import is_link_or_junction
from warding.skill_providers.skillsh import download_commit

logger = logging.getLogger(__name__)

PROVIDER = "skillsh"
# Registry keys and ZIP members use POSIX separators on every host.
# Split the wire representation before path normalization so that malformed
# empty and dot components cannot be silently folded into an allowed path.
REGISTRY_SEPARATOR = "/"
_ARCHIVE_SEPARATOR = "/"
POLICY_NAME = "skillsh-policy.json"
REVOCATION_ENV = "MYRMITIS_SKILL_REVOCATIONS"
_MAX_POLICY = 1 << 20
_MAX_BYTES = 5 << 20
_MAX_ENTRIES = 4096
_MAX_DEPTH = 32
_SOURCE = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,127}")
_SHA256 = re.compile("[0-9a-f]{64}")
_COMMIT = re.compile("[0-9a-f]{40}")
_MANIFEST = "SKILL.md"
_BLOCKLIST = "blocked-sources.json"
# A standalone home may have no shared policy. Once present, its disappearance
# must not erase the gateway's knowledge that this home participates.
_OBSERVED_SHARED_POLICIES: set[Path] = set()


class Refused(ValueError):
    """A policy, source or bundle cannot be verified."""


def public_key(name: str) -> bool:
    return name.partition(REGISTRY_SEPARATOR)[0].casefold() == PROVIDER


def valid_source(source: str) -> bool:
    parts = source.split(REGISTRY_SEPARATOR)
    return len(parts) == 3 and all(
        _SOURCE.fullmatch(p) and not p.endswith(".") and ".." not in p for p in parts
    )


def _read_file(path: Path, limit: int) -> bytes:
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or is_link_or_junction(path):
        raise Refused("unsafe_file")
    if info.st_size > limit:
        raise Refused("size_limit")
    with path.open("rb") as stream:
        opened = os.fstat(stream.fileno())
        if not os.path.samestat(info, opened) or opened.st_nlink != 1:
            raise Refused("file_changed")
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise Refused("size_limit")
    return data


def _unique(pairs: list[tuple[str, object]]) -> dict:
    result: dict = {}
    for key, value in pairs:
        if key in result:
            raise Refused("duplicate_key")
        result[key] = value
    return result


def _policy(path: Path) -> dict:
    try:
        data = json.loads(_read_file(path, _MAX_POLICY), object_pairs_hook=_unique)
    except (OSError, ValueError, RecursionError) as exc:
        raise Refused("unreadable_policy") from exc
    if not isinstance(data, dict) or type(data.get("version")) is not int or data["version"] != 1:
        raise Refused("unsupported_policy")
    return data


@dataclass(frozen=True)
class Revocations:
    names: frozenset[str] = frozenset()
    digests: frozenset[str] = frozenset()
    invalid: bool = False

    def blocks(self, name: str) -> bool:
        key = name.casefold()
        return (
            self.invalid or key in self.names or key.rsplit(REGISTRY_SEPARATOR, 1)[-1] in self.names
        )


def _revoked_by(path: Path) -> Revocations:
    data = _policy(path)
    names, digests = data.get("skills"), data.get("digests")
    if not isinstance(names, list) or not isinstance(digests, list):
        raise Refused("invalid_revocation_lists")
    if any(not isinstance(n, str) or not n or n.strip() != n for n in names):
        raise Refused("invalid_revocation_name")
    if any(not isinstance(h, str) or not _SHA256.fullmatch(h) for h in digests):
        raise Refused("invalid_revocation_digest")
    return Revocations(frozenset(n.casefold() for n in names), frozenset(digests))


def revocations() -> Revocations:
    """An external revocation file can add denials but never cancel shared ones."""
    override = os.environ.get(REVOCATION_ENV)
    try:
        path = Path.home() / ".agents" / "trust" / "revoked.json"
        try:
            path.lstat()
        except FileNotFoundError:
            if path in _OBSERVED_SHARED_POLICIES:
                raise Refused("missing_shared_revocations") from None
            default = Revocations()
        else:
            _OBSERVED_SHARED_POLICIES.add(path)
            default = _revoked_by(path)
        if override is None:
            return default
        external = Path(override)
        if not external.is_absolute():
            raise Refused("relative_revocation_path")
        other = _revoked_by(external)
        return Revocations(default.names | other.names, default.digests | other.digests)
    except (OSError, ValueError):
        logger.error("Skill revocation policy unavailable or invalid. Withholding skills.")
        return Revocations(invalid=True)


@dataclass(frozen=True)
class Pin:
    source: str
    commit: str
    sha256: str
    path: str


def _publisher_id(source: str) -> str:
    return source.casefold().removesuffix(".git")


@lru_cache(maxsize=1)
def _bundled_publishers() -> frozenset[str]:
    """The installed baseline is immutable. Read live policy separately on every check."""
    try:
        raw = package_files("warding").joinpath(_BLOCKLIST).read_bytes()
    except OSError as exc:
        raise Refused("missing_publisher_baseline") from exc
    if hashlib.sha256(raw.replace(b"\r\n", b"\n")).hexdigest() != (
        "c4a58d677bc299d5eec088b5cb79a6a6cf8249d8458ce82f2a039487357366f0"
    ):
        raise Refused("invalid_publisher_baseline")
    return frozenset(_publisher_id(item) for item in json.loads(raw)["sources"])


def _check_publisher(origin: str) -> None:
    publisher = _publisher_id(origin.rsplit(REGISTRY_SEPARATOR, 1)[0])
    if publisher in _bundled_publishers():
        raise Refused("blocked_publisher")
    paths = {Path.home() / ".agents" / "trust" / _BLOCKLIST}
    paths.update(Path(item) for item in protected_manifest.external_skill_policies()[1:])
    for path in paths:
        try:
            path.lstat()
        except FileNotFoundError:
            if path in _OBSERVED_SHARED_POLICIES:
                raise Refused("missing_publisher_policy") from None
            continue
        except OSError as exc:
            raise Refused("unreadable_publisher_policy") from exc
        _OBSERVED_SHARED_POLICIES.add(path)
        sources = _policy(path).get("sources")
        if not isinstance(sources, list):
            raise Refused("invalid_publisher_policy")
        for item in sources:
            if not isinstance(item, str) or not valid_source(item + "/skill"):
                raise Refused("invalid_publisher_policy")
            if _publisher_id(item) == publisher:
                raise Refused("blocked_publisher")


def check_pin(key: str, revoked: Revocations, source: str | None = None) -> Pin:
    """A slug binds exactly one publisher, source skill, reviewed commit and tree."""
    if (
        revoked.blocks(key)
        or not key.startswith(PROVIDER + REGISTRY_SEPARATOR)
        or not _SOURCE.fullmatch(key.partition(REGISTRY_SEPARATOR)[2])
    ):
        raise Refused("invalid_or_revoked_key")
    entries = _policy(config_dir() / POLICY_NAME).get("pins")
    row = entries.get(key) if isinstance(entries, dict) else None
    if not isinstance(row, dict):
        raise Refused("missing_pin")
    origin, commit, digest = row.get("source"), row.get("commit"), row.get("sha256")
    if not isinstance(origin, str) or not valid_source(origin) or revoked.blocks(origin):
        raise Refused("invalid_or_revoked_source")
    if source is not None and source != origin:
        raise Refused("source_changed")
    _check_publisher(origin)
    if not isinstance(commit, str) or not _COMMIT.fullmatch(commit):
        raise Refused("invalid_commit")
    if not isinstance(digest, str) or not _SHA256.fullmatch(digest) or digest in revoked.digests:
        raise Refused("invalid_or_revoked_digest")
    directory = row.get("path", "skills/" + origin.rsplit(REGISTRY_SEPARATOR, 1)[-1])
    if not isinstance(directory, str):
        raise Refused("invalid_path")
    if directory != ".":
        _validate_path(directory)
    return Pin(origin, commit, digest, directory)


def _validate_path(name: str) -> None:
    """Require the same unambiguous filenames on POSIX and Windows."""
    parts = name.split(_ARCHIVE_SEPARATOR)
    if (
        len(parts) > _MAX_DEPTH
        or "\\" in name
        or ":" in name
        or any(ord(c) < 32 for c in name)
        or any(
            not part
            or part.casefold() in {".", "..", ".git", "__pycache__"}
            or part.endswith((" ", "."))
            or PureWindowsPath(part).is_reserved()
            for part in parts
        )
    ):
        raise Refused("unsafe_path")


def bundle_digest(files: dict[str, bytes]) -> str:
    """SHA256 of sorted UTF-8 path + NUL + file SHA256 hex + LF records."""
    if _MANIFEST not in files or not files[_MANIFEST] or len(files) > _MAX_ENTRIES:
        raise Refused("invalid_manifest")
    digest = hashlib.sha256()
    total = 0
    for path in sorted(files):
        _validate_path(path)
        total += len(files[path])
        if total > _MAX_BYTES:
            raise Refused("size_limit")
        digest.update(path.encode("utf-8") + b"\0")
        digest.update(hashlib.sha256(files[path]).hexdigest().encode("ascii") + b"\n")
    return digest.hexdigest()


def _archive_files(archive: zipfile.ZipFile, directory: str) -> dict[str, bytes]:
    """Read a bounded subtree as data. Never extract an archive or run checkout hooks."""
    entries = archive.infolist()
    if not entries:
        raise Refused("empty_archive")
    root = entries[0].filename.partition(_ARCHIVE_SEPARATOR)[0] + _ARCHIVE_SEPARATOR
    prefix = root if directory == "." else root + directory + _ARCHIVE_SEPARATOR
    files: dict[str, bytes] = {}
    aliases: set[str] = set()
    remaining = _MAX_BYTES
    for entry in entries:
        if not entry.filename.startswith(prefix) or entry.is_dir():
            continue
        name = entry.filename[len(prefix) :]
        _validate_path(name)
        if (
            entry.orig_filename != entry.filename
            or name.casefold() in aliases
            or stat.S_IFMT(entry.external_attr >> 16) not in (0, stat.S_IFREG)
            or entry.file_size > remaining
            or len(files) >= _MAX_ENTRIES
        ):
            raise Refused("invalid_entry")
        aliases.add(name.casefold())
        with archive.open(entry) as stream:
            data = stream.read(remaining + 1)
        if len(data) != entry.file_size:
            raise Refused("invalid_size")
        remaining -= len(data)
        files[name] = data
    return files


def fetch_reviewed(key: str, source: str) -> dict[str, bytes]:
    """Use the reviewed commit and path, regardless of the current registry response."""
    pin = check_pin(key, revocations(), source)
    owner, repo, _ = pin.source.split(REGISTRY_SEPARATOR)
    raw = download_commit(owner, repo, pin.commit)
    if raw is None:
        raise Refused("pinned_source_unavailable")
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            files = _archive_files(archive, pin.path)
        if bundle_digest(files) != pin.sha256:
            raise Refused("bundle_changed")
        files[_MANIFEST].decode("utf-8")
    except (OSError, ValueError, RuntimeError, zipfile.BadZipFile, zlib.error, EOFError) as exc:
        raise Refused("invalid_archive") from exc
    if check_pin(key, revocations(), source) != pin:
        raise Refused("pin_changed")
    return files


def _snapshot(root: Path) -> dict[str, bytes]:
    stack = [root]
    count = 0
    remaining = _MAX_BYTES
    files: dict[str, bytes] = {}
    while stack:
        folder = stack.pop()
        if is_link_or_junction(folder):
            raise Refused("linked_directory")
        for entry in folder.iterdir():
            count += 1
            if count > _MAX_ENTRIES:
                raise Refused("entry_limit")
            rel = entry.relative_to(root).as_posix()
            _validate_path(rel)
            if is_link_or_junction(entry):
                raise Refused("linked_file")
            if entry.is_dir():
                stack.append(entry)
            else:
                data = _read_file(entry, remaining)
                files[rel] = data
                remaining -= len(data)
    return files


def verified_body(key: str, directory: Path, revoked: Revocations) -> bytes | None:
    """Return the verified buffer, so a second open cannot replace its contents."""
    try:
        pin = check_pin(key, revoked)
        if is_link_or_junction(directory.parent):
            raise Refused("linked_provider")
        files = _snapshot(directory)
        if bundle_digest(files) != pin.sha256:
            raise Refused("bundle_changed")
        return files[_MANIFEST]
    except (OSError, ValueError) as exc:
        reason = str(exc) if isinstance(exc, Refused) else "unreadable_tree"
        logger.warning("Withheld public skill %r (%s)", key, reason)
        return None


def install(root: Path, key: str, source: str, files: dict[str, bytes], overwrite: bool) -> int:
    """Stage off-catalog. Never replace the previous skill with an unverified one."""
    digest = bundle_digest(files)
    pin = check_pin(key, revocations(), source)
    if digest != pin.sha256:
        raise Refused("bundle_changed")
    destination = root / key
    parent = destination.parent
    if is_link_or_junction(parent) or is_link_or_junction(destination):
        raise Refused("linked_destination")
    parent.mkdir(parents=True, exist_ok=True)
    if parent.resolve() != root.resolve() / PROVIDER:
        raise Refused("invalid_destination")
    with tempfile.TemporaryDirectory(prefix=".review-", dir=parent) as temporary:
        staged = Path(temporary) / "candidate"
        for rel, content in files.items():
            path = staged / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("xb") as output:
                output.write(content)
        if (
            check_pin(key, revocations(), source) != pin
            or bundle_digest(_snapshot(staged)) != digest
        ):
            raise Refused("staged_verification_failed")
        if is_link_or_junction(parent) or is_link_or_junction(destination):
            raise Refused("linked_destination")
        # Keep the backup outside temporary cleanup. If even rollback fails,
        # the previous version remains intact for manual recovery.
        backup = parent / (Path(temporary).name + "-previous")
        if destination.exists():
            if not overwrite:
                raise Refused("destination_exists")
            destination.rename(backup)
        try:
            staged.rename(destination)
        except OSError:
            if backup.exists() and not destination.exists():
                backup.rename(destination)
            raise
        if backup.exists():
            try:
                shutil.rmtree(backup)
            except OSError:
                logger.warning("Retained previous skill backup at %r", backup)
    return len(files)
