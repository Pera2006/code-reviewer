"""
Tests for app/duplicate_checker.py

Verifies that:
  • Known duplicates are filtered out
  • New findings are passed through
  • A second run with the same diff produces zero new comments
  • Category extraction from comment bodies works correctly
  • Edge cases: empty lists, no matching comments
"""

import pytest
from app.duplicate_checker import filter_duplicates, _extract_category
from app.models import Category, Finding, GitHubComment, Severity


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _finding(file: str, line: int, category: Category, msg: str = "test") -> Finding:
    return Finding(
        file=file,
        line=line,
        category=category,
        severity=Severity.WARNING,
        message=msg,
        hunk_ref="+    some code",
    )


def _comment(path: str, line: int, category: str) -> GitHubComment:
    body = f"🟡 **[{category}]** Some previously posted message."
    return GitHubComment(path=path, line=line, body=body)


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

class TestExtractCategory:
    def test_null_handling(self):
        body = "🔴 **[null-handling]** Possible null dereference."
        assert _extract_category(body) == "null-handling"

    def test_async(self):
        body = "🔴 **[async]** async void should be async Task."
        assert _extract_category(body) == "async"

    def test_solid(self):
        body = "🔵 **[SOLID]** Mixed responsibilities detected."
        assert _extract_category(body) == "solid"

    def test_no_category_returns_empty(self):
        assert _extract_category("No bracket tag here") == ""


class TestFilterDuplicates:

    def test_no_existing_comments_passes_all(self):
        findings = [
            _finding("src/Foo.cs", 10, Category.NULL_HANDLING),
            _finding("src/Foo.cs", 20, Category.ASYNC),
        ]
        result = filter_duplicates(findings, [])
        assert result == findings

    def test_exact_duplicate_filtered(self):
        finding = _finding("src/Foo.cs", 42, Category.ASYNC)
        existing = [_comment("src/Foo.cs", 42, "async")]
        result = filter_duplicates([finding], existing)
        assert result == []

    def test_different_line_passes_through(self):
        finding = _finding("src/Foo.cs", 99, Category.ASYNC)
        existing = [_comment("src/Foo.cs", 42, "async")]
        result = filter_duplicates([finding], existing)
        assert len(result) == 1

    def test_different_file_passes_through(self):
        finding = _finding("src/Bar.cs", 42, Category.ASYNC)
        existing = [_comment("src/Foo.cs", 42, "async")]
        result = filter_duplicates([finding], existing)
        assert len(result) == 1

    def test_different_category_passes_through(self):
        finding = _finding("src/Foo.cs", 42, Category.NULL_HANDLING)
        existing = [_comment("src/Foo.cs", 42, "async")]
        result = filter_duplicates([finding], existing)
        assert len(result) == 1

    def test_mixed_new_and_duplicate(self):
        findings = [
            _finding("src/Foo.cs", 10, Category.NULL_HANDLING),   # new
            _finding("src/Foo.cs", 20, Category.ASYNC),           # duplicate
            _finding("src/Bar.cs", 5, Category.SOLID),            # new
        ]
        existing = [_comment("src/Foo.cs", 20, "async")]
        result = filter_duplicates(findings, existing)
        assert len(result) == 2
        lines = [f.line for f in result]
        assert 10 in lines
        assert 5 in lines
        assert 20 not in lines

    def test_second_run_produces_zero_new(self):
        """
        Simulate re-running on the same diff. All findings should be
        filtered because they were already posted in the first run.
        """
        findings = [
            _finding("src/Foo.cs", 10, Category.NULL_HANDLING),
            _finding("src/Foo.cs", 20, Category.ASYNC),
            _finding("src/Bar.cs", 5, Category.SOLID),
        ]
        # Simulate what GitHub would have stored after the first run
        existing = [
            _comment("src/Foo.cs", 10, "null-handling"),
            _comment("src/Foo.cs", 20, "async"),
            _comment("src/Bar.cs", 5, "SOLID"),
        ]
        result = filter_duplicates(findings, existing)
        assert result == [], f"Expected empty list on second run, got: {result}"

    def test_empty_findings_returns_empty(self):
        existing = [_comment("src/Foo.cs", 42, "async")]
        result = filter_duplicates([], existing)
        assert result == []

    def test_no_existing_no_findings_both_empty(self):
        result = filter_duplicates([], [])
        assert result == []
