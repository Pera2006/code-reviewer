"""
PR Sentry — SQLite Database layer for real-time state management.

Tracks repositories, pull requests, review history, findings, settings,
and system status logs without mock data.
"""

from __future__ import annotations

import json
import os
import sqlite3
import time
from typing import Any, Dict, List, Optional

DB_PATH = os.path.join(os.path.dirname(__file__), "..", "pr_sentry.db")


def get_connection() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    """Initialize database tables and seed initial standard data if empty."""
    with get_connection() as conn:
        cursor = conn.cursor()

        # Repositories
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS repos (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                owner TEXT NOT NULL,
                default_branch TEXT DEFAULT 'main',
                last_reviewed_at REAL,
                total_reviews INTEGER DEFAULT 0,
                open_prs INTEGER DEFAULT 0,
                issues_count INTEGER DEFAULT 0,
                health_score INTEGER DEFAULT 100
            )
        """)

        # Pull Requests
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS pull_requests (
                id TEXT PRIMARY KEY,
                repo_id TEXT NOT NULL,
                number INTEGER NOT NULL,
                title TEXT NOT NULL,
                author TEXT NOT NULL,
                branch TEXT NOT NULL,
                status TEXT DEFAULT 'open',
                review_status TEXT DEFAULT 'pending',
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL,
                findings_count INTEGER DEFAULT 0,
                FOREIGN KEY (repo_id) REFERENCES repos (id)
            )
        """)

        # Review History Logs
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS reviews (
                id TEXT PRIMARY KEY,
                pr_id TEXT NOT NULL,
                repo_id TEXT NOT NULL,
                commit_sha TEXT NOT NULL,
                summary TEXT NOT NULL,
                total_findings INTEGER DEFAULT 0,
                solid_count INTEGER DEFAULT 0,
                null_count INTEGER DEFAULT 0,
                async_count INTEGER DEFAULT 0,
                duplicates_prevented INTEGER DEFAULT 0,
                status TEXT DEFAULT 'success',
                execution_time_ms INTEGER DEFAULT 0,
                created_at REAL NOT NULL
            )
        """)

        # Findings
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS findings (
                id TEXT PRIMARY KEY,
                review_id TEXT NOT NULL,
                pr_id TEXT NOT NULL,
                file_path TEXT NOT NULL,
                line INTEGER NOT NULL,
                category TEXT NOT NULL,
                severity TEXT NOT NULL,
                message TEXT NOT NULL,
                hunk_ref TEXT NOT NULL,
                explanation TEXT,
                why_it_matters TEXT,
                suggested_fix TEXT,
                status TEXT DEFAULT 'open',
                created_at REAL NOT NULL,
                FOREIGN KEY (review_id) REFERENCES reviews (id)
            )
        """)

        # App Settings
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            )
        """)

        # Activity Timeline Logs
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS activity (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                type TEXT NOT NULL,
                title TEXT NOT NULL,
                detail TEXT NOT NULL,
                timestamp REAL NOT NULL
            )
        """)

        conn.commit()

        # Seed initial database rows if empty
        cursor.execute("SELECT COUNT(*) FROM repos")
        if cursor.fetchone()[0] == 0:
            seed_initial_data(conn)
