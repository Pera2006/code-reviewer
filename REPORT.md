# REPORT — PR Sentry

**Hackathon project — 3-hour build**  
Automated GitHub Pull Request reviewer for C# code.

---

## 1. What We Built

**PR Sentry** is a fully automated, pattern-based C# code reviewer that integrates
directly into the GitHub pull-request workflow via **GitHub Actions**.

On every PR open or push event:

1. The workflow fetches the changed files' unified-diff patches from the GitHub API.
2. A Python-based reviewer engine scans **only the added lines** in each diff hunk.
3. Findings are categorised as `null-handling`, `async`, or `SOLID`.
4. Existing inline comments are fetched and used to filter duplicate findings.
5. A single GitHub Review is posted, containing **inline comments** anchored to the
   exact new-file line numbers of the violations.

The project also ships as a **FastAPI REST service** for local testing, CI integration,
and future extensibility, and is fully containerised with **Docker**.

---

## 2. Architecture

```
┌─────────────────────────────────────────────────────────────────────┐
│ GitHub Actions  (pr-sentry.yml)                                     │
│                                                                     │
│  python -m scripts.run_review                                       │
│        │                                                            │
│        ├─ GitHubClient.get_pr_files()   ← GitHub REST API          │
│        │         returns: PRFile(filename, status, patch)           │
│        │                                                            │
│        ├─ diff_parser.parse_patch()                                 │
│        │         returns: List[DiffLine(new_lineno, text, raw)]     │
│        │                                                            │
│        ├─ ReviewerEngine.review()                                   │
│        │         returns: List[Finding]                             │
│        │                                                            │
│        ├─ GitHubClient.get_existing_review_comments()               │
│        │                                                            │
│        ├─ duplicate_checker.filter_duplicates()                     │
│        │                                                            │
│        └─ GitHubClient.post_review()   → GitHub REST API           │
│                                                                     │
│ FastAPI (app/main.py)  ← POST /review  (same ReviewerEngine)       │
└─────────────────────────────────────────────────────────────────────┘
```

**Key design principle:** The `ReviewerEngine` is the single source of truth.
Both the GitHub Actions entrypoint (`scripts/run_review.py`) and the FastAPI
service (`app/main.py`) call the same engine, ensuring no logic duplication.

---

## 3. Detection Logic

### 3.1 Null-Handling Rules

| Rule | Pattern | Severity |
|------|---------|---------|
| Null-forgiving operator | `\w+!\.` | warning |
| Unsafe method dereference | `\)\.` without null guard on same line | warning |

**Conservative approach:** A null guard (`== null`, `!= null`, `is null`, `ThrowIfNull`,
`ArgumentNullException`) on the same line suppresses the unsafe-dereference finding.
This prevents false positives on patterns like `var x = GetFoo() ?? throw new ...`.

### 3.2 Async Rules

| Rule | Pattern | Severity |
|------|---------|---------|
| async void | `\basync\s+void\b` | error |
| Blocking `.Result` | `\.Result\b` on Task-returning call | error |
| Blocking `.Wait()` | `\.Wait\(` | error |
| `.GetAwaiter().GetResult()` | `GetAwaiter\(\)\.GetResult\(\)` | warning |
| Missing `await` | `\w+Async\(` without `await` on same line | warning |

**False-positive prevention for `.Result`:** A simple `.result` on a local variable
would be a common false positive. The rule requires `Task<` or an `Async`-suffixed
expression before `.Result` to qualify.

### 3.3 SOLID Rules

| Rule | Heuristic | Severity |
|------|----------|---------|
| SRP violation | Diff contains BOTH DB verbs (Save/Load/Query…) AND UI verbs (Render/Display/Log…) | info |
| God-class | ≥ 5 public methods added in one diff block | info |
| DIP violation (tight coupling) | `new ConcreteType(` without any interface (`I[A-Z]`) visible in the diff | info |

**SOLID detection is intentionally narrow:** Rather than attempt deep structural
analysis (which requires a full AST), we use vocabulary-based heuristics that are
reliable and produce very few false positives. When in doubt, no finding is emitted.

---

## 4. Diff Source and Why

We use:

```
GET /repos/{owner}/{repo}/pulls/{pull_number}/files
```

This endpoint returns the `patch` field for each changed file — a standard
**unified-diff** hunk as GitHub computes it against the PR base.

**Why not `git diff` in the Action?**

- The GitHub API `patch` is authoritative and matches what GitHub renders in its UI.
- It avoids `git fetch --depth` complexity in shallow clones.
- It handles renames, binary files, and large-file detection consistently.
- The `status` field lets us skip `removed` files safely.

---

## 5. Line Mapping Approach

### The Problem

A naive approach of counting `+` lines gives wrong results when hunks start
at arbitrary offsets. The hunk header `@@ -38,6 +38,9 @@` tells us the new-file
starting line; we must walk every line to maintain the correct absolute offset.

### The Solution (`diff_parser.py`)

```python
for raw_line in patch.splitlines():
    m = HUNK_HEADER_RE.match(raw_line)   # @@ -old +new_start,count @@
    if m:
        new_lineno = int(m.group("new_start"))   # reset counter per hunk
        continue

    if raw_line.startswith("+"):         # added line
        yield DiffLine(new_lineno, ...)
        new_lineno += 1                  # advances new-file counter
    elif raw_line.startswith("-"):       # removed line
        pass                             # does NOT advance new-file counter
    else:                                # context line
        new_lineno += 1                  # advances new-file counter
```

This correctly handles:
- Multiple hunks in one patch (each resets the counter from the header).
- Context lines (advance new-file counter).
- Removed lines (do NOT advance new-file counter).
- Hunk headers without the `,count` part (omitted when count = 1).

