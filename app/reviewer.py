"""
PR Sentry — Pattern-based C# reviewer engine.

Scans ONLY the added lines from a diff hunk and emits grounded findings for:
  • null-handling  — null dereference, missing null checks, null-forgiving (!.)
  • async          — async void, .Result, .Wait(), fire-and-forget
  • SOLID          — SRP / God-class / tight-coupling heuristics

Design rules
────────────
• Every rule is a standalone function that accepts a DiffLine and returns an
  optional Finding.
• Rules MUST be conservative: if there is not enough signal, return None.
• No findings are invented; every finding references the exact raw diff line.
• LLM integration is optional and isolated behind the `LLMReviewer` interface
  in this module — the deterministic path works with zero configuration.
"""

from __future__ import annotations

import re
from abc import ABC, abstractmethod
from typing import List, Optional

from app.diff_parser import DiffLine, parse_patch
from app.models import Category, Finding, Severity

# ============================================================================
# Helper patterns
# ============================================================================

# ── Null-handling ────────────────────────────────────────────────────────────

# foo!.Bar  or  foo!.Bar()  — null-forgiving operator
_NULL_FORGIVING = re.compile(r"[A-Za-z0-9_)\]]\s*!\s*\.")

# var x = SomeMethod()  on one line, then x. on the NEXT line (multi-line
# safe-dereference) — heuristic: we flag the dereference line if the local
# var is assigned without a null check in the SAME hunk.
# Single-line: SomeMethod().Property   or  GetFoo()?.  (the latter is safe)
_UNSAFE_METHOD_DEREF = re.compile(
    r"(?<!\?)\)\s*\.(?!\?)"
)

# var x = localVar.Prop.Prop — multi-level member chain WITHOUT a null guard
# e.g.  customer.Address.City  or  order.Customer.Address
# Must be 2+ dots chained on a lowercase-starting identifier (local var heuristic)
_MEMBER_CHAIN_DEREF = re.compile(
    r"\b[a-z][A-Za-z0-9_]*(?:\.[A-Za-z][A-Za-z0-9_]*){2,}\b"
)

# if (x == null) style checks — presence means the developer IS handling null
_HAS_NULL_CHECK = re.compile(r"\bnull\b", re.IGNORECASE)

# Direct == null / != null guard
_NULL_GUARD = re.compile(r"(==\s*null|!=\s*null|is\s+null|is\s+not\s+null)", re.IGNORECASE)

# ThrowIfNull / ArgumentNullException
_NULL_THROW = re.compile(r"(ThrowIfNull|ArgumentNullException|throw.*null)", re.IGNORECASE)

# ── Async / await ────────────────────────────────────────────────────────────

_ASYNC_VOID = re.compile(r"\basync\s+void\b")
_BLOCKING_RESULT = re.compile(r"\.\s*Result\b")
_BLOCKING_WAIT = re.compile(r"\.\s*Wait\s*\(")
_TASK_RESULT = re.compile(r"\bTask\s*<.*>\s*\.\s*Result\b")

# GetAwaiter().GetResult() — also blocking
_GET_AWAITER_RESULT = re.compile(r"\.GetAwaiter\(\)\s*\.GetResult\(\)")

# await-less async method call heuristic:
#   SomethingAsync(  — an Async-suffixed call without await keyword on the line
_MISSING_AWAIT = re.compile(r"(?<!await\s)(?<!\bawait)\b\w+Async\s*\(")
_HAS_AWAIT = re.compile(r"\bawait\b")

# ── SOLID ────────────────────────────────────────────────────────────────────

# Multiple unrelated responsibilities heuristic:
# A class that has both persistence ("Save", "Load") AND presentation ("Render",
# "Display", "Print", "Format", "Log") names in the SAME hunk.
_DB_VERBS = re.compile(r"\b(Save|Load|Fetch|Query|Insert|Update|Delete|Repository|DbContext|Sql)\b")
_UI_VERBS = re.compile(r"\b(Render|Display|Print|Format|Log|Console|Http|Controller|View|Email|Send)\b")

# God-class heuristic: many public methods in one class definition within a small diff
_PUBLIC_METHOD = re.compile(r"\bpublic\b.*\b(void|Task|string|int|bool|List|IEnumerable)\b.*\(")

