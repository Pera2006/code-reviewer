"""
Tests for app/diff_parser.py

Covers:
  • Single hunk with additions, deletions, context
  • Multi-hunk patches
  • Empty / whitespace-only patches
  • Correct new-file line number mapping
  • Hunk headers with missing count (,n omitted)
"""

import pytest
from app.diff_parser import parse_patch, DiffLine


# ---------------------------------------------------------------------------
# Fixtures / helper patches
# ---------------------------------------------------------------------------

SIMPLE_PATCH = """\
@@ -1,4 +1,6 @@
 class Foo {
+    // Added comment
+    private string _name;
     public Foo() {}
-    public void Old() {}
+    public void New() {}
 }
"""

MULTI_HUNK_PATCH = """\
@@ -10,3 +10,4 @@
 using System;
+using System.Linq;
 
 namespace Acme
@@ -50,3 +51,4 @@
 {
+    private readonly IFoo _foo;
     public void Bar() {}
 }
"""

ONLY_DELETIONS = """\
@@ -5,4 +5,0 @@
-    public void Removed() {}
-    public void AlsoRemoved() {}
-    private int _dead;
-    private bool _flag;
"""

EMPTY_PATCH = ""
WHITESPACE_PATCH = "   \n\n   "


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

class TestParsePatch:

    def test_simple_patch_returns_added_lines_only(self):
        result = parse_patch(SIMPLE_PATCH)
        texts = [dl.text for dl in result]
        assert "    // Added comment\n" not in texts  # ensure no trailing newline confusion
        assert any("Added comment" in t for t in texts)
        assert any("private string _name" in t for t in texts)
        assert any("public void New" in t for t in texts)
        # Removed line should NOT appear
        assert all("Old" not in t for t in texts)

    def test_simple_patch_line_numbers(self):
        result = parse_patch(SIMPLE_PATCH)
        # Hunk starts at new line 1; context 'class Foo {' is line 1 (not added)
        # Line 2 = '    // Added comment'
        # Line 3 = '    private string _name;'
        # Line 4 = '    public Foo() {}'  (context, not returned)
        # Line 5 = '    public void New() {}'  (added)
        linenos = [dl.new_lineno for dl in result]
        assert linenos[0] == 2   # first added line
        assert linenos[1] == 3
        assert linenos[2] == 5

    def test_multi_hunk_correct_line_numbers(self):
        result = parse_patch(MULTI_HUNK_PATCH)
        assert len(result) == 2
        # First hunk: new_start=10, context 'using System;' is line 10, added is line 11
        assert result[0].new_lineno == 11
        assert "using System.Linq" in result[0].text
        # Second hunk: new_start=51, context '{' is line 51, added is line 52
        assert result[1].new_lineno == 52
        assert "IFoo" in result[1].text

    def test_only_deletions_returns_empty(self):
        result = parse_patch(ONLY_DELETIONS)
        assert result == []

    def test_empty_patch_returns_empty(self):
        assert parse_patch(EMPTY_PATCH) == []

    def test_whitespace_patch_returns_empty(self):
        assert parse_patch(WHITESPACE_PATCH) == []

    def test_raw_line_preserved(self):
        result = parse_patch(SIMPLE_PATCH)
        for dl in result:
            assert dl.raw.startswith("+"), f"raw line should start with '+': {dl.raw!r}"

    def test_diff_line_is_frozen(self):
        result = parse_patch(SIMPLE_PATCH)
        dl = result[0]
        with pytest.raises(Exception):
            dl.new_lineno = 999  # type: ignore[misc]

    def test_hunk_header_without_count(self):
        """@@ -38 +38 @@ (no count) should still parse."""
        patch = "@@ -38 +38 @@\n+    public void Added() {}\n"
        result = parse_patch(patch)
        assert len(result) == 1
        assert result[0].new_lineno == 38
        assert "public void Added" in result[0].text

    def test_consecutive_additions(self):
        patch = """\
@@ -100,1 +100,5 @@
+    line one
+    line two
+    line three
+    line four
+    line five
"""
        result = parse_patch(patch)
        assert [dl.new_lineno for dl in result] == [100, 101, 102, 103, 104]