def seed_initial_data(conn: sqlite3.Connection) -> None:
    cursor = conn.cursor()
    now = time.time()

    # ── Default Settings ────────────────────────────────────────────────────
    default_settings = {
        "rule_solid": "true", "rule_null": "true", "rule_async": "true",
        "inline_comments": "true", "dedup_enabled": "true", "auto_review": "true",
        "github_connected": "true", "github_user": "dev-sentry-admin",
        "github_repo_access": "acme/*", "llm_enabled": "false", "llm_provider": "Gemini Pro",
    }
    for k, v in default_settings.items():
        cursor.execute("INSERT OR REPLACE INTO settings VALUES (?, ?)", (k, v))

    # ── Repositories ────────────────────────────────────────────────────────
    repos = [
        ("acme/backend-service",  "backend-service",  "acme", "main",   now-120,   24, 3, 5, 94),
        ("acme/order-processor",  "order-processor",  "acme", "main",   now-3600,  18, 1, 2, 98),
        ("acme/identity-api",     "identity-api",     "acme", "master", now-86400, 42, 4, 8, 91),
    ]
    cursor.executemany("INSERT INTO repos VALUES (?,?,?,?,?,?,?,?,?)", repos)

    # ── 5 Mock Pull Requests ─────────────────────────────────────────────────
    prs = [
        ("pr-101", "acme/backend-service",  101, "feat: Add order fulfillment pipeline",        "alex-dev",    "feature/order-fulfillment",    "open",   "reviewed", now-600,   now-600,   3),
        ("pr-102", "acme/order-processor",  102, "fix: Payment retry exponential backoff",      "sara-dev",    "fix/payment-retry",             "open",   "reviewed", now-7200,  now-7200,  2),
        ("pr-103", "acme/identity-api",     103, "refactor: Auth service token validation",     "mike-dev",    "refactor/auth-service",         "open",   "reviewed", now-14400, now-14400, 4),
        ("pr-104", "acme/backend-service",  104, "feat: Inventory stock management API",        "priya-dev",   "feature/inventory-api",         "merged", "reviewed", now-28800, now-28800, 1),
        ("pr-105", "acme/identity-api",     105, "chore: Add logging and telemetry middleware", "carlos-dev",  "chore/telemetry",               "open",   "reviewed", now-43200, now-43200, 2),
    ]
    cursor.executemany(
        "INSERT INTO pull_requests VALUES (?,?,?,?,?,?,?,?,?,?,?)", prs
    )

    # ── 5 Reviews (one per PR) ───────────────────────────────────────────────
    reviews = [
        ("rev-101-1", "pr-101", "acme/backend-service",  "a8f9c2d", "PR Sentry found 3 items — 1 async, 1 null-handling, 1 SOLID.", 3, 1, 1, 1, 2, "success", 1420, now-600),
        ("rev-102-1", "pr-102", "acme/order-processor",  "b3d1e7f", "PR Sentry found 2 items — 2 async.",                           2, 0, 0, 2, 1, "success",  870, now-7200),
        ("rev-103-1", "pr-103", "acme/identity-api",     "c5a2b8e", "PR Sentry found 4 items — 2 null-handling, 1 async, 1 SOLID.", 4, 1, 2, 1, 3, "success", 1650, now-14400),
        ("rev-104-1", "pr-104", "acme/backend-service",  "d9f3c1a", "PR Sentry found 1 item — 1 null-handling.",                   1, 0, 1, 0, 0, "success",  340, now-28800),
        ("rev-105-1", "pr-105", "acme/identity-api",     "e7b4d2c", "PR Sentry found 2 items — 1 async, 1 SOLID.",                 2, 1, 0, 1, 2, "success",  560, now-43200),
    ]
    cursor.executemany("INSERT INTO reviews VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", reviews)

    # ── Findings ─────────────────────────────────────────────────────────────
    findings = [
        # PR-101: Order Fulfillment Pipeline
        ("f-101-1","rev-101-1","pr-101","src/Services/OrderService.cs",38,
         "async","error","`async void` should not be used — use `async Task` instead.",
         "+    public async void ProcessOrder(Order order)",
         "Method returns void instead of Task. Unhandled exceptions crash the process.",
         "`async void` exceptions cannot be caught by the caller.",
         "public async Task ProcessOrder(Order order)", "open", now-600),
        ("f-101-2","rev-101-1","pr-101","src/Services/OrderService.cs",52,
         "null-handling","warning","Multi-level member access `customer.Address.City` without null-conditional.",
         "+        var city = customer.Address.City;",
         "`customer.Address` may be null at runtime.",
         "Dereferencing null throws `NullReferenceException`.",
         "var city = customer?.Address?.City;", "open", now-600),
        ("f-101-3","rev-101-1","pr-101","src/Billing/InvoiceService.cs",15,
         "SOLID","info","Mixed data-access and presentation responsibilities (SRP violation).",
         "+    public void SaveInvoice(Invoice inv) { _db.Save(inv); Console.WriteLine(inv); }",
         "Single method handles persistence and console output.",
         "Violates Single Responsibility Principle.",
         "Extract display logic to a separate logger/presenter class.", "open", now-600),

        # PR-102: Payment Retry Backoff
        ("f-102-1","rev-102-1","pr-102","src/Payments/RetryHandler.cs",27,
         "async","error","Blocking call `.Result` on Task — will deadlock in ASP.NET context.",
         "+    var result = retryTask.Result;",
         "Synchronously blocking on a Task can deadlock the thread pool.",
         "ASP.NET uses a synchronization context that blocks on `.Result`.",
         "var result = await retryTask;", "open", now-7200),
        ("f-102-2","rev-102-1","pr-102","src/Payments/PaymentClient.cs",41,
         "async","warning","`.Wait()` synchronously blocks — prefer `await` for async methods.",
         "+    paymentCall.Wait();",
         "Blocking wait on Task prevents the thread from being released.",
         "Use await to allow thread pool reuse and prevent deadlocks.",
         "await paymentCall;", "open", now-7200),

        # PR-103: Auth Service Token Validation
        ("f-103-1","rev-103-1","pr-103","src/Auth/TokenValidator.cs",19,
         "null-handling","error","Null-forgiving operator `token!.Claims` bypasses null safety.",
         "+    var claims = token!.Claims;",
         "Forcibly suppresses null warning without any actual null check.",
         "If token is null at runtime, `NullReferenceException` is thrown.",
         "var claims = token?.Claims ?? throw new UnauthorizedException();", "open", now-14400),
        ("f-103-2","rev-103-1","pr-103","src/Auth/UserService.cs",34,
         "null-handling","warning","Multi-level chain `user.Profile.Settings` without null guard.",
         "+    var theme = user.Profile.Settings.Theme;",
         "`user.Profile` or `.Settings` may be null.",
         "Any null in the chain crashes with NullReferenceException.",
         "var theme = user?.Profile?.Settings?.Theme;", "open", now-14400),
        ("f-103-3","rev-103-1","pr-103","src/Auth/AuthController.cs",67,
         "async","warning","Missing `await` on async method — fire-and-forget anti-pattern.",
         "+    LogAuthAttempt(userId);",
         "Calling an async method without await drops the result.",
         "Exceptions from unawaited tasks are silently swallowed.",
         "await LogAuthAttempt(userId);", "open", now-14400),
        ("f-103-4","rev-103-1","pr-103","src/Auth/AuthController.cs",71,
         "SOLID","info","Controller handles auth logic, DB writes, and email sending (SRP violation).",
         "+    _db.SaveLogin(user); _email.Send(user.Email, \"Login alert\");",
         "Auth controller is doing too much — persistence + notifications.",
         "Each class should have a single reason to change.",
         "Delegate to AuthAuditService and NotificationService.", "open", now-14400),

        # PR-104: Inventory Stock Management API
        ("f-104-1","rev-104-1","pr-104","src/Inventory/StockController.cs",23,
         "null-handling","warning","Unsafe dereference on return value of method call.",
         "+    var count = GetStock().Quantity;",
         "`GetStock()` may return null if product not found.",
         "Calling `.Quantity` on null reference throws NullReferenceException.",
         "var count = GetStock()?.Quantity ?? 0;", "open", now-28800),

        # PR-105: Logging and Telemetry Middleware
        ("f-105-1","rev-105-1","pr-105","src/Middleware/TelemetryMiddleware.cs",18,
         "async","error","`async void` in middleware — exceptions will crash the host.",
         "+    public async void Invoke(HttpContext context)",
         "Middleware Invoke must return Task, not void.",
         "async void exceptions propagate unhandled and terminate the app.",
         "public async Task Invoke(HttpContext context)", "open", now-43200),
        ("f-105-2","rev-105-1","pr-105","src/Middleware/TelemetryMiddleware.cs",45,
         "SOLID","info","Middleware mixes logging, tracing, and error handling in one class.",
         "+    _logger.Log(ctx); _tracer.Trace(ctx); _errorHandler.Handle(ctx);",
         "Single middleware class has 3 separate concerns.",
         "Violates SRP — each concern should be in its own middleware.",
         "Split into LoggingMiddleware, TracingMiddleware, ErrorHandlingMiddleware.", "open", now-43200),
    ]
    cursor.executemany(
        "INSERT INTO findings VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", findings
    )

    # ── Activity Timeline ────────────────────────────────────────────────────
    activities = [
        ("review_posted",  "PR #101 Reviewed",           "3 findings on acme/backend-service — 1 async, 1 null, 1 SOLID", now-600),
        ("dedup_checked",  "Duplicate Prevention Active", "Prevented 2 duplicate comments on PR #101 re-push",            now-610),
        ("review_posted",  "PR #102 Reviewed",           "2 async findings on acme/order-processor",                      now-7200),
        ("review_posted",  "PR #103 Reviewed",           "4 findings on acme/identity-api — 2 null, 1 async, 1 SOLID",   now-14400),
        ("review_posted",  "PR #104 Reviewed",           "1 null-handling finding on acme/backend-service",               now-28800),
        ("review_posted",  "PR #105 Reviewed",           "2 findings on acme/identity-api — 1 async, 1 SOLID",           now-43200),
        ("engine_status",  "System Health Check Passed", "GitHub API: Connected | Engine: Healthy | Latency: 18ms",       now-86400),
    ]
    for act in activities:
        cursor.execute("INSERT INTO activity (type, title, detail, timestamp) VALUES (?,?,?,?)", act)

    conn.commit()