# Tight coupling: new ConcreteClass() instead of interface injection
_NEW_CONCRETE = re.compile(
    r"\bnew\s+[A-Z][A-Za-z0-9]+\s*\(",   # new Foo(  — PascalCase concrete type
)
_INTERFACE_INJECTION = re.compile(r"\bI[A-Z][A-Za-z0-9]+\b")  # IFoo style interface

# ============================================================================
# Individual rule functions
# ============================================================================


def _check_null_forgiving(line: DiffLine) -> Optional[Finding]:
    """Flag ! null-forgiving dereferences (foo!.Bar)."""
    if _NULL_FORGIVING.search(line.text):
        return Finding(
            file="",
            line=line.new_lineno,
            category=Category.NULL_HANDLING,
            severity=Severity.WARNING,
            message=(
                "Null-forgiving operator (`!.`) suppresses the nullable warning. "
                "Ensure this value is provably non-null, or use null-conditional `?.` instead."
            ),
            hunk_ref=line.raw,
        )
    return None


def _check_unsafe_method_deref(line: DiffLine) -> Optional[Finding]:
    """Flag immediate dereference of a method return value without null-check,
    or a multi-level member chain on a local variable (e.g. customer.Address.City)."""
    # If the same line has an explicit null guard it's fine
    if _NULL_GUARD.search(line.text) or _NULL_THROW.search(line.text):
        return None

    # Case 1: immediate method-return dereference — SomeThing().Property
    if _UNSAFE_METHOD_DEREF.search(line.text):
        return Finding(
            file="",
            line=line.new_lineno,
            category=Category.NULL_HANDLING,
            severity=Severity.WARNING,
            message=(
                "Method return value is dereferenced immediately (`).`) without a null check. "
                "Consider null-conditional `?.`, a null guard, or a `ThrowIfNull` call."
            ),
            hunk_ref=line.raw,
        )

    # Case 2: multi-level member chain on a local variable — obj.Prop.Prop
    # (two or more dot-accesses in sequence without safe navigation)
    if _MEMBER_CHAIN_DEREF.search(line.text):
        # Skip lines that are safe-navigated (obj?.Prop?.Prop)
        if "?." not in line.text:
            return Finding(
                file="",
                line=line.new_lineno,
                category=Category.NULL_HANDLING,
                severity=Severity.WARNING,
                message=(
                    "Multi-level member access chain without null-conditional operators. "
                    "If any intermediate property can be null, this will throw a "
                    "`NullReferenceException`. Consider using `?.` or adding null guards."
                ),
                hunk_ref=line.raw,
            )
    return None


def _check_async_void(line: DiffLine) -> Optional[Finding]:
    """Flag async void method declarations."""
    if _ASYNC_VOID.search(line.text):
        return Finding(
            file="",
            line=line.new_lineno,
            category=Category.ASYNC,
            severity=Severity.ERROR,
            message=(
                "`async void` should almost never be used except for top-level event handlers. "
                "Change the return type to `async Task` so exceptions can be observed."
            ),
            hunk_ref=line.raw,
        )
    return None


def _check_blocking_result(line: DiffLine) -> Optional[Finding]:
    """Flag .Result on a Task (synchronous blocking)."""
    if _BLOCKING_RESULT.search(line.text) and not _NULL_GUARD.search(line.text):
        # Avoid false positives on things like result.Count or var result =
        # Check there's an async-looking expression before .Result
        if re.search(r"(Task|Async|\bawait\b)", line.text, re.IGNORECASE) or \
                re.search(r"\w+\s*\.\s*Result\b", line.text):
            # Make sure it's not a variable named 'result' used naturally
            if re.search(r"(Task<|\.Result\b)", line.text):
                return Finding(
                    file="",
                    line=line.new_lineno,
                    category=Category.ASYNC,
                    severity=Severity.ERROR,
                    message=(
                        "`.Result` blocks the calling thread synchronously and can cause "
                        "deadlocks in UI/ASP.NET contexts. Use `await` instead."
                    ),
                    hunk_ref=line.raw,
                )
    return None


def _check_blocking_wait(line: DiffLine) -> Optional[Finding]:
    """Flag .Wait() on a Task (synchronous blocking)."""
    if _BLOCKING_WAIT.search(line.text):
        return Finding(
            file="",
            line=line.new_lineno,
            category=Category.ASYNC,
            severity=Severity.ERROR,
            message=(
                "`.Wait()` blocks the calling thread synchronously and can cause "
                "deadlocks. Use `await` instead."
            ),
            hunk_ref=line.raw,
        )
    return None


