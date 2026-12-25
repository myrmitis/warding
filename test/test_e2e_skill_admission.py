"""Exercise the dashboard's public skill install and read routes with an offline archive."""

from __future__ import annotations

import hashlib
import io
import json
import threading
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from conftest import make_dir_link
from warding import skill_admission
from warding.config import paths
from warding.dashboard.handlers import discover, prompts
from warding.skill_providers import ProviderRegistry, SkillsShProvider, skillsh
from warding.skills import SkillsLoader, skills_dir

KEY = "skillsh/example-tools-demo"
SOURCE = "example/tools/demo"
INSTALL = "/api/skills/-/discover/install"
DETAIL = "/api/skills/" + KEY
REQUEST = {"provider": "skillsh", "skill_id": SOURCE, "overwrite": True}
pytestmark = pytest.mark.asyncio


@pytest.fixture
def catalog(tmp_path, monkeypatch):
    for var in ("WARDING_HOME", "HOME", "USERPROFILE"):
        monkeypatch.setenv(var, str(tmp_path))
    monkeypatch.delenv("MYRMITIS_SKILL_REVOCATIONS", raising=False)
    monkeypatch.setattr(paths, "_resolved_home", None)
    registry = ProviderRegistry()
    registry.register(SkillsShProvider())
    monkeypatch.setattr(discover, "_registry", registry)
    loader = SkillsLoader(skills_path=skills_dir(), install_builtins=False)
    app = web.Application()
    app["state"] = SimpleNamespace(context_builder=None, _standalone_skills=loader, _slots={})
    app.router.add_post(INSTALL, discover.api_skills_discover_install)
    app.router.add_get("/api/skills/{name:.+}", prompts.api_skill_detail)

    policy = tmp_path / "skillsh-policy.json"
    files = {"SKILL.md": b"Reviewed", "assets/note.txt": b"Original"}

    def approve(**changes):
        checksum = hashlib.sha256()
        for name, data in sorted(files.items()):
            checksum.update(
                name.encode() + b"\0" + hashlib.sha256(data).hexdigest().encode() + b"\n"
            )
        pin = {"source": SOURCE, "commit": "1" * 40, "sha256": checksum.hexdigest(), **changes}
        policy.write_text(json.dumps({"version": 1, "pins": {KEY: pin}}), encoding="utf-8")

    class Archive(io.BytesIO):
        status = 200

        def geturl(self):
            return "https://codeload.github.com/example/tools/zip/" + "1" * 40

    def download(request):
        body = Archive()
        assert request.full_url == body.geturl()
        with zipfile.ZipFile(body, "w") as archive:
            if files:
                archive.writestr("tools-commit/README.md", b"Outside the selected subtree")
            for name, data in files.items():
                archive.writestr("tools-commit/skills/demo/" + name, data)
        body.seek(0)
        return body

    monkeypatch.setattr(skillsh, "_open_no_internal_redirect", download)
    approve()
    return SimpleNamespace(
        app=app, policy=policy, folder=skills_dir() / KEY, approve=approve, files=files
    )


async def test_invalid_policy_never_fetches_an_archive(catalog, monkeypatch):
    download_calls = 0

    def unexpected_download(_request):
        nonlocal download_calls
        download_calls += 1
        return None

    monkeypatch.setattr(skillsh, "_open_no_internal_redirect", unexpected_download)
    async with TestClient(TestServer(catalog.app)) as client:
        # A valid pin padded past the policy size limit is still rejected.
        catalog.policy.write_bytes(catalog.policy.read_bytes().ljust((1 << 20) + 1, b" "))
        assert (await client.post(INSTALL, json=REQUEST)).status == 403
        for policy in ('{"version":1,"version":1}', '{"version":true}', '{"version":1}'):
            catalog.policy.write_text(policy, encoding="utf-8")
            assert (await client.post(INSTALL, json=REQUEST)).status == 403
        for change in (
            {"source": "invalid"},
            {"source": "other/tools/demo"},
            {"commit": "main"},
            {"sha256": "wrong"},
            {"path": 1},
            {"path": "skills/../demo"},
        ):
            catalog.approve(**change)
            assert (await client.post(INSTALL, json=REQUEST)).status == 403
        assert download_calls == 0
        assert not catalog.folder.exists()


async def test_changed_commit_during_download_prevents_install(catalog, monkeypatch):
    download = skillsh._open_no_internal_redirect

    def rotate_policy(request):
        response = download(request)
        catalog.approve(commit="2" * 40)
        return response

    monkeypatch.setattr(skillsh, "_open_no_internal_redirect", rotate_policy)
    async with TestClient(TestServer(catalog.app)) as client:
        assert (await client.post(INSTALL, json=REQUEST)).status == 403
        assert not catalog.folder.exists()


