# PR Sentry 🔍

> **Automated GitHub Pull Request reviewer for C# code.**  
> Detects SOLID violations, null-handling problems, and async/await correctness issues  
> in changed diff hunks — and posts them as **inline GitHub review comments** on the exact lines.

---

## Table of Contents

1. [Problem](#problem)
2. [Solution](#solution)
3. [Architecture](#architecture)
4. [Workflow](#workflow)
5. [Technologies](#technologies)
6. [Local Setup](#local-setup)
7. [Docker Commands](#docker-commands)
8. [GitHub Actions Setup](#github-actions-setup)
9. [Required Permissions](#required-permissions)
10. [Example PR & Inline Review](#example-pr--inline-review)
11. [Limitations](#limitations)
12. [Future Improvements](#future-improvements)

---

## Problem

Modern C# codebases frequently introduce subtle bugs during code review:

- **Null-reference exceptions** from missing null checks or misused null-forgiving operators.
- **Deadlocks** from `.Result` / `.Wait()` blocking async code.
- **`async void`** methods that swallow exceptions silently.
- **SRP / God-class** growth that makes maintenance harder over time.

Manual code review catches these inconsistently and at high cognitive cost.

---

## Solution

**PR Sentry** runs automatically on every PR open and push event.  
It:

1. Fetches **only the changed diff hunks** (never the whole file).
2. Parses each hunk to compute the correct **new-file line numbers**.
3. Runs a **deterministic pattern-based reviewer** (no LLM required).
4. Deduplicates against **existing inline comments** — no spam on re-push.
5. Posts one **GitHub Review** with individual **inline comments** on the exact changed lines.

---

## Architecture

```
GitHub Pull Request
        ↓
GitHub Actions  (pr-sentry.yml)
        ↓
scripts/run_review.py  (pipeline entrypoint)
        ↓
GitHubClient.get_pr_files()
        ↓  raw unified-diff patches
diff_parser.parse_patch()
        ↓  DiffLine(new_lineno, text, raw)
ReviewerEngine.review()
        ↓  Finding(file, line, category, severity, message, hunk_ref)
duplicate_checker.filter_duplicates()
        ↓  fresh findings only
GitHubClient.post_review()
        ↓
Inline PR Review Comments (GitHub)
```

**FastAPI service** (`app/main.py`) exposes the same `ReviewerEngine` as a REST API for
local testing, CI pipelines that call HTTP, or future integrations.

---

## Workflow

```
on: pull_request [opened, synchronize]
          ↓
1. Checkout repository
2. Set up Python 3.11
3. Install dependencies (cached)
4. Run: python -m scripts.run_review
          ↓
   a. Fetch PR head commit SHA
   b. Fetch changed files + patches
   c. Skip: deleted, binary, non-.cs, generated files
   d. Parse unified diff → DiffLine list
   e. Run null / async / SOLID rules on + lines only
   f. Fetch existing inline comments
   g. Filter duplicates
   h. POST one GitHub Review with inline comments
```

---

## Technologies

| Layer | Technology |
|---|---|
| Language | Python 3.11+ |
| API Server | FastAPI + Uvicorn |
| Data Models | Pydantic v2 |
| HTTP Client | httpx |
| Containerization | Docker (multi-stage) |
| CI/CD | GitHub Actions |
| Review API | GitHub REST API v3 |
| Testing | pytest |

---

## Local Setup

### Prerequisites

- Python 3.11+
- pip

### Install

```bash
git clone https://github.com/your-org/pr-sentry.git
cd pr-sentry
pip install -r requirements.txt
```

### Run FastAPI Server

```bash
uvicorn app.main:app --reload --port 8000
```

Visit `http://localhost:8000/docs` for the interactive Swagger UI.

### Test the API

```bash
curl -X POST http://localhost:8000/review \
  -H "Content-Type: application/json" \
  -d '{
    "file": "src/OrderService.cs",
    "patch": "@@ -10,3 +10,5 @@\n public class OrderService\n {\n+    public async void ProcessOrder(Order o)\n+    {\n+        var result = _db.GetAsync().Result;\n+    }\n }"
  }'
```

### Run Tests

```bash
pytest tests/ -v
```

### Run the Action Pipeline Locally

```bash
export GITHUB_TOKEN=ghp_your_token
export GITHUB_REPOSITORY=your-org/your-repo
export PR_NUMBER=42
python -m scripts.run_review
```

---

## Docker Commands

### Build the Image

```bash
docker build -t pr-sentry:local .
```

### Run the API Server

```bash
docker run -p 8000:8000 pr-sentry:local
```

### Run with Docker Compose

```bash
docker compose up
```

### Run the Review Pipeline in Docker

```bash
docker compose --profile action up \
  -e GITHUB_TOKEN=ghp_your_token \
  -e GITHUB_REPOSITORY=your-org/your-repo \
  -e PR_NUMBER=42
```

---

## GitHub Actions Setup

### 1. Add the Workflow File

The file `.github/workflows/pr-sentry.yml` is already included in this repository.  
Copy it to **your target repository** (the one whose PRs you want to review).

### 2. No Secrets to Configure

PR Sentry uses **only `GITHUB_TOKEN`**, which is automatically provided by GitHub Actions.  
No manual secret creation is needed.

### 3. Enable Write Permissions (if needed)

If your repository has strict default token permissions, add this to the workflow or configure at repository level:

```yaml
permissions:
  contents: read
  pull-requests: write
```

Or navigate to: **Settings → Actions → General → Workflow permissions → Read and write permissions**.

### 4. Verify the Workflow Runs

Open a PR and check the **Actions** tab. The `PR Sentry Review` job should appear within seconds.

---

## Required Permissions

| Permission | Reason |
|---|---|
| `contents: read` | Checkout the repository |
| `pull-requests: write` | Post review comments via GitHub Review API |

The **`GITHUB_TOKEN`** is provided automatically by GitHub Actions — no PAT is required.

---

## Example PR & Inline Review

### PR Change (C# code with issues)

```csharp
// src/Services/OrderProcessor.cs  (lines 38–45, added in PR)
public async void ProcessOrder(Order order)      // ← async void!
{
    var customer = _repo.FindById(order.CustomerId);
    var city = customer.Address.City;            // ← null dereference
    var result = _db.SaveAsync(order).Result;    // ← blocking .Result
    Console.WriteLine($"Saved order for {city}");
}
```

### Inline Comments Posted by PR Sentry

```
src/Services/OrderProcessor.cs  line 38
🔴 [async] `async void` should almost never be used...

src/Services/OrderProcessor.cs  line 41
🟡 [null-handling] Method return value is dereferenced immediately...

src/Services/OrderProcessor.cs  line 42
🔴 [async] `.Result` blocks the calling thread synchronously...
```

### Review Summary

```
🔍 PR Sentry found 3 item(s) across 1 file(s)
(1 async, 1 null-handling, 1 async).

Only changed diff hunks were analysed. See inline comments for details.
```

---

## Limitations

- **Pattern-based only**: Detection is heuristic. False positives/negatives are possible.
- **Intra-hunk context only**: Cannot trace values across file boundaries.
- **No cross-file analysis**: Each file's diff is reviewed independently.
- **SOLID detection is narrow**: Only SRP (mixed concerns) and DIP (tight coupling) heuristics are implemented.
- **LLM integration is optional**: The default reviewer uses regex patterns, not semantic understanding.
- **No auto-fix suggestions**: Findings include explanations but not generated code fixes.

---

## Future Improvements

- [ ] **LLM enrichment**: Plug in Gemini/GPT-4 for deeper semantic analysis of diff hunks.
- [ ] **Configuration file**: `.pr-sentry.yml` in the repo to enable/disable rules and set thresholds.
- [ ] **Severity thresholds**: Fail the workflow on `error`-severity findings.
- [ ] **Cross-file context**: Track nullable annotations and interface contracts across files.
- [ ] **GitHub App**: Replace PAT/GITHUB_TOKEN with a proper GitHub App installation for org-wide deployment.
- [ ] **Custom rules**: Allow teams to define their own C# pattern rules.
- [ ] **Metrics dashboard**: Track finding trends over time per repository.
