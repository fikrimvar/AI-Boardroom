"""Permanent architectural guard tests: Qt-free core, acyclic imports, slim main.py."""
import ast
from pathlib import Path
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
PACKAGE_DIR = ROOT / "ai_boardroom"
CORE_MODULES = [
    "ai_boardroom.storage",
    "ai_boardroom.config",
    "ai_boardroom.account",
    "ai_boardroom.model_catalog",
    "ai_boardroom.routing",
    "ai_boardroom.api_transport",
    "ai_boardroom.plan_options",
    "ai_boardroom.session_log",
    "ai_boardroom.readable_report",
    "ai_boardroom.negotiation",
    "ai_boardroom.prompts",
    "ai_boardroom.orchestrator",
    "ai_boardroom.session_service",
]


def _imported_roots(tree):
    roots = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                roots.add(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom) and node.module:
            roots.add(node.module.split(".")[0])
    return roots


def _internal_core_deps(path):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    deps = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.level == 1:
            if node.module:
                deps.add(node.module.split(".")[0])
            else:
                for alias in node.names:
                    deps.add(alias.name)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.startswith("ai_boardroom."):
                    parts = alias.name.split(".")
                    if len(parts) >= 2:
                        deps.add(parts[1])
    return deps


class ArchitectureTests(unittest.TestCase):
    def test_core_modules_have_no_pyqt6_imports_in_ast(self):
        offenders = []
        for py_file in sorted(PACKAGE_DIR.glob("*.py")):
            if py_file.name in ("main.py", "__main__.py"):
                continue
            tree = ast.parse(py_file.read_text(encoding="utf-8"))
            if "PyQt6" in _imported_roots(tree):
                offenders.append(py_file.name)
        self.assertEqual(offenders, [], f"Core modules must not import PyQt6: {offenders}")

    def test_importing_package_and_all_core_modules_does_not_load_pyqt6(self):
        script = f"""
import importlib, sys

class BlockPyQt6:
    def find_spec(self, fullname, path, target=None):
        if fullname == "PyQt6" or fullname.startswith("PyQt6."):
            raise ImportError("PyQt6 is blocked in headless core verification")
        return None

sys.meta_path.insert(0, BlockPyQt6())
import ai_boardroom
for mod in {CORE_MODULES!r}:
    importlib.import_module(mod)
assert not any(name == "PyQt6" or name.startswith("PyQt6.") for name in sys.modules)
print("CORE_IMPORTS_OK")
"""
        result = subprocess.run(
            [sys.executable, "-c", script],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)
        self.assertIn("CORE_IMPORTS_OK", result.stdout)

    def test_core_modules_have_no_circular_dependencies(self):
        core_files = {
            py_file.stem: py_file
            for py_file in PACKAGE_DIR.glob("*.py")
            if py_file.name not in ("main.py", "__main__.py", "__init__.py")
        }
        graph = {
            name: sorted(dep for dep in _internal_core_deps(path) if dep in core_files and dep != name)
            for name, path in core_files.items()
        }
        visiting = set()
        visited = set()
        cycles = []

        def dfs(node, trail):
            visiting.add(node)
            for nxt in graph.get(node, ()):
                if nxt in visiting:
                    cycles.append(trail[trail.index(nxt):] + [nxt])
                elif nxt not in visited:
                    dfs(nxt, trail + [nxt])
            visiting.remove(node)
            visited.add(node)

        for node in sorted(core_files):
            if node not in visited:
                dfs(node, [node])

        self.assertEqual(cycles, [], f"Circular imports detected among core modules: {cycles}")

    def test_main_py_is_slim_desktop_bootstrap(self):
        tree = ast.parse((PACKAGE_DIR / "main.py").read_text(encoding="utf-8"))
        top_classes = [node.name for node in tree.body if isinstance(node, ast.ClassDef)]
        top_funcs = [node.name for node in tree.body if isinstance(node, ast.FunctionDef)]
        self.assertEqual(top_classes, [], f"main.py should not define UI classes: {top_classes}")
        self.assertEqual(top_funcs, ["main"], f"main.py should only expose main(): {top_funcs}")

    def test_live_tools_parse_and_do_not_import_pyqt6(self):
        live_scripts = sorted((ROOT / "tools").glob("live_*.py"))
        self.assertTrue(live_scripts, "Expected live tool scripts under tools/")
        for script in live_scripts:
            tree = ast.parse(script.read_text(encoding="utf-8"))
            self.assertNotIn("PyQt6", _imported_roots(tree), f"{script.name} must not depend on PyQt6")


if __name__ == "__main__":
    unittest.main()
