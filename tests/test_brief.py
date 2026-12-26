"""The <brief> that the content of a task must have, and what lists show of it, over MCP."""

import asyncio
import importlib
import json
import sys
from collections.abc import Callable
from typing import Any

import httpx
import pytest
from api_fixtures import (
    GET_T1,
    POST_TASK,
    PROJECT_DATA,
    UPDATE_T1,
    Api,
    echo_created,
    inbox_only,
    listing,
)
from mcp.client import Client
from mcp.types import TextContent

from ticktick_mcp.client import API_BASE
from ticktick_mcp.prepare import slim_task

Call = Callable[[str, str, dict[str, Any]], tuple[bool, str]]
Serve = Callable[[str, Api], Call]

CREATE = {"title": "T"}
UPDATE = {"taskId": "t1", "projectId": "src"}
MISSING = "must contain a <brief>summary</brief> of at most 5 characters"


@pytest.fixture()
def serve(monkeypatch: pytest.MonkeyPatch) -> Serve:
    """Imports the server anew, because its schemas tell the limit, and binds a client as a host does."""

    def start(limit: str, api: Api) -> Call:
        monkeypatch.setenv("MCP_BRIEF_MAX", limit)
        for name in [name for name in sys.modules if name.partition(".")[0] == "ticktick_mcp"]:
            monkeypatch.delitem(sys.modules, name)
        package = importlib.import_module("ticktick_mcp")
        client = package.TickTickClient(settings=package.Settings(ticktick_access_token="test-token"))
        client._http = httpx.Client(base_url=API_BASE, transport=httpx.MockTransport(api))

        async def over_mcp(group: str, operation: str, params: dict[str, Any]) -> tuple[bool, str]:
            package.client_var.set(client)
            async with Client(package.mcp) as session:
                result = await session.call_tool(group, {"operation": operation, "params": params})
            (content,) = result.content
            assert isinstance(content, TextContent)
            return bool(result.is_error), content.text

        return lambda group, operation, params: asyncio.run(over_mcp(group, operation, params))

    return start


def writable() -> Api:
    """t1 is live in src; what is sent comes back."""
    return Api({
        PROJECT_DATA: listing("t1"),
        POST_TASK: echo_created("src"),
        UPDATE_T1: echo_created("src"),
    })


@pytest.mark.parametrize(("operation", "params"), [("CreateTask", CREATE), ("UpdateTask", UPDATE)])
@pytest.mark.parametrize(
    ("content", "why"),
    [
        ("<brief>12345</brief>\nThe rest.", None),
        ("no tag", MISSING),
        ("", MISSING),
        ("<brief> </brief>", MISSING),
        ("<brief>123456</brief>", "the <brief> has 6 characters, at most 5 are allowed"),
    ],
)
def test_content_needs_a_brief_within_the_limit(
    serve: Serve, operation: str, params: dict[str, Any], content: str, why: str | None
) -> None:
    for limit, refused in (("5", why), ("0", None)):
        api = writable()
        failed, text = serve(limit, api)("ticktick_write", operation, params | {"content": content})
        if refused:
            assert failed
            assert f"  - content: {refused} (got " in text
            assert api.calls == []
        else:
            assert not failed, text
            assert api.bodies[-1]["content"] == content


def test_a_new_task_needs_content_only_with_a_limit(serve: Serve) -> None:
    api = writable()
    failed, text = serve("5", api)("ticktick_write", "CreateTask", CREATE)
    assert failed
    assert "  - content: Field required" in text
    assert api.calls == []

    failed, text = serve("0", api)("ticktick_write", "CreateTask", CREATE)
    assert not failed, text


def test_null_is_no_way_around_the_content_of_a_new_task(serve: Serve) -> None:
    api = writable()
    failed, text = serve("5", api)("ticktick_write", "CreateTask", CREATE | {"content": None})
    assert failed
    assert "  - content: Input should be a valid string" in text
    assert api.calls == []


def test_an_update_of_other_fields_needs_no_content(serve: Serve) -> None:
    api = writable()
    failed, text = serve("5", api)("ticktick_write", "UpdateTask", UPDATE | {"title": "New"})
    assert not failed, text
    assert GET_T1 not in api.calls
    assert api.bodies[-1] == {"projectId": "src", "title": "New"}


