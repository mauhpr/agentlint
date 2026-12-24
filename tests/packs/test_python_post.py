"""Tests for Python pack PostToolUse rules."""

from __future__ import annotations

from agentlint.models import HookEvent, RuleContext, Severity
from agentlint.packs.python.no_unnecessary_async import NoUnnecessaryAsync


def _ctx(tool_name: str, tool_input: dict, config: dict | None = None) -> RuleContext:
    return RuleContext(
        event=HookEvent.POST_TOOL_USE,
        tool_name=tool_name,
        tool_input=tool_input,
        project_dir="/tmp/project",
        config=config or {},
    )


class TestNoUnnecessaryAsync:
    rule = NoUnnecessaryAsync()

    def check_source(self, content, **settings):
        ctx = _ctx(
            "Write", {"file_path": "api/service.py", "content": content}, {self.rule.id: settings}
        )
        return self.rule.evaluate(ctx)

    def test_tracks_def_line_and_own_scope_only(self):
        source = '''

async def outer(
    value: int,
) -> int:
    """Don't await here."""
    async def inner():
        await worker()
    return value

async def comment():  # await worker()
    return 0
async def string(): return "await"
async def good():
    async def nested(): return "data"
    await worker()
'''
        findings = self.check_source(source)
        assert [v.line for v in findings] == [3, 11, 13, 15]
        for v, name in zip(findings, ["outer", "comment", "string", "nested"], strict=True):
            assert name in v.message

    def test_multiline_methods_async_operations_and_protocol_stubs(self):
        assert (
            self.check_source('''
class Port(Protocol):
    async def send(self, payload: Payload) -> str: ...
    async def listen(self):
        """Wait for the next event."""
        raise NotImplementedError("interface")
    @typing.overload
    async def sign(self): return "abstract"

class Service:
    async def send(
        self, payload: Payload,
    ):
        return await self.queue(payload)
    async def close(self):
        async with self.lock:
            self.closed = True
    async def process(self):
        async for item in self:
            process(item)
    async def collect(self):
        return [row async for row in self]
    async def events(self):
        yield self.first
''')
            == []
        )

    def test_fastapi_callbacks_and_per_rule_opt_out(self):
        source = """
from fastapi import APIRouter, Depends as Inject
endpoints = APIRouter()
@endpoints.get(
    "/status",
)
async def status(): return "ok"
@app.exception_handler(ValueError)
async def on_error(request, exc): return response()
async def actor(user: Annotated[User, Inject(current_user)]): return user
async def owner(user=Depends(actor)): return user
async def unrelated(user=ordinary(actor)): return user
@cache.get("key")
async def cached(): return cached_value
"""
        assert [v.line for v in self.check_source(source)] == [12, 14]
        assert len(self.check_source(source, ignore_fastapi_routes=False)) == 6
        assert len(self.check_source(source, ignore_decorators=["get"])) == 1

    def test_post_edit_uses_actual_file_and_project_relative_test_path(self):
        ctx = _ctx("Edit", {"file_path": "/tmp/test-work/app.py", "new_string": "return 2"})
        ctx.project_dir = "/tmp/test-work"
        ctx.file_content = "\nasync def changed(): return 2"
        assert self.rule.evaluate(ctx)[0].line == 2
        ctx.tool_input["file_path"] = "/tmp/test-work/tests/helpers.py"
        assert self.rule.evaluate(ctx) == []

    def test_detects_async_without_await(self):
        ctx = _ctx(
            "Write",
            {
                "file_path": "app/service.py",
                "content": "async def fetch_data():\n    return get_data()",
            },
        )
        violations = self.rule.evaluate(ctx)
        assert len(violations) == 1
        assert violations[0].severity == Severity.INFO
        assert "fetch_data" in violations[0].message

    def test_nested_definition_expressions_run_in_the_outer_scope(self):
        source = """
async def outer():
    async def nested(value=await ready()): return value
    return nested
async def wrapper():
    class Nested:
        async def method(self): await ready()
    return Nested
async def with_lambda():
    callback = lambda: "await"
    return callback
"""
        assert [v.line for v in self.check_source(source)] == [3, 5, 9]

    def test_stubs_and_decorators_are_syntax_aware(self):
        source = '''
async def documented():
    """Protocol declaration."""
@custom
async def fail():
    raise ValueError()
@decorators[0]
async def separate():
    return "await"
async def dependency_named_in_body():
    return Depends(call)
'''
        assert [v.line for v in self.check_source(source)] == [5, 8, 10]
        assert not self.check_source("")

    def test_nested_declarations_inside_handlers_and_match_arms(self):
        source = """
try:
    configure()
except ImportError:
    async def fallback(): return 1
match backend:
    case "local":
        async def fetch(): return 2
"""
        assert [v.line for v in self.check_source(source)] == [5, 8]

    def test_allows_async_with_await(self):
        ctx = _ctx(
            "Write",
            {
                "file_path": "app/service.py",
                "content": "async def fetch_data():\n    return await get_data()",
            },
        )
        violations = self.rule.evaluate(ctx)
        assert len(violations) == 0

    def test_skips_abstract_methods(self):
        ctx = _ctx(
            "Write",
            {
                "file_path": "app/service.py",
                "content": "@abstractmethod\nasync def fetch_data(self):\n    pass",
            },
        )
        violations = self.rule.evaluate(ctx)
        assert len(violations) == 0

    def test_skips_property_decorator(self):
        ctx = _ctx(
            "Write",
            {
                "file_path": "app/service.py",
                "content": "@property\nasync def value(self):\n    return self._value",
            },
        )
        violations = self.rule.evaluate(ctx)
        assert len(violations) == 0

    def test_skips_override_decorator(self):
        ctx = _ctx(
            "Write",
            {
                "file_path": "app/service.py",
                "content": "@override\nasync def handle(self):\n    return self.default()",
            },
        )
        violations = self.rule.evaluate(ctx)
        assert len(violations) == 0

    def test_skips_stub_pass(self):
        ctx = _ctx(
            "Write",
            {
                "file_path": "app/service.py",
                "content": "async def fetch_data():\n    pass",
            },
        )
        violations = self.rule.evaluate(ctx)
        assert len(violations) == 0

    def test_skips_stub_ellipsis(self):
        ctx = _ctx(
            "Write",
            {
                "file_path": "app/service.py",
                "content": "async def fetch_data():\n    ...",
            },
        )
        violations = self.rule.evaluate(ctx)
        assert len(violations) == 0

    def test_skips_stub_not_implemented(self):
        ctx = _ctx(
            "Write",
            {
                "file_path": "app/service.py",
                "content": "async def fetch_data():\n    raise NotImplementedError",
            },
        )
        violations = self.rule.evaluate(ctx)
        assert len(violations) == 0

    def test_skips_test_files(self):
        ctx = _ctx(
            "Write",
            {
                "file_path": "tests/test_service.py",
                "content": "async def test_fetch():\n    result = fetch()",
            },
        )
        violations = self.rule.evaluate(ctx)
        assert len(violations) == 0

    def test_ignores_non_python(self):
        ctx = _ctx(
            "Write",
            {
                "file_path": "app/service.js",
                "content": "async def fetch_data():\n    return 1",
            },
        )
        violations = self.rule.evaluate(ctx)
        assert len(violations) == 0

    def test_ignores_non_write_tools(self):
        ctx = _ctx("Read", {"file_path": "app/service.py"})
        violations = self.rule.evaluate(ctx)
        assert len(violations) == 0

    def test_custom_ignore_decorators(self):
        ctx = _ctx(
            "Write",
            {
                "file_path": "app/service.py",
                "content": "@app.route('/api')\nasync def handler():\n    return response()",
            },
            config={"ignore_decorators": ["route"]},
        )
        violations = self.rule.evaluate(ctx)
        assert len(violations) == 0

    def test_multiple_functions(self):
        ctx = _ctx(
            "Write",
            {
                "file_path": "app/service.py",
                "content": (
                    "async def good():\n    return await fetch()\n\n"
                    "async def bad():\n    return compute()\n"
                ),
            },
        )
        violations = self.rule.evaluate(ctx)
        assert len(violations) == 1
        assert "bad" in violations[0].message