def _check_get_awaiter_result(line: DiffLine) -> Optional[Finding]:
    """Flag .GetAwaiter().GetResult() — another blocking anti-pattern."""
    if _GET_AWAITER_RESULT.search(line.text):
        return Finding(
            file="",
            line=line.new_lineno,
            category=Category.ASYNC,
            severity=Severity.WARNING,
            message=(
                "`.GetAwaiter().GetResult()` is a blocking synchronous call that can cause "
                "deadlocks. Prefer `await` or restructure the call stack to be async."
            ),
            hunk_ref=line.raw,
        )
    return None


def _check_missing_await(line: DiffLine) -> Optional[Finding]:
    """Heuristic: Async-suffixed method called without await on the same line."""
    if _HAS_AWAIT.search(line.text):
        return None  # Has await — fine
    if not _MISSING_AWAIT.search(line.text):
        return None
    # Skip assignment contexts where the Task is stored, not fire-and-forgot
    if re.search(r"(var|Task|=)\s+\w+\s*=", line.text):
        return None
    # Must look like a statement call (ends with ; or is the whole expression)
    if not re.search(r"\w+Async\s*\(.*\)\s*;", line.text):
        return None
    return Finding(
        file="",
        line=line.new_lineno,
        category=Category.ASYNC,
        severity=Severity.WARNING,
        message=(
            "An `Async`-suffixed method is called without `await`. "
            "If this is intentional (fire-and-forget), suppress this warning explicitly. "
            "Otherwise, add `await` to observe exceptions and ensure correct execution order."
        ),
        hunk_ref=line.raw,
    )


# ── SOLID rules ──────────────────────────────────────────────────────────────

def _check_tight_coupling(line: DiffLine, all_lines: List[DiffLine]) -> Optional[Finding]:
    """
    Flag `new ConcreteType()` when no interface-typed parameter/field is visible
    in the same diff — heuristic for DIP violation.
    """
    if not _NEW_CONCRETE.search(line.text):
        return None
    # If the hunk also contains interface-typed injection it's likely fine
    hunk_text = "\n".join(dl.text for dl in all_lines)
    if _INTERFACE_INJECTION.search(hunk_text):
        return None
    # Skip well-known value types / collections / exceptions
    skip = re.compile(
        r"\bnew\s+(List|Dictionary|HashSet|Queue|Stack|Exception|StringBuilder"
        r"|DateTime|Guid|CancellationToken|HttpClient)\b",
        re.IGNORECASE,
    )
    if skip.search(line.text):
        return None
    return Finding(
        file="",
        line=line.new_lineno,
        category=Category.SOLID,
        severity=Severity.INFO,
        message=(
            "Concrete type instantiated with `new` without an abstraction (interface/abstract class) "
            "visible in this diff. Consider injecting an interface to reduce coupling (DIP)."
        ),
        hunk_ref=line.raw,
    )


def _check_srp_mixed_concerns(all_lines: List[DiffLine]) -> List[Finding]:
    """
    Heuristic: a class/method diff that contains BOTH persistence verbs and
    UI/presentation verbs likely violates SRP.
    Returns at most one finding anchored to the first added line.
    """
    if not all_lines:
        return []

    hunk_text = "\n".join(dl.text for dl in all_lines)
    has_db = _DB_VERBS.search(hunk_text)
    has_ui = _UI_VERBS.search(hunk_text)

    if has_db and has_ui:
        first_line = all_lines[0]
        return [
            Finding(
                file="",
                line=first_line.new_lineno,
                category=Category.SOLID,
                severity=Severity.INFO,
                message=(
                    f"This diff contains both data-access concerns ({has_db.group()}) and "
                    f"presentation/cross-cutting concerns ({has_ui.group()}) in what appears "
                    "to be the same class. Consider splitting responsibilities (SRP)."
                ),
                hunk_ref=first_line.raw,
            )
        ]
    return []


