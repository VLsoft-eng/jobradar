"""Filesystem tools tests (ticket C2)."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from agent_core.tools.fs import FileSystemTools


class FileSystemToolsTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.fs = FileSystemTools(self.root)
        (self.root / "src").mkdir()
        (self.root / "src" / "app.py").write_text("def main():\n    pass\n", encoding="utf-8")
        (self.root / "notes.md").write_text("line one\nline two\nline three\n", encoding="utf-8")
        (self.root / ".git").mkdir()
        (self.root / ".git" / "config").write_text("x", encoding="utf-8")

    def tearDown(self):
        self._tmp.cleanup()

    def test_read_with_line_range(self):
        out = self.fs.read("notes.md", offset=2, limit=2)
        self.assertIn("lines 2-3 of 3", out)
        self.assertIn("line two", out)
        self.assertIn("line three", out)

    def test_read_missing_file(self):
        self.assertTrue(self.fs.read("nope.txt").startswith("Error"))

    def test_write_creates_parents(self):
        out = self.fs.write("deep/nested/new.txt", "hello")
        self.assertIn("OK", out)
        self.assertEqual((self.root / "deep" / "nested" / "new.txt").read_text(encoding="utf-8"), "hello")

    def test_edit_exact_single_match(self):
        out = self.fs.edit("notes.md", "line two", "LINE TWO")
        self.assertIn("OK", out)
        self.assertIn("LINE TWO", (self.root / "notes.md").read_text(encoding="utf-8"))

    def test_edit_ambiguous_requires_replace_all(self):
        (self.root / "dup.txt").write_text("x\nx\n", encoding="utf-8")
        out = self.fs.edit("dup.txt", "x", "y")
        self.assertIn("matches 2 places", out)
        out = self.fs.edit("dup.txt", "x", "y", replace_all=True)
        self.assertIn("OK", out)
        self.assertEqual((self.root / "dup.txt").read_text(encoding="utf-8"), "y\ny\n")

    def test_edit_missing_old_string(self):
        self.assertIn("not found", self.fs.edit("notes.md", "no such line", "z"))

    def test_path_jail_blocks_escape(self):
        out = self.fs.write("../escaped.txt", "nope")
        self.assertTrue(out.startswith("Error"))
        self.assertFalse((self.root.parent / "escaped.txt").exists())

    def test_absolute_path_inside_root_is_allowed(self):
        out = self.fs.write(str(self.root / "abs.txt"), "ok")
        self.assertIn("OK", out)

    def test_list_dir_hierarchical_and_skips_git(self):
        (self.root / "src" / "sub").mkdir()
        (self.root / "src" / "sub" / "x.txt").write_text("12345", encoding="utf-8")
        out = self.fs.list_dir(".", depth=3)
        self.assertIn("src/", out)
        self.assertIn("src/app.py", out)
        self.assertIn("src/sub/x.txt (5 b)", out)
        self.assertIn("notes.md", out)
        self.assertNotIn(".git", out)

    def test_list_dir_depth_limit(self):
        # depth counts levels below the root: depth=1 -> entries of the root only
        (self.root / "a" / "b").mkdir(parents=True)
        (self.root / "a" / "b" / "deep.txt").write_text("1", encoding="utf-8")
        shallow = self.fs.list_dir(".", depth=1)
        self.assertIn("a/", shallow)
        self.assertNotIn("deep.txt", shallow)
        deep = self.fs.list_dir(".", depth=3)
        self.assertIn("a/b/deep.txt", deep)


if __name__ == "__main__":
    unittest.main()