@pytest.mark.parametrize(
    ("limit", "told", "required"),
    [
        ("5", "Include a <brief>summary</brief> of at most 5 characters, which lists show.", ["title", "content"]),
        ("0", "Lists show the <brief>summary</brief> in it, if there is one.", ["title"]),
    ],
)
def test_schema_and_help_tell_what_to_write(
    serve: Serve, limit: str, told: str, required: list[str]
) -> None:
    call = serve(limit, Api({}))
    schemas = {}
    for operation in ("CreateTask", "UpdateTask"):
        _, schema = call("ticktick_write", "schema", {"op": operation})
        schemas[operation] = json.loads(schema)
        assert schemas[operation]["properties"]["content"]["description"].endswith(told)
        _, shown = call("ticktick_write", "help", {"search": operation})
        (described,) = [line for line in shown.splitlines() if line.startswith("    content: ")]
        assert described.endswith(told)
    assert schemas["CreateTask"]["required"] == required
    assert schemas["UpdateTask"]["required"] == ["taskId", "projectId"]


@pytest.mark.parametrize(("limit", "longest"), [("5", 5), ("0", 100)])
@pytest.mark.parametrize(
    ("operation", "params"),
    [
        ("GetToday", {"timeZone": "UTC"}),
        ("GetInbox", {}),
        ("GetProjectWithData", {"projectId": "inbox"}),
    ],
)
def test_lists_show_the_brief_or_null(
    serve: Serve, operation: str, params: dict[str, Any], limit: str, longest: int
) -> None:
    contents = ["<brief>\nmilk\n</brief>\nThe rest.", "no tag", "<brief> </brief>", f"<brief>{'x' * 101}</brief>"]
    due = {"dueDate": "2026-01-01T00:00:00.000+0000", "isAllDay": True}
    tasks = [{"id": f"t{i}", "content": content} | due for i, content in enumerate(contents)]
    tasks.append({"id": "t4"} | due)

    failed, text = serve(limit, inbox_only(tasks))("ticktick_read", operation, params)

    assert not failed, text
    answer = json.loads(text)
    rows = answer if operation == "GetToday" else answer["tasks"]
    shown = {row["id"]: row["brief"] for row in rows}
    assert shown == {"t0": "milk", "t1": None, "t2": None, "t3": f"{'x' * longest}...", "t4": None}
    assert all("content" not in row for row in rows)


def test_a_row_has_only_the_essential_fields() -> None:
    row = slim_task({
        "id": "abc123",
        "projectId": "proj1",
        "title": "Buy groceries",
        "status": 0,
        "priority": 3,
        "dueDate": "2026-03-06T00:00:00+0000",
        "tags": ["errands"],
        "parentId": "",
        "childIds": [],
        "content": "Full notes <brief>Weekly shop</brief> more text",
        "desc": "some desc",
        "items": [{"title": "Milk", "status": 0}],
        "reminders": ["TRIGGER:-PT15M"],
        "repeatFlag": "RRULE:FREQ=WEEKLY",
        "sortOrder": -1234567890,
        "etag": "abcdef",
        "modifiedTime": "2026-03-05T10:00:00+0000",
        "timeZone": "America/New_York",
        "isAllDay": True,
        "completedTime": "",
        "kind": "TEXT",
        "columnId": "col1",
        "startDate": "2026-03-05T00:00:00+0000",
    })
    assert row == {
        "id": "abc123",
        "projectId": "proj1",
        "title": "Buy groceries",
        "status": 0,
        "priority": 3,
        "dueDate": "2026-03-06T00:00:00+0000",
        "tags": ["errands"],
        "parentId": "",
        "childIds": [],
        "brief": "Weekly shop",
    }


def test_a_row_leaves_out_what_the_task_does_not_have() -> None:
    assert slim_task({"id": "x", "title": "Minimal", "status": 0}) == {
        "id": "x", "title": "Minimal", "status": 0, "brief": None,
    }
