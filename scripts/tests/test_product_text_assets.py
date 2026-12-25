"""Product text contracts remain blocking when optional developer prose is absent."""

from __future__ import annotations

import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "docs_lint.py"
SPEC = importlib.util.spec_from_file_location("product_docs_lint", SCRIPT)
assert SPEC and SPEC.loader
gate = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = gate
SPEC.loader.exec_module(gate)


class ProductTextAssetTests(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory(prefix="warding-product-text-")
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.write(
            "src/warding/skills.py", '_RELOCATED_SKILLS: dict[str, str] = {"old": "dev/new"}\n'
        )
        self.write("src/warding/builtin_skills/dev/new/SKILL.md", "---\nname: new\n---\n")
        self.write(
            "src/warding/tips_allowlist.py", 'TIP_DOC_ALLOWLIST = frozenset({"feature.md"})\n'
        )
        self.write("src/warding/docs/feature.md", "# Feature\n")

    def write(self, path: str, content: str) -> Path:
        target = self.root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        return target

    def findings(self) -> list[str]:
        return gate.run_product_assets(self.root).coupling

    def test_optional_spec_absence_does_not_break_product_assets(self) -> None:
        self.write("src/warding/example.py", "# See docs/system-specs/optional.md\n")
        self.assertEqual(self.findings(), [])
        self.assertTrue(gate.run(self.root).phantom_refs)

    def test_python_test_data_is_not_a_citation(self) -> None:
        self.write(
            "src/warding/example.py",
            'probe = "# See docs/system-specs/optional.md"\n',
        )
        self.assertEqual(gate.run(self.root).phantom_refs, [])

    def test_python_inline_comments_and_docstrings_are_citations(self) -> None:
        for content in [
            "value = 1  # docs/system-specs/optional.md\n",
            '"""docs/system-specs/optional.md"""\n',
            'def example():\n    """docs/system-specs/optional.md"""\n',
        ]:
            with self.subTest(content=content):
                self.write("src/warding/example.py", content)
                self.assertTrue(gate.run(self.root).phantom_refs)

    def test_each_security_help_target_is_required(self) -> None:
        targets = [
            "docs/architecture/security-deep-dive.md",
            "docs/system-specs/modules/security.md",
        ]
        self.write(
            "website/src/pages/settings/SecurityPanel.tsx",
            "export const help = " + repr(targets) + "\n",
        )
        for path in targets:
            self.write(path, "# Security help\n")
        self.assertEqual(self.findings(), [])
        for path in targets:
            with self.subTest(path=path):
                (self.root / path).unlink()
                self.assertTrue(any(path in item for item in self.findings()))
                self.write(path, "# Security help\n")

    def test_product_navigation_replaces_an_optional_directory_index(self) -> None:
        consumer = self.write(
            "website/src/pages/settings/SecurityPanel.tsx",
            "const help = `${CODE_BASE}/docs/architecture/security-deep-dive.md`\n",
        )
        self.write("docs/architecture/security-deep-dive.md", "# Security help\n")
        self.write("docs/system-specs/modules/security.md", "# Security details\n")
        findings = gate.run(self.root)
        self.assertNotIn("docs/architecture/security-deep-dive.md", findings.unreachable)
        self.assertFalse(any("docs/architecture/" in x for x in findings.missing_index))
        self.write("docs/architecture/orphan.md", "# Orphan\n")
        findings = gate.run(self.root)
        self.assertIn("docs/architecture/orphan.md", findings.unreachable)
        self.assertTrue(any("docs/architecture/" in x for x in findings.missing_index))
        (self.root / "docs/architecture/orphan.md").unlink()
        consumer.write_text("export const panel = true\n", encoding="utf-8")
        findings = gate.run(self.root)
        self.assertIn("docs/architecture/security-deep-dive.md", findings.unreachable)
        self.assertTrue(any("docs/architecture/" in x for x in findings.missing_index))
        consumer.unlink()
        findings = gate.run(self.root)
        self.assertIn("docs/architecture/security-deep-dive.md", findings.unreachable)
        self.assertTrue(any("docs/architecture/" in x for x in findings.missing_index))

    def test_screenshot_transcript_fixture_is_not_product_navigation(self) -> None:
        self.write(
            "website/scripts/capture-pierre-misc-surfaces.mjs",
            "const transcript = 'https://example.invalid/docs/architecture/README.md'\n",
        )
        self.assertEqual(gate.run(self.root).phantom_refs, [])
        self.write("website/src/Example.tsx", "// See docs/architecture/README.md\n")
        self.assertTrue(gate.run(self.root).phantom_refs)

    def test_each_declared_product_document_is_guarded(self) -> None:
        for doc, consumers in gate.CODE_COUPLED_DOCS.items():
            with self.subTest(doc=doc):
                consumer = self.write(consumers[0], "reference: " + doc + "\n")
                target = self.write(doc, "# Product reference\n")
                self.assertFalse(any(doc in issue for issue in self.findings()))
                target.unlink()
                self.assertTrue(any(doc in issue for issue in self.findings()))
                consumer.unlink()

    def test_missing_tip_document_is_rejected(self) -> None:
        (self.root / "src/warding/docs/feature.md").unlink()
        self.assertTrue(any("feature.md" in item for item in self.findings()))

    def test_single_quoted_tip_and_invalid_allowlist_fail_loudly(self) -> None:
        self.write(
            "src/warding/tips_allowlist.py", "TIP_DOC_ALLOWLIST = frozenset({'absent.md'})\n"
        )
        self.assertTrue(any("absent.md" in item for item in self.findings()))
        for content in ["def invalid(:", "other = {}\n", "TIP_DOC_ALLOWLIST = runtime_value\n"]:
            with self.subTest(content=content):
                self.write("src/warding/tips_allowlist.py", content)
                self.assertTrue(any("allowlist" in item for item in self.findings()))

    def test_missing_and_empty_relocation_destinations_are_rejected(self) -> None:
        target = self.root / "src/warding/builtin_skills/dev/new/SKILL.md"
        target.unlink()
        self.assertTrue(any("dev/new" in item for item in self.findings()))
        target.write_text("\n", encoding="utf-8")
        self.assertTrue(any("dev/new" in item for item in self.findings()))

    def test_new_relocation_destination_is_not_silently_omitted(self) -> None:
        self.write(
            "src/warding/skills.py", '_RELOCATED_SKILLS: dict[str, str] = {"old": "other"}\n'
        )
        self.assertTrue(any("other" in item for item in self.findings()))

    def test_unparseable_or_missing_product_sources_fail_loudly(self) -> None:
        for content in ["def invalid(:", "other = {}\n", "_RELOCATED_SKILLS: dict = {1: 2}\n"]:
            with self.subTest(content=content):
                self.write("src/warding/skills.py", content)
                self.assertTrue(self.findings())
        (self.root / "src/warding/skills.py").unlink()
        (self.root / "src/warding/tips_allowlist.py").unlink()
        self.assertGreaterEqual(len(self.findings()), 2)


if __name__ == "__main__":
    unittest.main()