async def test_invalid_archive_or_local_drift_withholds_the_skill(catalog, tmp_path, monkeypatch):
    async with TestClient(TestServer(catalog.app)) as client:
        assert (await client.post(INSTALL, json=REQUEST)).status == 200
        loop_thread = threading.get_ident()
        verifier_threads = []
        verify = skill_admission.verified_body

        def record_verification(*args, **kwargs):
            verifier_threads.append(threading.get_ident())
            return verify(*args, **kwargs)

        monkeypatch.setattr(skill_admission, "verified_body", record_verification)
        assert (await client.get(DETAIL)).status == 200
        assert verifier_threads and loop_thread not in verifier_threads
        for invalid in (
            {},
            {"other": b"missing manifest"},
            {"skill.md": b"x", "SKILL.md": b"x"},
            {"../bad": b"outside"},
            {"SKILL.md": b"changed"},
        ):
            catalog.files.clear()
            catalog.files.update(invalid)
            assert (await client.post(INSTALL, json=REQUEST)).status == 403
            assert (await client.get(DETAIL)).status == 200
        note = catalog.folder / "assets/note.txt"
        note.write_bytes(b"changed")
        verifier_threads.clear()
        assert (await client.get(DETAIL)).status == 404
        assert verifier_threads and loop_thread not in verifier_threads
        note.write_bytes(b"Original")
        assert (await client.get(DETAIL)).status == 200
        outside = tmp_path / "outside"
        outside.mkdir()
        make_dir_link(catalog.folder / "link", outside)
        assert (await client.get(DETAIL)).status == 404


async def test_linked_install_location_is_never_updated(catalog, tmp_path):
    async with TestClient(TestServer(catalog.app)) as client:
        assert (await client.post(INSTALL, json=REQUEST)).status == 200
        outside = tmp_path / "outside"
        catalog.folder.rename(outside)
        make_dir_link(catalog.folder, outside)
        assert (await client.get(DETAIL)).status == 404
        assert (await client.post(INSTALL, json=REQUEST)).status == 403
        assert catalog.folder.samefile(outside)
        assert (outside / "assets/note.txt").read_bytes() == b"Original"


async def test_revocations_fail_closed_and_recover(catalog, tmp_path, monkeypatch):
    async with TestClient(TestServer(catalog.app)) as client:
        assert (await client.post(INSTALL, json=REQUEST)).status == 200
        extra = tmp_path / "revoked.json"
        monkeypatch.setenv("MYRMITIS_SKILL_REVOCATIONS", extra.name)
        assert (await client.get(DETAIL)).status == 404
        monkeypatch.setenv("MYRMITIS_SKILL_REVOCATIONS", str(extra))
        for names, digests in ((None, []), ([" "], []), ([], ["bad"]), (["DEMO"], [])):
            extra.write_text(json.dumps({"version": 1, "skills": names, "digests": digests}))
            assert (await client.get(DETAIL)).status == 404
        extra.write_text(json.dumps({"version": 1, "skills": [], "digests": []}))
        assert (await client.get(DETAIL)).status == 200
        shared = tmp_path / ".agents/trust/revoked.json"
        shared.parent.mkdir(parents=True)
        shared.write_text(json.dumps({"version": 1, "skills": [KEY], "digests": []}))
        assert (await client.post(INSTALL, json=REQUEST)).status == 403
        assert (await client.get(DETAIL)).status == 404


async def test_failed_update_restores_all_previous_files(catalog, monkeypatch):
    async with TestClient(TestServer(catalog.app)) as client:
        assert (await client.post(INSTALL, json=REQUEST)).status == 200
        original = Path.rename
        catalog.files["assets/note.txt"] = b"Updated"
        catalog.approve()

        def fail_publish(path, target):
            if path.name == "candidate" and target == catalog.folder:
                raise OSError("simulated publish failure")
            return original(path, target)

        with monkeypatch.context() as patch:
            patch.setattr(Path, "rename", fail_publish)
            assert (await client.post(INSTALL, json=REQUEST)).status == 403
        note = catalog.folder / "assets/note.txt"
        assert note.read_bytes() == b"Original"
        assert (await client.post(INSTALL, json=REQUEST)).status == 200
        assert note.read_bytes() == b"Updated"
        assert not list(catalog.folder.parent.glob(".review-*"))