def _check_god_class(all_lines: List[DiffLine]) -> List[Finding]:
    """
    Heuristic: if a small diff adds ≥ 5 distinct public methods in one block,
    flag it as a potential God-class growth.
    """
    if not all_lines:
        return []

    public_method_lines = [
        dl for dl in all_lines if _PUBLIC_METHOD.search(dl.text)
    ]
    if len(public_method_lines) >= 5:
        first = public_method_lines[0]
        return [
            Finding(
                file="",
                line=first.new_lineno,
                category=Category.SOLID,
                severity=Severity.INFO,
                message=(
                    f"This diff adds {len(public_method_lines)} public methods in a single block. "
                    "This may indicate a God-class or a class with too many responsibilities. "
                    "Consider decomposing into smaller, focused classes (SRP)."
                ),
                hunk_ref=first.raw,
            )
        ]
    return []


# ============================================================================
# LLM Interface (optional, isolated)
# ============================================================================

class LLMReviewer(ABC):
    """
    Abstract interface for optional LLM-based review enrichment.

    Implementations receive ONLY the relevant diff hunk text and must
    return a list of Finding objects (with file/line populated).
    The deterministic reviewer always runs first; LLM findings are merged.
    """

    @abstractmethod
    def review_hunk(self, file: str, patch: str) -> List[Finding]:
        """
        Review a single diff hunk and return grounded findings.

        Parameters
        ----------
        file  : Repository-relative file path.
        patch : Raw unified-diff patch string (hunk only).

        Returns
        -------
        List[Finding]  — must have correct file/line values populated.
        """
        ...


class NoOpLLMReviewer(LLMReviewer):
    """Default: LLM disabled, returns no additional findings."""

    def review_hunk(self, file: str, patch: str) -> List[Finding]:
        return []


# ============================================================================
# Main Reviewer Engine
# ============================================================================

class ReviewerEngine:
    """
    Orchestrates all rule checks against the diff lines of a single file.

    Usage
    -----
    engine = ReviewerEngine()
    findings = engine.review(file="src/Foo.cs", patch=patch_string)
    """

    def __init__(self, llm: Optional[LLMReviewer] = None) -> None:
        self._llm = llm or NoOpLLMReviewer()

    def review(self, file: str, patch: str) -> List[Finding]:
        """
        Run all detectors against the added lines in *patch* and return
        a deduplicated list of findings with the correct file path set.

        Only C# files are reviewed; others are skipped silently.
        Binary/deleted/non-patch files return [].
        """
        if not self._is_reviewable(file, patch):
            return []

        added_lines = parse_patch(patch)
        if not added_lines:
            return []

        findings: List[Finding] = []

        # ── Per-line rules ─────────────────────────────────────────────
        for dl in added_lines:
            for rule in (
                _check_null_forgiving,
                _check_unsafe_method_deref,
                _check_async_void,
                _check_blocking_result,
                _check_blocking_wait,
                _check_get_awaiter_result,
                _check_missing_await,
            ):
                f = rule(dl)
                if f:
                    findings.append(f)

            # Tight-coupling rule needs the full added lines for context
            f = _check_tight_coupling(dl, added_lines)
            if f:
                findings.append(f)

        # ── Hunk-level rules ───────────────────────────────────────────
        findings.extend(_check_srp_mixed_concerns(added_lines))
        findings.extend(_check_god_class(added_lines))

        # ── LLM enrichment (optional) ──────────────────────────────────
        try:
            llm_findings = self._llm.review_hunk(file, patch)
            findings.extend(llm_findings)
        except Exception:
            pass  # LLM failure must never crash the pipeline

        # ── Populate file path + deduplicate ───────────────────────────
        seen: set[str] = set()
        result: List[Finding] = []
        for f in findings:
            f = f.model_copy(update={"file": file})
            key = f.identity_key()
            if key not in seen:
                seen.add(key)
                result.append(f)

        return result

    # ------------------------------------------------------------------

    @staticmethod
    def _is_reviewable(file: str, patch: str) -> bool:
        """Return True only for C# files with a non-empty patch."""
        if not patch or not patch.strip():
            return False
        if not file.endswith(".cs"):
            return False
        # Skip generated files
        generated_markers = (
            ".g.cs", ".designer.cs", ".generated.cs",
            "AssemblyInfo.cs", "GlobalUsings.cs",
        )
        lower = file.lower()
        for marker in generated_markers:
            if lower.endswith(marker.lower()):
                return False
        return True