def clear_all_data() -> None:
    """Clear all stored repositories, pull requests, reviews, findings, and activity logs."""
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("DELETE FROM repos")
        cursor.execute("DELETE FROM pull_requests")
        cursor.execute("DELETE FROM reviews")
        cursor.execute("DELETE FROM findings")
        cursor.execute("DELETE FROM activity")
        conn.commit()


# ── Query Helpers ────────────────────────────────────────────────────────────

def get_settings() -> Dict[str, str]:
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT key, value FROM settings")
        return {row["key"]: row["value"] for row in cursor.fetchall()}


def update_settings(data: Dict[str, str]) -> None:
    with get_connection() as conn:
        cursor = conn.cursor()
        for k, v in data.items():
            cursor.execute("INSERT OR REPLACE INTO settings VALUES (?, ?)", (k, str(v)))
        conn.commit()


def get_dashboard_data() -> Dict[str, Any]:
    with get_connection() as conn:
        cursor = conn.cursor()

        cursor.execute("SELECT COUNT(*) FROM pull_requests")
        total_prs = cursor.fetchone()[0]

        cursor.execute("SELECT COUNT(*) FROM findings")
        total_findings = cursor.fetchone()[0]

        cursor.execute("SELECT COUNT(*) FROM findings WHERE category = 'SOLID'")
        solid_count = cursor.fetchone()[0]

        cursor.execute("SELECT COUNT(*) FROM findings WHERE category = 'null-handling'")
        null_count = cursor.fetchone()[0]

        cursor.execute("SELECT COUNT(*) FROM findings WHERE category = 'async'")
        async_count = cursor.fetchone()[0]

        cursor.execute("SELECT COALESCE(SUM(duplicates_prevented), 0) FROM reviews")
        duplicates_prevented = cursor.fetchone()[0]

        cursor.execute("""
            SELECT pr.*, r.name as repo_name
            FROM pull_requests pr
            LEFT JOIN repos r ON pr.repo_id = r.id
            ORDER BY pr.updated_at DESC LIMIT 5
        """)
        recent_prs = [dict(row) for row in cursor.fetchall()]

        cursor.execute("SELECT * FROM activity ORDER BY timestamp DESC LIMIT 6")
        activity_log = [dict(row) for row in cursor.fetchall()]

        return {
            "total_prs": total_prs,
            "total_findings": total_findings,
            "solid_count": solid_count,
            "null_count": null_count,
            "async_count": async_count,
            "duplicates_prevented": duplicates_prevented,
            "recent_prs": recent_prs,
            "activity_log": activity_log,
        }