@pytest.mark.parametrize("trigger", [False, True], ids=["always", "triggered"])
async def test_gateway_checks_public_bodies_off_loop_each_turn(
    catalog, tmp_path, monkeypatch, trigger
):
    from unittest.mock import AsyncMock, Mock

    from warding.config.loader import SkillsConfig, WardingConfig
    from warding.context import ContextBuilder
    from warding.dashboard.handlers import hooks, usage
    from warding.memory import MemoryStore
    from warding.providers.base import EVENT_COMPLETE

    mode = b"triggers: zebra quokka" if trigger else b"always: true"
    catalog.files["SKILL.md"] = b"---\nname: demo\n" + mode + b"\n---\nReviewed procedure"
    catalog.approve()
    async with TestClient(TestServer(catalog.app)) as client:
        assert (await client.post(INSTALL, json=REQUEST)).status == 200

    prompts_seen = []

    async def stream(prompt):
        prompts_seen.append(prompt)
        yield SimpleNamespace(kind=EVENT_COMPLETE)

    sessions = SimpleNamespace(
        get_or_create=AsyncMock(return_value=(SimpleNamespace(stream=stream), True, False)),
        record_success=Mock(),
    )
    loader = SkillsLoader(
        skills_path=skills_dir(),
        install_builtins=False,
        config=WardingConfig(skills=SkillsConfig(max_triggered=1)),
    )
    monkeypatch.setattr("warding.context._memory_stores", {})
    builder = ContextBuilder(memory=MemoryStore(workspace=tmp_path / "ws"), skills=loader)
    state = SimpleNamespace(sessions=sessions, context_builder=builder)
    monkeypatch.setattr(usage, "persist_token_record_async", AsyncMock())
    verification_threads = []
    verify = skill_admission.verified_body

    def record_verification(*args, **kwargs):
        verification_threads.append(threading.get_ident())
        return verify(*args, **kwargs)

    monkeypatch.setattr(skill_admission, "verified_body", record_verification)
    for attempt in range(2):
        if attempt:
            (catalog.folder / "assets/note.txt").write_bytes(b"changed")
        verification_threads.clear()
        await hooks._run_hook_inner(state, f"hook:demo-{attempt}", "zebra quokka", None)
        assert verification_threads and threading.get_ident() not in verification_threads
    assert "Reviewed procedure" in prompts_seen[0]
    assert "Reviewed procedure" not in prompts_seen[1]


async def test_blocked_publishers_override_approved_pins_before_download(catalog, monkeypatch):
    def forbidden_download(*args):
        pytest.fail("must refuse before contacting a publisher")

    monkeypatch.setattr(skill_admission, "download_commit", forbidden_download)
    baseline = Path(skill_admission.__file__).with_name("blocked-sources.json")
    data = baseline.read_bytes().replace(b"\r\n", b"\n")
    assert hashlib.sha256(data).hexdigest() == (
        "c4a58d677bc299d5eec088b5cb79a6a6cf8249d8458ce82f2a039487357366f0"
    )
    for publisher in json.loads(data)["sources"]:
        source = publisher.upper() + "/demo"
        catalog.approve(source=source)
        with pytest.raises(skill_admission.Refused, match="blocked_publisher"):
            skill_admission.fetch_reviewed(KEY, source)


async def test_live_publisher_policy_applies_to_installed_and_new_skills(
    catalog, monkeypatch, tmp_path
):
    local = tmp_path / ".agents" / "trust" / "blocked-sources.json"
    local.parent.mkdir(parents=True)
    extra = tmp_path / "revoked.json"
    extra.write_text(json.dumps({"version": 1, "skills": [], "digests": []}))
    monkeypatch.setenv("MYRMITIS_SKILL_REVOCATIONS", str(extra))
    async with TestClient(TestServer(catalog.app)) as client:
        assert (await client.post(INSTALL, json=REQUEST)).status == 200
        for policy in (local, extra.with_name("blocked-sources.json")):
            policy.write_text(json.dumps({"version": 1, "sources": ["Example/TOOLS.git"]}))
            assert (await client.post(INSTALL, json=REQUEST)).status == 403
            assert (await client.get(DETAIL)).status == 404
            policy.write_text(json.dumps({"version": 1, "sources": ["other/tools"]}))
            assert (await client.get(DETAIL)).status == 200
            policy.unlink()
            assert (await client.get(DETAIL)).status == 404
            policy.write_text(json.dumps({"version": 1, "sources": ["bad"]}))
            assert (await client.get(DETAIL)).status == 404
            policy.write_text(json.dumps({"version": 1, "sources": []}))
            assert (await client.get(DETAIL)).status == 200
