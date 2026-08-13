"""
Tests for app/reviewer.py

Covers all 10 sample cases from the spec:
  1.  Clean code           → no findings
  2.  Null dereference     → null-handling finding
  3.  async void           → async finding (error)
  4.  .Result / .Wait()    → async finding (error)
  5.  SRP violation        → SOLID finding
  6.  Multiple findings    → multiple distinct findings
  7.  Non-C# file          → no findings (skipped)
  8.  Deleted file patch   → no findings
  9.  Empty patch          → no findings
  10. Duplicate run        → identity_key dedup within single review call
"""

import pytest
from app.reviewer import ReviewerEngine
from app.models import Category, Severity


@pytest.fixture()
def engine() -> ReviewerEngine:
    return ReviewerEngine()


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_patch(added_lines: list[str], new_start: int = 10) -> str:
    """Produce a minimal unified-diff patch for a list of added lines."""
    count = len(added_lines)
    header = f"@@ -{new_start},{count} +{new_start},{count} @@\n"
    body = "\n".join(f"+{line}" for line in added_lines)
    return header + body


def _cats(findings) -> list[str]:
    return [f.category.value for f in findings]


# ---------------------------------------------------------------------------
# Case 1: Clean code
# ---------------------------------------------------------------------------

class TestCleanCode:
    CLEAN_PATCH = _make_patch([
        "    public class OrderService",
        "    {",
        "        private readonly IOrderRepository _repo;",
        "        public OrderService(IOrderRepository repo) => _repo = repo;",
        "        public async Task<Order> GetOrderAsync(int id)",
        "        {",
        "            var order = await _repo.GetByIdAsync(id);",
        "            return order ?? throw new ArgumentNullException(nameof(id));",
        "        }",
        "    }",
    ])

    def test_no_findings(self, engine):
        result = engine.review("src/OrderService.cs", self.CLEAN_PATCH)
        assert result == [], f"Expected no findings, got: {result}"


# ---------------------------------------------------------------------------
# Case 2: Null dereference
# ---------------------------------------------------------------------------

class TestNullDereference:
    NULL_DEREF_PATCH = _make_patch([
        "    public string GetCustomerCity(int id)",
        "    {",
        "        var customer = _repo.FindById(id);",
        "        return customer.Address.City;",   # unsafe dereference
        "    }",
    ])

    NULL_FORGIVING_PATCH = _make_patch([
        "    var name = GetCustomer()!.Name;",     # null-forgiving
    ])

    def test_unsafe_method_deref_detected(self, engine):
        result = engine.review("src/Foo.cs", self.NULL_DEREF_PATCH)
        cats = _cats(result)
        assert Category.NULL_HANDLING.value in cats

    def test_null_forgiving_detected(self, engine):
        result = engine.review("src/Foo.cs", self.NULL_FORGIVING_PATCH)
        cats = _cats(result)
        assert Category.NULL_HANDLING.value in cats

    def test_finding_line_number_is_correct(self, engine):
        # The patch starts at new_start=10; the unsafe dereference is on line 4 of the patch
        result = engine.review("src/Foo.cs", self.NULL_DEREF_PATCH)
        null_findings = [f for f in result if f.category == Category.NULL_HANDLING]
        assert null_findings, "No null-handling finding"
        # Line numbers should be 10-14 range (new_start=10)
        for f in null_findings:
            assert 10 <= f.line <= 14, f"Unexpected line {f.line}"


# ---------------------------------------------------------------------------
# Case 3: async void
# ---------------------------------------------------------------------------

class TestAsyncVoid:
    ASYNC_VOID_PATCH = _make_patch([
        "    public async void ProcessOrder(Order order)",
        "    {",
        "        await _orderService.SaveAsync(order);",
        "    }",
    ])

    def test_async_void_detected(self, engine):
        result = engine.review("src/Processor.cs", self.ASYNC_VOID_PATCH)
        cats = _cats(result)
        assert Category.ASYNC.value in cats

    def test_async_void_severity_is_error(self, engine):
        result = engine.review("src/Processor.cs", self.ASYNC_VOID_PATCH)
        async_findings = [f for f in result if f.category == Category.ASYNC]
        assert any(f.severity == Severity.ERROR for f in async_findings)


# ---------------------------------------------------------------------------
# Case 4: .Result / .Wait()
# ---------------------------------------------------------------------------

class TestBlockingCalls:
    RESULT_PATCH = _make_patch([
        "    public Order GetOrder(int id)",
        "    {",
        "        var order = _repo.GetByIdAsync(id).Result;",   # blocking .Result
        "        return order;",
        "    }",
    ])

    WAIT_PATCH = _make_patch([
        "    public void Save(Order order)",
        "    {",
        "        _repo.SaveAsync(order).Wait();",    # blocking .Wait()
        "    }",
    ])

    GET_AWAITER_PATCH = _make_patch([
        "        var result = FetchDataAsync().GetAwaiter().GetResult();",
    ])

    def test_result_detected(self, engine):
        result = engine.review("src/Blocker.cs", self.RESULT_PATCH)
        cats = _cats(result)
        assert Category.ASYNC.value in cats

    def test_wait_detected(self, engine):
        result = engine.review("src/Blocker.cs", self.WAIT_PATCH)
        cats = _cats(result)
        assert Category.ASYNC.value in cats

    def test_get_awaiter_detected(self, engine):
        result = engine.review("src/Blocker.cs", self.GET_AWAITER_PATCH)
        cats = _cats(result)
        assert Category.ASYNC.value in cats

    def test_result_severity_is_error(self, engine):
        result = engine.review("src/Blocker.cs", self.RESULT_PATCH)
        async_findings = [f for f in result if f.category == Category.ASYNC]
        assert any(f.severity == Severity.ERROR for f in async_findings)