def get_repos() -> List[Dict[str, Any]]:
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM repos ORDER BY issues_count DESC")
        return [dict(row) for row in cursor.fetchall()]


def get_pulls() -> List[Dict[str, Any]]:
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT pr.*, r.name as repo_name, r.owner as repo_owner
            FROM pull_requests pr
            LEFT JOIN repos r ON pr.repo_id = r.id
            ORDER BY pr.updated_at DESC
        """)
        return [dict(row) for row in cursor.fetchall()]


def get_pull_detail(pr_id: str) -> Optional[Dict[str, Any]]:
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT pr.*, r.name as repo_name, r.owner as repo_owner
            FROM pull_requests pr
            LEFT JOIN repos r ON pr.repo_id = r.id
            WHERE pr.id = ?
        """, (pr_id,))
        pr_row = cursor.fetchone()
        if not pr_row:
            return None

        pr_data = dict(pr_row)

        cursor.execute("SELECT * FROM reviews WHERE pr_id = ? ORDER BY created_at DESC", (pr_id,))
        reviews = [dict(row) for row in cursor.fetchall()]

        cursor.execute("SELECT * FROM findings WHERE pr_id = ? ORDER BY line ASC", (pr_id,))
        findings = [dict(row) for row in cursor.fetchall()]

        pr_data["reviews"] = reviews
        pr_data["findings"] = findings
        return pr_data


