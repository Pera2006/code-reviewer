"""
PR Sentry — Duplicate comment checker.

Before posting new findings, we compare them against EVERY existing inline
review comment on the PR. A finding is a duplicate if ALL of the following
match an existing comment:

  • file path (PRFile.filename == GitHubComment.path)
  • line number
  • category  (present in the comment body, e.g. "[null-handling]")

This guarantees that re-running on an identical diff produces zero new comments.
"""

from __future__ import annotations

import re
from typing import List

from app.models import Finding, GitHubComment


# Category tag as written into the comment body
_CATEGORY_RE = re.compile(r"\[(?P<cat>[a-zA-Z\-]+)\]")


def _extract_category(body: str) -> str:
    """Extract the first [category] tag from a GitHub comment body."""
    m = _CATEGORY_RE.search(body)
    return m.group("cat").lower() if m else ""


def _comment_key(comment: GitHubComment) -> str:
    """Build a stable key from an existing GitHub comment."""
    cat = _extract_category(comment.body)
    return f"{comment.path}:{comment.line}:{cat}"


def filter_duplicates(
    new_findings: List[Finding],
    existing_comments: List[GitHubComment],
) -> List[Finding]:
    """
    Return only those findings that have NO matching existing comment.

    Parameters
    ----------
    new_findings       : Findings produced by the reviewer engine this run.
    existing_comments  : All existing inline review comments fetched from GitHub.

    Returns
    -------
    List[Finding] — subset of new_findings that should be posted.
    """
    existing_keys = {_comment_key(c) for c in existing_comments}

    fresh: List[Finding] = []
    for f in new_findings:
        key = f.identity_key()
        if key not in existing_keys:
            fresh.append(f)

    return fresh
