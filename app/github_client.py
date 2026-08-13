"""
PR Sentry — GitHub REST API client.

Wraps every GitHub API call needed by the workflow:
  • Fetch PR metadata (head commit SHA)
  • Fetch changed files + patches
  • Fetch existing review comments (for dedup)
  • Post a single review with all inline comments
"""

from __future__ import annotations

import logging
import os
from typing import List, Optional

import httpx

from app.models import (
    CreateReviewPayload,
    GitHubComment,
    PRFile,
    ReviewCommentPayload,
)

logger = logging.getLogger(__name__)

# GitHub API base URL — override for GitHub Enterprise
GITHUB_API_BASE = os.getenv("GITHUB_API_URL", "https://api.github.com")


class GitHubAPIError(Exception):
    """Raised when a GitHub API call returns a non-2xx status."""

    def __init__(self, status: int, message: str) -> None:
        self.status = status
        super().__init__(f"GitHub API error {status}: {message}")


class GitHubClient:
    """
    Thin httpx-based client for GitHub REST API v3.

    Parameters
    ----------
    token : str
        GitHub token (GITHUB_TOKEN from Actions secrets or a PAT).
        Read from ``GITHUB_TOKEN`` env var if not supplied explicitly.
    repo  : str
        ``owner/repo`` string.
    timeout : float
        HTTP timeout in seconds.
    """

    def __init__(
        self,
        token: Optional[str] = None,
        repo: Optional[str] = None,
        timeout: float = 30.0,
    ) -> None:
        self._token = token or os.environ["GITHUB_TOKEN"]
        self._repo = repo or os.environ["GITHUB_REPOSITORY"]
        self._base = GITHUB_API_BASE.rstrip("/")
        self._timeout = timeout

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _headers(self) -> dict:
        return {
            "Authorization": f"Bearer {self._token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        }

    def _get(self, path: str, params: Optional[dict] = None) -> dict | list:
        url = f"{self._base}{path}"
        with httpx.Client(timeout=self._timeout) as client:
            resp = client.get(url, headers=self._headers(), params=params)
        if not resp.is_success:
            raise GitHubAPIError(resp.status_code, resp.text)
        return resp.json()

    def _post(self, path: str, payload: dict) -> dict:
        url = f"{self._base}{path}"
        with httpx.Client(timeout=self._timeout) as client:
            resp = client.post(url, headers=self._headers(), json=payload)
        if not resp.is_success:
            raise GitHubAPIError(resp.status_code, resp.text)
        return resp.json()

    # ------------------------------------------------------------------
    # Public API methods
    # ------------------------------------------------------------------

    def get_pr_head_sha(self, pr_number: int) -> str:
        """Return the head commit SHA of a pull request."""
        data = self._get(f"/repos/{self._repo}/pulls/{pr_number}")
        return data["head"]["sha"]  # type: ignore[index]

    def get_pr_files(self, pr_number: int) -> List[PRFile]:
        """
        Fetch the list of files changed in a pull request.

        Paginates automatically (GitHub returns max 30 per page by default).
        Returns a list of :class:`PRFile` objects.
        """
        files: List[PRFile] = []
        page = 1
        while True:
            data = self._get(
                f"/repos/{self._repo}/pulls/{pr_number}/files",
                params={"per_page": 100, "page": page},
            )
            if not isinstance(data, list) or not data:
                break
            for entry in data:
                files.append(
                    PRFile(
                        filename=entry.get("filename", ""),
                        status=entry.get("status", ""),
                        patch=entry.get("patch"),
                        sha=entry.get("sha", ""),
                    )
                )
            if len(data) < 100:
                break
            page += 1

        return files

    def get_existing_review_comments(self, pr_number: int) -> List[GitHubComment]:
        """
        Fetch all existing inline review comments on a PR.

        Used by the duplicate-checker to avoid reposting identical findings.
        """
        comments: List[GitHubComment] = []
        page = 1
        while True:
            data = self._get(
                f"/repos/{self._repo}/pulls/{pr_number}/comments",
                params={"per_page": 100, "page": page},
            )
            if not isinstance(data, list) or not data:
                break
            for entry in data:
                comments.append(
                    GitHubComment(
                        path=entry.get("path", ""),
                        line=entry.get("line") or entry.get("original_line"),
                        body=entry.get("body", ""),
                    )
                )
            if len(data) < 100:
                break
            page += 1
        return comments

    def post_review(
        self,
        pr_number: int,
        commit_sha: str,
        comments: List[ReviewCommentPayload],
        summary: str,
    ) -> dict:
        """
        Post a single GitHub review containing all inline comments.

        Uses ``event: COMMENT`` — never APPROVE or REQUEST_CHANGES.

        Parameters
        ----------
        pr_number  : Pull request number.
        commit_sha : The head commit SHA (required by GitHub).
        comments   : List of inline comment payloads.
        summary    : Overall body for the review (shown at the top).

        Returns
        -------
        The raw JSON response from GitHub.
        """
        if not comments:
            logger.info("No comments to post — skipping review creation.")
            return {}

        payload = CreateReviewPayload(
            commit_id=commit_sha,
            body=summary,
            event="COMMENT",
            comments=comments,
        )

        logger.info(
            "Posting review on PR #%d with %d inline comment(s).",
            pr_number,
            len(comments),
        )

        return self._post(
            f"/repos/{self._repo}/pulls/{pr_number}/reviews",
            payload.model_dump(),
        )
