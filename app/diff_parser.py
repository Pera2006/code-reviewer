"""
PR Sentry — Unified-diff parser.

Converts a raw GitHub patch string into a list of (new_file_line, line_text)
tuples for every *added* (+) line, so the reviewer always anchors findings to
the correct new-file line number.

Hunk header format:
    @@ -old_start,old_count +new_start,new_count @@ [optional context]
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import List, Optional, Tuple


# ---------------------------------------------------------------------------
# Data structures
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class DiffLine:
    """One line extracted from a unified diff patch."""
    new_lineno: int          # Absolute line number in the new file
    text: str                # Full line content (without the leading +/-/ )
    raw: str                 # Original raw line from the patch (with +/-/ prefix)


@dataclass
class Hunk:
    """One @@ ... @@ block from the patch."""
    new_start: int
    new_count: int
    lines: List[DiffLine]


# ---------------------------------------------------------------------------
# Regex helpers
# ---------------------------------------------------------------------------

HUNK_HEADER_RE = re.compile(
    r"^@@ -(?P<old_start>\d+)(?:,(?P<old_count>\d+))? "
    r"\+(?P<new_start>\d+)(?:,(?P<new_count>\d+))? @@"
)


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def parse_patch(patch: str) -> List[DiffLine]:
    """
    Parse a GitHub unified-diff patch string and return every *added* line
    with its correct absolute new-file line number.

    Only '+' lines are returned — context (' ') and removed ('-') lines are
    walked for offset accounting but not included in the output.

    Parameters
    ----------
    patch:
        The raw ``patch`` string from GitHub's Pull-Files API.

    Returns
    -------
    List[DiffLine]
        Added lines, each tagged with the absolute new-file line number.
    """
    if not patch or not patch.strip():
        return []

    added_lines: List[DiffLine] = []

    new_lineno = 0        # running absolute line counter (new file)
    in_hunk = False

    for raw_line in patch.splitlines():
        # ── Hunk header ──────────────────────────────────────────────────
        m = HUNK_HEADER_RE.match(raw_line)
        if m:
            new_lineno = int(m.group("new_start"))
            in_hunk = True
            continue

        if not in_hunk:
            continue

        # ── Added line (+) ───────────────────────────────────────────────
        if raw_line.startswith("+"):
            text = raw_line[1:]   # strip the leading '+'
            added_lines.append(
                DiffLine(
                    new_lineno=new_lineno,
                    text=text,
                    raw=raw_line,
                )
            )
            new_lineno += 1

        # ── Removed line (-) ─────────────────────────────────────────────
        elif raw_line.startswith("-"):
            # Removed lines do NOT advance the new-file counter
            pass

        # ── Context line (space or empty) ─────────────────────────────────
        else:
            new_lineno += 1

    return added_lines


def parse_patch_with_context(patch: str) -> List[Tuple[int, str, str]]:
    """
    Same as parse_patch but returns ALL lines (context + added + removed)
    as (new_lineno_or_None, prefix, text) for debugging / LLM enrichment.

    new_lineno is None for removed lines.
    """
    if not patch or not patch.strip():
        return []

    result: List[Tuple[Optional[int], str, str]] = []

    new_lineno = 0
    in_hunk = False

    for raw_line in patch.splitlines():
        m = HUNK_HEADER_RE.match(raw_line)
        if m:
            new_lineno = int(m.group("new_start"))
            in_hunk = True
            result.append((None, "@@", raw_line))
            continue

        if not in_hunk:
            continue

        if raw_line.startswith("+"):
            result.append((new_lineno, "+", raw_line[1:]))
            new_lineno += 1
        elif raw_line.startswith("-"):
            result.append((None, "-", raw_line[1:]))
        else:
            result.append((new_lineno, " ", raw_line[1:] if raw_line else ""))
            new_lineno += 1

    return result


def extract_added_lines_text(patch: str) -> str:
    """
    Return all added-line texts joined by newlines — useful for feeding
    a compact representation to the LLM layer.
    """
    return "\n".join(dl.text for dl in parse_patch(patch))
