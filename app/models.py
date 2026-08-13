"""
PR Sentry — Pydantic models for requests, findings, and review payloads.
"""

from __future__ import annotations

from enum import Enum
from typing import List, Optional

from pydantic import BaseModel, Field


# ---------------------------------------------------------------------------
# Enumerations
# ---------------------------------------------------------------------------

class Severity(str, Enum):
    ERROR = "error"
    WARNING = "warning"
    INFO = "info"


class Category(str, Enum):
    NULL_HANDLING = "null-handling"
    ASYNC = "async"
    SOLID = "SOLID"


# ---------------------------------------------------------------------------
# Reviewer I/O
# ---------------------------------------------------------------------------

class ReviewRequest(BaseModel):
    """Payload sent to POST /review."""
    file: str = Field(..., description="Relative file path in the repository.")
    patch: str = Field(..., description="Unified diff patch for this file.")


class Finding(BaseModel):
    """A single grounded code-review finding anchored to a diff line."""
    file: str
    line: int = Field(..., description="Absolute new-file line number.")
    category: Category
    severity: Severity
    message: str
    hunk_ref: str = Field(..., description="The raw diff line that triggered the finding.")

    def identity_key(self) -> str:
        """Stable key used for duplicate-comment detection (always lowercase)."""
        return f"{self.file}:{self.line}:{self.category.value.lower()}"


class ReviewResponse(BaseModel):
    """Response from POST /review."""
    findings: List[Finding] = []


# ---------------------------------------------------------------------------
# GitHub Action helpers
# ---------------------------------------------------------------------------

class PRFile(BaseModel):
    """Represents one file entry returned by GitHub's pull-files API."""
    filename: str
    status: str                         # added | modified | removed | renamed
    patch: Optional[str] = None         # may be absent for binary / large files
    sha: str = ""


class GitHubComment(BaseModel):
    """Existing inline review comment fetched from GitHub."""
    path: str
    line: Optional[int] = None
    body: str


class ReviewCommentPayload(BaseModel):
    """Single comment entry for GitHub's Create Review endpoint."""
    path: str
    line: int
    side: str = "RIGHT"
    body: str


class CreateReviewPayload(BaseModel):
    """Payload for POST /repos/{owner}/{repo}/pulls/{number}/reviews."""
    commit_id: str
    body: str
    event: str = "COMMENT"
    comments: List[ReviewCommentPayload] = []
