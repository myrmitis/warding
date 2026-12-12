"""Mutation probes for the test-isolation lint, with no product imports."""

from __future__ import annotations

import importlib.util
import io
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "check_test_cwd.py"
SPEC = importlib.util.spec_from_file_location("check_test_cwd", SCRIPT)
assert SPEC and SPEC.loader
gate = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(gate)


class CwdGateTests(unittest.TestCase):
    def test_real_process_mutation_is_rejected(self) -> None:
        for source in (
            "import os\nos.chdir(path)",
            "import os as operating_system\noperating_system.chdir(path)",
            "from os import chdir\nchdir(path)",
            "from os import chdir as change\nchange(path)",
            "import os\nos.fchdir(fd)",
            "from os import fchdir as change\nchange(fd)",
            "import os\nasync def example():\n    os.chdir(path)",
            "def test_x():\n    os.chdir(path)\nimport os",
            "def test_x():\n    change(path)\nfrom os import chdir as change",
            "def outer():\n    def inner():\n        change(path)\n    from os import chdir as change",
            "import os\nos = os.chdir(path)",
            "import os\n[1 for item in os.chdir(path)]",
        ):
            with self.subTest(source=source):
                self.assertEqual(len(gate.violations(source)), 1)

    def test_managed_fixture_and_data_are_allowed(self) -> None:
        for source in (
            "monkeypatch.chdir(tmp_path)",
            "source = 'os.chdir(path)'",
            "# os.chdir(path)\npass",
            "import os\nos.getcwd()",
            "from os import chdir as change\ndef f(change):\n    change(path)",
            "def f():\n    from os import chdir as change\ndef g(change):\n    change(path)",
            "from os import chdir as change\nchange = fake\nchange(path)",
            "import os\n[os.chdir('x') for os in fake_objects]",
            "import os\n{os.chdir('x') for os in fake_objects}",
            "import os\n{os: os.chdir('x') for os in fake_objects}",
            "import os\n(os.chdir('x') for os in fake_objects)",
            "import os\n(lambda os: os.chdir('x'))(fake_object)",
            "from .os import chdir as change\nchange(path)",
        ):
            with self.subTest(source=source):
                self.assertEqual(gate.violations(source), [])

    def test_comprehension_target_does_not_bind_in_containing_function(self) -> None:
        for expression in (
            "[None for os in values]",
            "{None for os in values}",
            "{os: None for os in values}",
            "(None for os in values)",
        ):
            with self.subTest(expression=expression):
                source = f"import os\ndef f():\n    {expression}\n    os.chdir(path)"
                self.assertEqual(gate.violations(source), [(4, "f")])
        self.assertEqual(
            gate.violations(
                "import os\ndef f():\n    [(os := fake) for item in values]\n    os.chdir(path)"
            ),
            [],
        )

    def test_class_bindings_do_not_enclose_child_scopes(self) -> None:
        for body, expected in (
            ("    result = [os.chdir(path) for item in values]", [(4, "C")]),
            ("    change = lambda: os.chdir(path)", [(4, "C")]),
            ("    class D:\n        os.chdir(path)", [(5, "C.D")]),
        ):
            with self.subTest(body=body):
                self.assertEqual(
                    gate.violations("import os\nclass C:\n    os = fake\n" + body), expected
                )
                self.assertEqual(gate.violations("class C:\n    import os\n" + body), [])
        self.assertEqual(
            gate.violations(
                "class C:\n    import os\n    result = [None for item in os.chdir(path)]"
            ),
            [(3, "C")],
        )

    def test_parameters_shadow_until_the_local_import_executes(self) -> None:
        for source in (
            "def f(os):\n    os.chdir(path)\n    import os\n    os.chdir(path)",
            "def f(change):\n    change(path)\n    from os import chdir as change\n"
            "    change(path)",
        ):
            with self.subTest(source=source):
                self.assertEqual(gate.violations(source), [(4, "f")])

    def test_loop_iterable_is_evaluated_before_its_target_is_bound(self) -> None:
        self.assertEqual(
            gate.violations(
                "from os import chdir as change\nfor change in change(path) or []:\n    pass"
            ),
            [(2, "")],
        )
        self.assertEqual(
            gate.violations(
                "async def f():\n    from os import chdir as change\n"
                "    async for change in change(path):\n        pass"
            ),
            [(3, "f")],
        )

    def test_exception_is_scoped_to_exact_function(self) -> None:
        source = (
            "import os\n"
            "class TestTheWorkingDirectoryIsRestored:\n"
            "    def test_a_chdir_is_undone_before_fixture_finalizers_run(self):\n"
            "        os.chdir(path)\n"
            "    def unrelated(self):\n"
            "        os.chdir(path)\n"
        )
        violations = gate.violations(source)
        self.assertEqual(len(violations), 2)
        self.assertEqual(violations[0][1], gate.FLOOR_PROBE[1])
        self.assertNotEqual(violations[1][1], gate.FLOOR_PROBE[1])

    def test_syntax_failure_is_not_a_clean_scan(self) -> None:
        with self.assertRaises(SyntaxError):
            gate.violations("def broken(:")

    def test_both_collected_test_trees_are_in_scope(self) -> None:
        self.assertTrue(gate.is_test("test/test_example.py"))
        self.assertTrue(gate.is_test("src/warding/apps/builtins/example/tests/test_example.py"))
        self.assertFalse(gate.is_test("src/warding/platform_compat.py"))
        self.assertFalse(gate.is_test("test/README.md"))

    def test_repository_gate_detects_mutation_and_stale_exemption(self) -> None:
        with tempfile.TemporaryDirectory(prefix="warding-cwd-gate-") as directory:
            root = Path(directory)
            (root / "test").mkdir()
            probe = root / gate.FLOOR_PROBE[0]
            probe.write_text(
                "import os\nclass TestTheWorkingDirectoryIsRestored:\n"
                "    def test_a_chdir_is_undone_before_fixture_finalizers_run(self):\n"
                "        os.chdir(path)\n",
                encoding="utf-8",
            )
            candidate = root / "test" / "test_example.py"
            candidate.write_text("monkeypatch.chdir(tmp_path)\n", encoding="utf-8")
            for command in (["git", "init", "-q"], ["git", "add", "test"]):
                subprocess.run(
                    command,
                    cwd=root,
                    check=True,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                )
            with redirect_stdout(io.StringIO()):
                self.assertEqual(gate.check(root), 0)
                candidate.write_text("import os\nos.chdir(path)\n", encoding="utf-8")
                self.assertEqual(gate.check(root), 1)
                candidate.write_text("monkeypatch.chdir(tmp_path)\n", encoding="utf-8")
                probe.write_text("pass\n", encoding="utf-8")
                self.assertEqual(gate.check(root), 1)


if __name__ == "__main__":
    unittest.main()