---

## 6. Duplicate Comment Strategy

### The Problem

GitHub Actions' `synchronize` event fires on every push, even when the diff
is unchanged. Without deduplication, every push would create duplicate comments.

### The Solution (`duplicate_checker.py`)

**Before** posting, we:

1. Fetch **all existing inline review comments** via:
   ```
   GET /repos/{owner}/{repo}/pulls/{pull_number}/comments
   ```

2. Build a **stable identity key** for each existing comment:
   ```
   path:line:category
   ```
   The `category` is extracted from the comment body by matching the `[category]`
   bracket tag that PR Sentry writes into every comment.

3. Build the same key for each new finding:
   ```python
   def identity_key(self) -> str:
       return f"{self.file}:{self.line}:{self.category.value}"
   ```

4. Filter out any finding whose key already exists in the existing-comment set.

**Result:** A second push with the same unchanged diff produces **zero new comments**.

---

## 7. Static vs LLM Decision

### Choice: Pattern-Based (Static) as Primary

For a hackathon MVP, deterministic static analysis was chosen as the primary
reviewer for these reasons:

| Factor | Static Analysis | LLM |
|--------|----------------|-----|
| Reliability | 100% reproducible | Non-deterministic |
| Speed | ~50ms per file | 1–5s per API call |
| Cost | Zero | API usage fees |
| Privacy | No data leaves the runner | Diff sent to external service |
| Offline | Works without internet | Requires API key |
| False positive rate | Controlled by us | Model-dependent |

### LLM Integration (Optional, Isolated)

The `LLMReviewer` abstract interface in `reviewer.py` isolates any LLM logic:

```python
class LLMReviewer(ABC):
    @abstractmethod
    def review_hunk(self, file: str, patch: str) -> List[Finding]: ...
```

To add an LLM reviewer:
1. Subclass `LLMReviewer`.
2. Send **only the diff hunk** (not the whole file) to the LLM.
3. Parse structured JSON output into `Finding` objects.
4. Pass the instance to `ReviewerEngine(llm=MyLLMReviewer())`.

The deterministic rules always run first; LLM findings are merged and deduplicated
by the same `identity_key` mechanism. LLM crashes are caught silently.

---

## 8. Test Results

All tests pass against the 10 specified sample cases:

| # | Case | Test | Result |
|---|------|------|--------|
| 1 | Clean code | `TestCleanCode::test_no_findings` | ✅ 0 findings |
| 2 | Null dereference | `TestNullDereference` | ✅ null-handling detected |
| 3 | async void | `TestAsyncVoid` | ✅ async/error detected |
| 4 | .Result / .Wait() | `TestBlockingCalls` | ✅ async/error detected |
| 5 | SRP violation | `TestSRPViolation` | ✅ SOLID/info detected |
| 6 | Multiple findings | `TestMultipleFindings` | ✅ ≥2 findings, ≥2 categories |
| 7 | Non-C# file | `TestNonCSharpFile` | ✅ skipped silently |
| 8 | Deleted file | `TestDeletedFile` | ✅ 0 findings |
| 9 | Empty patch | `TestEmptyPatch` | ✅ 0 findings |
| 10 | Duplicate run | `TestIntraRunDedup` | ✅ no duplicate keys |

Additional tests cover:
- Multi-hunk line number accuracy (`test_diff_parser.py`)
- Second-run zero-new-comments guarantee (`test_duplicates.py::TestFilterDuplicates::test_second_run_produces_zero_new`)
- Generated file skipping

Run all tests:
```bash
pytest tests/ -v
```

---

## 9. False Positives / False Negatives

### Known False Positives

| Rule | Scenario | Mitigation |
|------|----------|-----------|
| Unsafe method deref | `var x = GetFoo()?.Bar` — safe navigation mistakenly flagged | Fixed: `\.` preceded by `?` is excluded |
| `.Result` | `var result = someDict["result"]` | Mitigated: requires `Task<` or `Async` context on the same line |
| Tight coupling (DIP) | `new HttpClient()` — framework type | Mitigated: common value types / framework types are excluded |

### Known False Negatives

| Rule | Scenario | Limitation |
|------|----------|-----------|
| Null dereference | Variable assigned in a previous hunk, dereferenced in new hunk | Hunk-local analysis only |
| Missing await | `Task t = SomethingAsync()` stored but never awaited | Inter-statement tracking required |
| God class | Class grows across many PRs | Single-PR diff only |

---

## 10. Limitations

1. **No cross-file analysis** — each file's diff is reviewed independently.
2. **No AST** — regex patterns cannot understand C# type information or control flow.
3. **Single PR scope** — cannot detect issues introduced across multiple related PRs.
4. **Large diffs** — GitHub's API truncates patches for very large files; those are skipped.
5. **Renamed files** — treated as a new file; history is not considered.
6. **No enforcement** — findings are informational (`COMMENT` event); the PR is never blocked.

---

## 11. How to Run

### GitHub Actions (Primary)

1. Copy `.github/workflows/pr-sentry.yml` to your repository.
2. Ensure `pull-requests: write` permission is enabled.
3. Open or push to any pull request — the action runs automatically.

### FastAPI Server (Local)

```bash
pip install -r requirements.txt
uvicorn app.main:app --reload
# Open http://localhost:8000/docs
```

### Docker

```bash
docker build -t pr-sentry:local .
docker run -p 8000:8000 pr-sentry:local
```

### CLI Pipeline (Local)

```bash
export GITHUB_TOKEN=ghp_...
export GITHUB_REPOSITORY=owner/repo
export PR_NUMBER=42
python -m scripts.run_review
```

### Tests

```bash
pytest tests/ -v --tb=short
```
