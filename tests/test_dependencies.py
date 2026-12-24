"""Nothing shipped comes from a package: the game imports the standard library, the page its own files."""

import ast
import json
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OWN = {"terminal_starfield"}


class Dependencies(unittest.TestCase):
    def test_neither_the_game_nor_the_page_declares_one(self):
        self.assertEqual(re.findall(r"^\S*dependencies.*", (ROOT / "pyproject.toml").read_text(), re.M), ["dependencies = []"])
        self.assertNotIn("dependencies", json.loads((ROOT / "web/package.json").read_text()))

    @unittest.skipUnless(hasattr(sys, "stdlib_module_names"), "Python 3.10 added the list of standard modules")
    def test_the_python_imports_only_the_standard_library(self):
        for path in [ROOT / "starfield.py", ROOT / "web/src/bridge.py", *(ROOT / "terminal_starfield").glob("*.py")]:
            for node in ast.walk(ast.parse(path.read_text())):
                names = [alias.name for alias in node.names] if isinstance(node, ast.Import) else [node.module] if isinstance(node, ast.ImportFrom) and not node.level else []
                self.assertLessEqual({name.split(".")[0] for name in names}, sys.stdlib_module_names | OWN, path.name)

    def test_the_page_imports_only_its_own_files(self):
        found = r"""\bfrom\s*['"]([^'"]+)|^\s*import\s*['"]([^'"]+)|\b(?:import|url)\(\s*['"]([^'"]+)|@import\s*['"]([^'"]+)|\bsrc=['"]([^'"]+)"""
        for path in [ROOT / "web/index.html", *(path for path in (ROOT / "web/src").rglob("*") if path.suffix in (".js", ".css"))]:
            names = ["".join(groups) for groups in re.findall(found, path.read_text(), re.M)]
            self.assertEqual([name for name in names if not re.match(r"\.|/(?!/)|data:", name) or "node_modules" in name], [], path.name)


if __name__ == "__main__":
    unittest.main()