# ---------------------------------------------------------------------------
# Case 5: SRP violation
# ---------------------------------------------------------------------------

class TestSRPViolation:
    SRP_PATCH = _make_patch([
        "    public class UserManager",
        "    {",
        "        public void Save(User user) { _db.Insert(user); }",      # DB concern
        "        public void Render(User user) { Console.Write(user); }", # UI concern
        "        public void Send(User user) { _mailer.Email(user); }",   # email concern
        "    }",
    ])

    def test_srp_detected(self, engine):
        result = engine.review("src/UserManager.cs", self.SRP_PATCH)
        cats = _cats(result)
        assert Category.SOLID.value in cats

    def test_srp_finding_has_info_severity(self, engine):
        result = engine.review("src/UserManager.cs", self.SRP_PATCH)
        solid_findings = [f for f in result if f.category == Category.SOLID]
        assert solid_findings
        assert all(f.severity == Severity.INFO for f in solid_findings)


# ---------------------------------------------------------------------------
# Case 6: Multiple findings
# ---------------------------------------------------------------------------

class TestMultipleFindings:
    MULTI_PATCH = _make_patch([
        "    public async void ProcessAll(List<Order> orders)",  # async void
        "    {",
        "        var result = _db.FetchAllAsync().Result;",      # .Result blocking
        "        var city = GetUser().Address.City;",            # null deref
        "    }",
    ])

    def test_multiple_categories_detected(self, engine):
        result = engine.review("src/Multi.cs", self.MULTI_PATCH)
        cats = set(_cats(result))
        assert Category.ASYNC.value in cats
        assert Category.NULL_HANDLING.value in cats

    def test_multiple_findings_count(self, engine):
        result = engine.review("src/Multi.cs", self.MULTI_PATCH)
        assert len(result) >= 2


# ---------------------------------------------------------------------------
# Case 7: Non-C# file
# ---------------------------------------------------------------------------

class TestNonCSharpFile:
    PATCH = _make_patch([
        "x = None",
        "print(x.foo())",
    ])

    def test_python_file_skipped(self, engine):
        result = engine.review("src/script.py", self.PATCH)
        assert result == []

    def test_yaml_file_skipped(self, engine):
        result = engine.review(".github/workflows/ci.yml", self.PATCH)
        assert result == []

    def test_markdown_file_skipped(self, engine):
        result = engine.review("README.md", self.PATCH)
        assert result == []


# ---------------------------------------------------------------------------
# Case 8: Deleted file (no added lines)
# ---------------------------------------------------------------------------

class TestDeletedFile:
    DELETED_PATCH = """\
@@ -1,5 +0,0 @@
-public class Dead {}
-public void Removed() {}
-private int _x;
"""

    def test_deleted_file_returns_no_findings(self, engine):
        result = engine.review("src/Dead.cs", self.DELETED_PATCH)
        assert result == []


# ---------------------------------------------------------------------------
# Case 9: Empty patch
# ---------------------------------------------------------------------------

class TestEmptyPatch:
    def test_empty_string(self, engine):
        assert engine.review("src/Foo.cs", "") == []

    def test_none_like_whitespace(self, engine):
        assert engine.review("src/Foo.cs", "   \n  ") == []


# ---------------------------------------------------------------------------
# Case 10: Duplicate findings in one run (identity_key dedup)
# ---------------------------------------------------------------------------

class TestIntraRunDedup:
    """
    The engine should not return two identical findings for the same
    file:line:category combination within a single review() call.
    """
    # Craft a patch that could theoretically trigger two rules on the same line
    PATCH = _make_patch([
        "        var x = GetFoo()!.Bar;",   # null-forgiving + potential unsafe deref
    ])

    def test_no_duplicate_identity_keys(self, engine):
        result = engine.review("src/Foo.cs", self.PATCH)
        keys = [f.identity_key() for f in result]
        assert len(keys) == len(set(keys)), f"Duplicate keys found: {keys}"


# ---------------------------------------------------------------------------
# Additional: generated file skipped
# ---------------------------------------------------------------------------

class TestGeneratedFilesSkipped:
    PATCH = _make_patch(["    public void Foo() {}"])

    def test_designer_cs_skipped(self, engine):
        assert engine.review("Form1.designer.cs", self.PATCH) == []

    def test_generated_cs_skipped(self, engine):
        assert engine.review("Resource.generated.cs", self.PATCH) == []

    def test_assembly_info_skipped(self, engine):
        assert engine.review("Properties/AssemblyInfo.cs", self.PATCH) == []
