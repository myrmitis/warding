#!/usr/bin/env python3
"""Reject direct/import-aliased os CWD calls; pytest's host floor covers runtime effects."""

from __future__ import annotations

import argparse
import ast
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MUTATORS = frozenset({"chdir", "fchdir"})
# This test deliberately leaks CWD to prove the host floor restores it before
# fixture finalizers. The exemption names a function, never a file or a line.
FLOOR_PROBE = (
    "test/test_host_isolation_floor.py",
    "TestTheWorkingDirectoryIsRestored.test_a_chdir_is_undone_before_fixture_finalizers_run",
)


def violations(source: str) -> list[tuple[int, str]]:
    tree = ast.parse(source)
    found: list[tuple[int, str]] = []

    class Imports(ast.NodeVisitor):
        def __init__(self) -> None:
            self.names: dict[str, str] = {}

        def visit_Import(self, node: ast.Import) -> None:
            for alias in node.names:
                if alias.name == "os":
                    self.names[alias.asname or alias.name] = "os"

        def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
            if node.level == 0 and node.module == "os":
                for alias in node.names:
                    if alias.name in MUTATORS:
                        self.names[alias.asname or alias.name] = "mutation"

        def visit_FunctionDef(self, node: ast.AST) -> None:
            pass

        visit_AsyncFunctionDef = visit_FunctionDef
        visit_ClassDef = visit_FunctionDef
        visit_Lambda = visit_FunctionDef

    imports = Imports()
    imports.visit(tree)

    class Locals(ast.NodeVisitor):
        def __init__(self) -> None:
            self.names: set[str] = set()
            self.globals: set[str] = set()

        def visit_Name(self, node: ast.Name) -> None:
            if isinstance(node.ctx, (ast.Store, ast.Del)):
                self.names.add(node.id)

        def visit_Import(self, node: ast.Import) -> None:
            self.names.update(alias.asname or alias.name.split(".")[0] for alias in node.names)

        def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
            self.names.update(alias.asname or alias.name for alias in node.names)

        def visit_FunctionDef(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
            self.names.add(node.name)

        visit_AsyncFunctionDef = visit_FunctionDef
        visit_ClassDef = visit_FunctionDef

        def visit_Lambda(self, node: ast.Lambda) -> None:
            pass

        def visit_ListComp(
            self, node: ast.ListComp | ast.SetComp | ast.DictComp | ast.GeneratorExp
        ) -> None:
            # Iteration targets belong to the comprehension; assignment
            # expressions in its other expressions bind in the containing scope.
            for generator in node.generators:
                self.visit(generator.iter)
                for condition in generator.ifs:
                    self.visit(condition)
            if isinstance(node, ast.DictComp):
                self.visit(node.key)
                self.visit(node.value)
            else:
                self.visit(node.elt)

        visit_SetComp = visit_ListComp
        visit_DictComp = visit_ListComp
        visit_GeneratorExp = visit_ListComp

        def visit_Global(self, node: ast.Global | ast.Nonlocal) -> None:
            self.globals.update(node.names)

        visit_Nonlocal = visit_Global

    class Visitor(ast.NodeVisitor):
        def __init__(self) -> None:
            self.scope: list[str] = []
            self.bindings: list[tuple[str, dict[str, str]]] = [("module", imports.names)]

        @property
        def names(self) -> dict[str, str]:
            return self.bindings[-1][1]

        def enclosing(self) -> dict[str, str]:
            return next(names for kind, names in reversed(self.bindings) if kind != "class")

        def visit_Import(self, node: ast.Import) -> None:
            for alias in node.names:
                name = alias.asname or alias.name.split(".")[0]
                self.names[name] = "os" if alias.name == "os" else ""

        def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
            for alias in node.names:
                name = alias.asname or alias.name
                self.names[name] = (
                    "mutation"
                    if node.level == 0 and node.module == "os" and alias.name in MUTATORS
                    else ""
                )

        def visit_Name(self, node: ast.Name) -> None:
            if isinstance(node.ctx, (ast.Store, ast.Del)):
                self.names[node.id] = ""

        def visit_Assign(self, node: ast.Assign) -> None:
            self.visit(node.value)
            for target in node.targets:
                self.visit(target)

        def visit_AnnAssign(self, node: ast.AnnAssign) -> None:
            if node.value is not None:
                self.visit(node.value)
            self.visit(node.target)

        def visit_NamedExpr(self, node: ast.NamedExpr) -> None:
            self.visit(node.value)
            self.visit(node.target)

        def visit_For(self, node: ast.For | ast.AsyncFor) -> None:
            self.visit(node.iter)
            self.visit(node.target)
            for statement in (*node.body, *node.orelse):
                self.visit(statement)

        visit_AsyncFor = visit_For

        def visit_FunctionDef(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
            for decorator in node.decorator_list:
                self.visit(decorator)
            for default in (*node.args.defaults, *node.args.kw_defaults):
                if default is not None:
                    self.visit(default)
            self.names[node.name] = ""
            names = self.enclosing().copy()
            local = Locals()
            local_imports = Imports()
            for statement in node.body:
                local.visit(statement)
                local_imports.visit(statement)
            names.update((name, "") for name in local.names - local.globals)
            names.update(local_imports.names)
            parameters = (*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs)
            masked = {arg.arg for arg in parameters}
            if node.args.vararg:
                masked.add(node.args.vararg.arg)
            if node.args.kwarg:
                masked.add(node.args.kwarg.arg)
            names.update((name, "") for name in masked)
            self.bindings.append(("function", names))
            self.scope.append(node.name)
            for statement in node.body:
                self.visit(statement)
            self.scope.pop()
            self.bindings.pop()

        visit_AsyncFunctionDef = visit_FunctionDef

        def visit_Lambda(self, node: ast.Lambda) -> None:
            for default in (*node.args.defaults, *node.args.kw_defaults):
                if default is not None:
                    self.visit(default)
            names = self.enclosing().copy()
            for argument in (*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs):
                names[argument.arg] = ""
            for argument in (node.args.vararg, node.args.kwarg):
                if argument is not None:
                    names[argument.arg] = ""
            self.bindings.append(("function", names))
            self.visit(node.body)
            self.bindings.pop()

        def visit_ListComp(
            self, node: ast.ListComp | ast.SetComp | ast.DictComp | ast.GeneratorExp
        ) -> None:
            self.visit(node.generators[0].iter)
            self.bindings.append(("comprehension", self.enclosing().copy()))
            for index, generator in enumerate(node.generators):
                if index:
                    self.visit(generator.iter)
                self.visit(generator.target)
                for condition in generator.ifs:
                    self.visit(condition)
            if isinstance(node, ast.DictComp):
                self.visit(node.key)
                self.visit(node.value)
            else:
                self.visit(node.elt)
            self.bindings.pop()

        visit_SetComp = visit_ListComp
        visit_DictComp = visit_ListComp
        visit_GeneratorExp = visit_ListComp

        def visit_ClassDef(self, node: ast.ClassDef) -> None:
            for expression in (*node.decorator_list, *node.bases):
                self.visit(expression)
            for keyword in node.keywords:
                self.visit(keyword.value)
            self.bindings.append(("class", self.enclosing().copy()))
            self.scope.append(node.name)
            for statement in node.body:
                self.visit(statement)
            self.scope.pop()
            self.bindings.pop()
            self.names[node.name] = ""

        def visit_Call(self, node: ast.Call) -> None:
            fn = node.func
            direct = (
                isinstance(fn, ast.Attribute)
                and isinstance(fn.value, ast.Name)
                and self.names.get(fn.value.id) == "os"
                and fn.attr in MUTATORS
            ) or (isinstance(fn, ast.Name) and self.names.get(fn.id) == "mutation")
            if direct:
                found.append((node.lineno, ".".join(self.scope)))
            self.generic_visit(node)

    Visitor().visit(tree)
    return found


def is_test(path: str) -> bool:
    parts = Path(path).parts
    return path.endswith(".py") and (
        parts[0] in {"test", "tests"}
        or (path.startswith("src/warding/apps/builtins/") and "tests" in parts)
    )


def check(root: Path) -> int:
    files = subprocess.run(
        ["git", "ls-files", "-z"],
        cwd=root,
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    ).stdout.split("\0")
    failures = 0
    probe_calls = 0
    for rel in filter(is_test, files):
        try:
            calls = violations((root / rel).read_text(encoding="utf-8"))
        except (SyntaxError, UnicodeError, OSError) as exc:
            print(f"{rel}: cannot audit test source: {exc}")
            failures += 1
            continue
        for line, function in calls:
            if (rel, function) == FLOOR_PROBE:
                probe_calls += 1
                continue
            print(f"{rel}:{line}: direct CWD mutation; use monkeypatch.chdir")
            failures += 1
    if probe_calls != 1:
        print(
            f"isolation-floor negative control must contain exactly one mutation, got {probe_calls}"
        )
        failures += 1
    print(f"test CWD gate: {failures} violation(s)")
    return int(bool(failures))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    args = parser.parse_args()
    return check(args.root)


if __name__ == "__main__":
    raise SystemExit(main())
