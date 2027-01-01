"""Regression probes for imported subprocess aliases without product dependencies."""

from __future__ import annotations

import contextlib
import importlib.util
import io
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "check_subprocess_encoding.py"
SPEC = importlib.util.spec_from_file_location("check_subprocess_encoding", SCRIPT)
assert SPEC is not None and SPEC.loader is not None
gate = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(gate)


class SubprocessAliasTests(unittest.TestCase):
    def test_supported_imports_and_call_locations(self) -> None:
        for module, names in (
            ("subprocess", ("run", "Popen", "call", "check_call", "check_output")),
            ("warding.sandbox", ("run_limited", "popen_limited")),
        ):
            for name in names:
                with self.subTest(module=module, name=name):
                    source = f"from {module} import {name} as launch\nlaunch([], text=True)\n"
                    self.assertEqual(gate._violations_in_source(source), [2])
        self.assertEqual(
            gate._violations_in_source(
                "from subprocess import run as launch, check_output as read\n"
                "launch([], text=True)\nread([], universal_newlines=True)\n"
            ),
            [2, 3],
        )
        self.assertEqual(
            gate._violations_in_source(
                "from subprocess import run as launch\nlaunch(\n    [],\n    text=True,\n)\n"
            ),
            [2],
        )

    def test_local_nested_and_late_imports(self) -> None:
        for source, lines in (
            (
                "def f():\n    from subprocess import run as launch\n"
                "    launch([], text=True)\n",
                [3],
            ),
            (
                "def f():\n    from subprocess import run as launch\n"
                "    def g():\n        launch([], text=True)\n",
                [4],
            ),
            (
                "def f():\n    launch([], text=True)\nfrom subprocess import run as launch\n",
                [2],
            ),
        ):
            with self.subTest(source=source):
                self.assertEqual(gate._violations_in_source(source), lines)

    def test_alias_does_not_escape_its_scope(self) -> None:
        for source in (
            "from unrelated import run as launch\nlaunch([], text=True)\n",
            "from .subprocess import run as launch\nlaunch([], text=True)\n",
            "from subprocess import run as launch\ndef f(launch):\n    launch(text=True)\n",
            "from subprocess import run as launch\nlaunch = fake\nlaunch(text=True)\n",
            "def f():\n    from subprocess import run as launch\ndef g():\n"
            "    launch(text=True)\n",
            "from subprocess import run as launch\n[launch(text=True) for launch in values]\n",
            "from subprocess import run as launch\n(lambda launch: launch(text=True))(fake)\n",
            "class A:\n    from subprocess import run as launch\n"
            "    def method(self):\n        launch(text=True)\n",
        ):
            with self.subTest(source=source):
                self.assertEqual(gate._violations_in_source(source), [])

    def test_shadowed_sibling_does_not_hide_a_real_call(self) -> None:
        source = (
            "def f():\n    from subprocess import run as launch\n"
            "    launch([], text=True)\n"
            "def g(launch):\n    launch(text=True)\n"
        )
        self.assertEqual(gate._violations_in_source(source), [3])

    def test_nested_class_looks_outside_the_containing_class(self) -> None:
        self.assertEqual(
            gate._violations_in_source(
                "from subprocess import run as launch\nclass C:\n    launch = fake\n"
                "    class D:\n        launch([], text=True)\n"
            ),
            [5],
        )
        self.assertEqual(
            gate._violations_in_source(
                "class C:\n    from subprocess import run as launch\n"
                "    class D:\n        launch([], text=True)\n"
            ),
            [],
        )

    def test_evaluation_order_and_containing_scope_bindings(self) -> None:
        cases = (
            (
                "from subprocess import run as launch\n"
                "for launch in launch([], text=True):\n    pass\n",
                [2],
            ),
            (
                "async def f():\n    from subprocess import run as launch\n"
                "    async for launch in launch([], text=True):\n        pass\n",
                [3],
            ),
            (
                "from subprocess import run as launch\n"
                "def launch(value=launch([], text=True)):\n    launch(text=True)\n",
                [2],
            ),
            (
                "from subprocess import run as launch\ndef f():\n"
                "    [(launch := fake) for item in values]\n    launch(text=True)\n",
                [],
            ),
        )
        for source, expected in cases:
            with self.subTest(source=source):
                self.assertEqual(gate._violations_in_source(source), expected)

    def test_text_mode_and_existing_escape_contracts(self) -> None:
        prefix = "from subprocess import run as launch\n"
        for call in (
            "launch([], text=True)",
            "launch([], text=True, encoding=None)",
            "launch([], **{'text': True})",
            "launch(['subprocess-encoding: locale'], text=True)",
        ):
            with self.subTest(call=call):
                self.assertEqual(gate._violations_in_source(prefix + call), [2])
        for call in (
            "launch([], text=True, encoding='utf-8')",
            "launch([], text=True, **UTF8_TEXT)",
            "launch([], text=True)  # subprocess-encoding: locale",
            "launch([], text=False)",
            "launch([], capture_output=True)",
        ):
            with self.subTest(call=call):
                self.assertEqual(gate._violations_in_source(prefix + call), [])

    def test_exception_targets_bind_locally_after_the_exception_type(self) -> None:
        prefix = "from subprocess import run as launch\n"
        cases = (
            (
                prefix + "try:\n    pass\nexcept Exception as launch:\n"
                "    launch(text=True)\nlaunch(text=True)\n",
                [6],
            ),
            (
                prefix + "try:\n    pass\nexcept launch([], text=True) as launch:\n"
                "    launch(text=True)\n",
                [4],
            ),
            (
                prefix + "def f():\n    launch(text=True)\n    try:\n        pass\n"
                "    except Exception as launch:\n        launch(text=True)\n"
                "def sibling():\n    launch([], text=True)\n",
                [9],
            ),
        )
        for source, expected in cases:
            with self.subTest(source=source):
                self.assertEqual(gate._violations_in_source(source), expected)

    def test_pattern_captures_bind_before_guards_without_masking_sibling_aliases(self) -> None:
        prefix = "from subprocess import run as launch\n"
        for pattern in (
            '{"call": launch}',
            "[*launch]",
            "{**launch}",
            "value as launch",
            '{"a": launch} | {"b": launch}',
        ):
            with self.subTest(pattern=pattern):
                source = prefix + (
                    "def f():\n    launch(text=True)\n    match value:\n"
                    f"        case {pattern} if launch(text=True):\n"
                    "            launch(text=True)\n"
                    "def sibling():\n    launch([], text=True)\n"
                )
                self.assertEqual(gate._violations_in_source(source), [8])
        self.assertEqual(
            gate._violations_in_source(
                prefix + "match value:\n    case _:\n        launch([], text=True)\n"
            ),
            [4],
        )

    def test_unentered_branches_preserve_possible_imports(self) -> None:
        prefix = "from subprocess import run as launch\n"
        cases = (
            (
                "match None:\n    case {'call': launch}:\n        pass\n" "launch([], text=True)\n",
                [5],
            ),
            (
                "match value:\n    case {'call': launch}:\n        pass\n"
                "    case _:\n        launch([], text=True)\n",
                [6],
            ),
            (
                "try:\n    pass\nexcept Exception as launch:\n    pass\n"
                "except Other:\n    launch([], text=True)\n",
                [7],
            ),
            (
                "try:\n    pass\nexcept Exception as launch:\n    pass\n"
                "else:\n    launch([], text=True)\nfinally:\n    launch = fake\n"
                "launch(text=True)\n",
                [7],
            ),
            (
                "try:\n    risky()\n    launch = fake\nfinally:\n"
                "    launch([], text=True)\nlaunch(text=True)\n",
                [6],
            ),
            ("match value:\n    case launch:\n        pass\nlaunch(text=True)\n", []),
            (
                "match value:\n    case launch if False:\n        pass\n"
                "    case _:\n        launch(text=True)\n",
                [],
            ),
        )
        for source, expected in cases:
            with self.subTest(source=source):
                self.assertEqual(gate._violations_in_source(prefix + source), expected)

    def test_syntax_error_and_shrink_only_ratchet_remain(self) -> None:
        with self.assertRaises(SyntaxError):
            gate._violations_in_source("def invalid(:\n")
        self.assertEqual(
            gate._shrunken_baseline({"old.py": 3}, {"old.py": 5, "new.py": 1}),
            {"old.py": 3},
        )
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(gate._self_test(), 0)


if __name__ == "__main__":
    unittest.main()
