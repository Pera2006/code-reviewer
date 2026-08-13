"""
PR Sentry — GitHub Actions entrypoint.

This script is executed directly by the GitHub Actions workflow.
It does NOT require the FastAPI server to be running; it calls the
ReviewerEngine in-process for maximum simplicity and speed.

Environment variables (all injected by GitHub Actions):
  GITHUB_TOKEN       — GitHub token (read-only for PRs, write for reviews)
  GITHUB_REPOSITORY  — owner/repo  (e.g. "acme/backend")
  PR_NUMBER          — Pull request number (passed by the workflow step)

Exit codes:
  0 — success (even if no findings)
  1 — unrecoverable error (GitHub API failure, etc.)
"""

from __future__ import annotations

import json
import logging
import os
import sys

from app.duplicate_checker import filter_duplicates
from app.github_client import GitHubClient, GitHubAPIError
from app.models import ReviewCommentPayload
from app.reviewer import ReviewerEngine

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-8s  %(message)s",
)
logger = logging.getLogger("pr_sentry.action")


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def build_comment_body(finding) -> str:
    """Format a finding as a GitHub Markdown comment body."""
    severity_icon = {"error": "🔴", "warning": "🟡", "info": "🔵"}.get(
        finding.severity.value, "⚪"
    )
    return (
        f"{severity_icon} **[{finding.category.value}]** {finding.message}\n\n"
        f"<details><summary>Diff context</summary>\n\n"
        f"```diff\n{finding.hunk_ref}\n```\n\n"
        f"</details>"
    )


def build_summary(findings) -> str:
    """Build the top-level review body."""
    if not findings:
        return "✅ **PR Sentry** found no issues in the changed C# code."

    cats: dict[str, int] = {}
    files: set[str] = set()
    for f in findings:
        cats[f.category.value] = cats.get(f.category.value, 0) + 1
        files.add(f.file)

    cat_summary = ", ".join(f"{v} {k}" for k, v in cats.items())
    return (
        f"🔍 **PR Sentry** found **{len(findings)} item(s)** "
        f"across **{len(files)} file(s)**\n"
        f"({cat_summary}).\n\n"
        f"*Only changed diff hunks were analysed. "
        f"See inline comments for details.*"
    )


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main() -> int:
    pr_number_str = os.getenv("PR_NUMBER", "")
    if not pr_number_str:
        logger.error("PR_NUMBER environment variable is not set.")
        return 1

    try:
        pr_number = int(pr_number_str)
    except ValueError:
        logger.error("PR_NUMBER is not a valid integer: %s", pr_number_str)
        return 1

    try:
        client = GitHubClient()
    except KeyError as e:
        logger.error("Missing required environment variable: %s", e)
        return 1

    engine = ReviewerEngine()

    # ── 1. Fetch PR head commit SHA ────────────────────────────────────────
    logger.info("Fetching PR #%d metadata …", pr_number)
    try:
        commit_sha = client.get_pr_head_sha(pr_number)
    except GitHubAPIError as e:
        logger.error("Failed to fetch PR metadata: %s", e)
        return 1

    logger.info("Head commit: %s", commit_sha)

    # ── 2. Fetch changed files ─────────────────────────────────────────────
    logger.info("Fetching changed files …")
    try:
        pr_files = client.get_pr_files(pr_number)
    except GitHubAPIError as e:
        logger.error("Failed to fetch PR files: %s", e)
        return 1

    logger.info("Found %d changed file(s).", len(pr_files))

    # ── 3. Review each hunk ────────────────────────────────────────────────
    all_findings = []
    for pr_file in pr_files:
        # Skip deleted files and files without a patch
        if pr_file.status == "removed":
            logger.info("Skipping deleted file: %s", pr_file.filename)
            continue
        if not pr_file.patch:
            logger.info("Skipping file without patch: %s", pr_file.filename)
            continue

        logger.info("Reviewing: %s", pr_file.filename)
        findings = engine.review(file=pr_file.filename, patch=pr_file.patch)
        logger.info("  → %d finding(s)", len(findings))
        all_findings.extend(findings)

    logger.info("Total findings before dedup: %d", len(all_findings))

    # ── 4. Fetch existing comments (dedup) ────────────────────────────────
    logger.info("Fetching existing review comments …")
    try:
        existing = client.get_existing_review_comments(pr_number)
    except GitHubAPIError as e:
        logger.warning("Could not fetch existing comments (dedup skipped): %s", e)
        existing = []

    logger.info("Existing comments: %d", len(existing))

    # ── 5. Filter duplicates ──────────────────────────────────────────────
    fresh_findings = filter_duplicates(all_findings, existing)
    logger.info(
        "After dedup: %d new finding(s) to post.", len(fresh_findings)
    )

    # ── 6. Build review payload ───────────────────────────────────────────
    if not fresh_findings:
        if not all_findings:
            logger.info("No findings detected. PR looks clean for the checked categories.")
        else:
            logger.info("All findings are already posted as comments. Nothing new to add.")
        # Still post an overall review summary if this is the first run
        if not existing and not all_findings:
            logger.info("Posting empty-findings review …")
            try:
                client.post_review(
                    pr_number=pr_number,
                    commit_sha=commit_sha,
                    comments=[],
                    summary=build_summary([]),
                )
            except GitHubAPIError as e:
                logger.error("Failed to post review: %s", e)
                return 1
        return 0

    comments = [
        ReviewCommentPayload(
            path=f.file,
            line=f.line,
            side="RIGHT",
            body=build_comment_body(f),
        )
        for f in fresh_findings
    ]

    summary = build_summary(fresh_findings)

    # ── 7. Post the review ────────────────────────────────────────────────
    logger.info("Posting review with %d inline comment(s) …", len(comments))
    try:
        result = client.post_review(
            pr_number=pr_number,
            commit_sha=commit_sha,
            comments=comments,
            summary=summary,
        )
        review_id = result.get("id", "unknown")
        review_url = result.get("html_url", "")
        logger.info("Review posted successfully. id=%s  url=%s", review_id, review_url)
    except GitHubAPIError as e:
        logger.error("Failed to post review: %s", e)
        return 1

    # ── 8. Print machine-readable summary ────────────────────────────────
    print(json.dumps({"posted": len(comments), "review_id": review_id}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