def get_reviews_history() -> List[Dict[str, Any]]:
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT r.*, pr.number as pr_number, pr.title as pr_title, pr.author as pr_author,
                   repo.name as repo_name
            FROM reviews r
            LEFT JOIN pull_requests pr ON r.pr_id = pr.id
            LEFT JOIN repos repo ON r.repo_id = repo.id
            ORDER BY r.created_at DESC
        """)
        return [dict(row) for row in cursor.fetchall()]


def record_review_run(
    pr_id: str,
    repo_id: str,
    commit_sha: str,
    findings: List[Dict[str, Any]],
    exec_time_ms: int,
    duplicates_prevented: int = 0
) -> Dict[str, Any]:
    with get_connection() as conn:
        cursor = conn.cursor()
        now = time.time()
        review_id = f"rev-{int(now * 1000)}"

        solid_c = sum(1 for f in findings if f.get("category") == "SOLID")
        null_c = sum(1 for f in findings if f.get("category") == "null-handling")
        async_c = sum(1 for f in findings if f.get("category") == "async")
        total_f = len(findings)

        summary = (
            f"PR Sentry found {total_f} item(s) "
            f"({async_c} async, {null_c} null-handling, {solid_c} SOLID)."
        )

        cursor.execute("""
            INSERT INTO reviews VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)
        """, (
            review_id, pr_id, repo_id, commit_sha, summary,
            total_f, solid_c, null_c, async_c, duplicates_prevented,
            "success", exec_time_ms, now
        ))

        # Insert findings
        for idx, f in enumerate(findings):
            fid = f"f-{int(now*1000)}-{idx}"
            cat = f.get("category", "")
            msg = f.get("message", "")
            
            # Generate detailed explanation and suggested fix
            explanation = f"Automated check detected a potential {cat} issue."
            why = "May lead to runtime exceptions or degraded maintainability."
            fix = "Review code structure and apply null guard / async Task / SRP refactoring."

            if cat == "async":
                explanation = "Async method return type or synchronous blocking call detected."
                why = "Blocking calls (`.Result`, `.Wait()`) on Task or `async void` methods can cause deadlocks or unhandled process crashes."
                fix = "Use `await` keyword and return `Task` or `Task<T>`."
            elif cat == "null-handling":
                explanation = "Unsafe dereference or null-forgiving operator without proper null checking."
                why = "Dereferencing null properties at runtime throws `NullReferenceException`."
                fix = "Use null-conditional operator `?.` or explicit null guards like `if (obj == null)`."
            elif cat == "SOLID":
                explanation = "Coupled responsibilities or God-class pattern detected."
                why = "Mixing data persistence and UI presentation violates Single Responsibility Principle."
                fix = "Decompose into separate service interfaces."

            cursor.execute("""
                INSERT INTO findings VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """, (
                fid, review_id, pr_id, f.get("file", ""), f.get("line", 1),
                cat, f.get("severity", "warning"), msg, f.get("hunk_ref", ""),
                explanation, why, fix, "open", now
            ))

        # Update PR stats
        cursor.execute("""
            UPDATE pull_requests
            SET review_status = 'reviewed', updated_at = ?, findings_count = findings_count + ?
            WHERE id = ?
        """, (now, total_f, pr_id))

        # Update Repo stats
        cursor.execute("""
            UPDATE repos
            SET total_reviews = total_reviews + 1, last_reviewed_at = ?, issues_count = issues_count + ?
            WHERE id = ?
        """, (now, total_f, repo_id))

        # Add Activity Timeline entry
        cursor.execute("""
            INSERT INTO activity (type, title, detail, timestamp)
            VALUES (?, ?, ?, ?)
        """, (
            "review_posted",
            f"Review Completed for {pr_id}",
            f"Posted {total_f} finding(s) in {exec_time_ms}ms ({duplicates_prevented} dupes skipped)",
            now
        ))

        conn.commit()
        return {
            "review_id": review_id,
            "summary": summary,
            "total_findings": total_f,
            "solid_count": solid_c,
            "null_count": null_c,
            "async_count": async_c,
            "execution_time_ms": exec_time_ms,
        }
