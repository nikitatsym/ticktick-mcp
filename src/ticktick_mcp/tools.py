"""TickTick tool operations. All public functions are auto-registered as MCP tools.

Optional parameters default to `cast(T, UNSET)` so callers can distinguish
"omitted" from "explicit None". The cast keeps mypy strict happy — the visible
annotation is the real type (`str | None`, `list[str]`, ...) while the runtime
default is the sentinel that `prepare_task` strips first thing.
"""

from __future__ import annotations

from contextvars import ContextVar
from importlib.metadata import version
from typing import Annotated, Any, cast

import httpx
from mcp_plinth import brief_max, with_brief
from pydantic import Field

from .client import TickTickClient, TickTickError
from .prepare import (
    _TASK_API_FIELDS,
    _validate_timezone,
    prepare_project,
    prepare_task,
    slim_task,
    verify_response,
)
from .registry import ROOT, UNSET, Group, op
from .types import (
    ProjectDataDict,
    ProjectDict,
    SlimProjectDataDict,
    SlimTaskDict,
    TaskDict,
)

# Set per request by a host serving several TickTick instances from one process;
# unset in the plain single-instance server, which uses the module singleton below.
client_var: ContextVar[TickTickClient | None] = ContextVar("ticktick_client", default=None)
_client: TickTickClient | None = None


def _get_client() -> TickTickClient:
    global _client
    if (bound := client_var.get()) is not None:
        return bound
    if _client is None:
        _client = TickTickClient()
    return _client


def _assert_live(project_id: str, task_id: str) -> None:
    """Refuse writes to tasks that are provably in trash.

    TickTick serves trashed tasks on the direct GET path with bodies
    identical to live ones and silently accepts writes to them. The project
    listing contains only live uncompleted tasks, so an uncompleted task
    missing from it can only be trashed. Completed tasks are absent from
    the listing too and expose no trash signal at all - a status=2 body
    passes unverified.
    """
    data = _get_client().get_project_with_data(project_id)
    live = {t.get("id") for t in data.get("tasks") or []}
    if task_id in live:
        return
    task = _get_client().get_task(project_id, task_id)
    if task.get("status") != 2:
        raise ValueError(
            f"Task {task_id} is not live in project {project_id}: it is in "
            "trash (deleted, or moved to another project). Writes to "
            "trashed tasks vanish silently. Refresh ids with "
            "GetProjectWithData or GetToday."
        )


def _assert_same_texts(task_id: str, src: TaskDict, created: TaskDict, project_id: str) -> None:
    """Refuse to go on if the created copy does not hold the texts of task `src`.

    TickTick omits empty fields, so an absent text is an empty one - unless the
    source has it: then the answer may just not show it, and the copy is read.
    """
    def texts(task: TaskDict) -> dict[str, str]:
        return {"content": task.get("content") or "", "desc": task.get("desc") or ""}

    wanted = texts(src)
    both = f"copy {created['id']} already created in {project_id}; original {task_id} was NOT deleted"
    copy = created
    if any(text and created.get(name) is None for name, text in wanted.items()):
        try:
            copy = _get_client().get_task(project_id, created["id"])
        except (TickTickError, httpx.HTTPError, ValueError) as e:
            raise ValueError(f"{both}: the copy cannot be read to compare it: {type(e).__name__}: {e}") from e
    found = texts(copy)
    if changed := [name for name, text in wanted.items() if found[name] != text]:
        raise ValueError(f"{both}: {' and '.join(changed)} of the copy differs. Compare the two with GetTask.")


# ── Groups ───────────────────────────────────────────────────────────────────

_TIMEZONE_DESC = (
    "IANA timezone name (e.g. 'Europe/Berlin'). No fallback of any kind - "
    "the zone is never taken from env or the system."
)

_GROUP_USAGE = (
    "\n\n"
    # Column padding is sized for the RENDERED text: `$` disappears at render
    # time, so these lines look one char wide here and line up in the tool doc.
    "operation='$help'                        — list ops with parameter names + types.\n"
    "operation='$help' params={'search':'X'}  — same, filtered to ops whose name contains X (case-insensitive).\n"
    "operation='$schema'                      — JSON Schema for one op. params={'op': 'OpName'} or params={} to list op names.\n"
    "operation='<OpName>' params={...}       — invoke. Params validated strictly: "
    "unknown keys, wrong types, missing required → ValueError with field-level detail."
)

ticktick_read = Group(
    "ticktick_read",
    "Query TickTick data — safe, read-only." + _GROUP_USAGE,
)

ticktick_write = Group(
    "ticktick_write",
    "Create, update, or complete TickTick resources — non-destructive." + _GROUP_USAGE,
)

ticktick_delete = Group(
    "ticktick_delete",
    "Delete TickTick resources — destructive, irreversible." + _GROUP_USAGE,
)


# ── Standalone operation ─────────────────────────────────────────────────────


@op(ROOT)
def ticktick_version() -> dict[str, Any]:
    """Get the TickTick MCP server version and service status."""
    return {"mcp": version("ticktick-mcp"), "service": _get_client().check()}


# ── Read operations ──────────────────────────────────────────────────────────


@op(ticktick_read)
def get_today(
    timeZone: Annotated[str, Field(description="Day boundaries for 'today' are computed in this zone. " + _TIMEZONE_DESC)],
) -> list[SlimTaskDict]:
    """Get all uncompleted tasks due today in the given timezone, or earlier (overdue).

    Same as the 'Today' view in TickTick. Tasks are returned in slim form
    (id, projectId, title, status, priority, dueDate, tags, parentId,
    childIds, brief): brief is the <brief>summary</brief> in the content, or
    null if there is none. GetTask has the full body of a specific task.
    """
    tz = _validate_timezone(timeZone)
    return [slim_task(t) for t in _get_client().get_today_tasks(tz)]


@op(ticktick_read)
def get_inbox() -> SlimProjectDataDict:
    """Get the Inbox project with all its tasks. The Inbox is NOT included in ListProjects.

    The tasks are in slim form, as in GetToday: brief is the <brief>summary</brief>
    in the content, or null if there is none. GetTask has the content.
    """
    return _slim_project_data(_get_client().get_inbox_with_data())


@op(ticktick_read)
def get_inbox_id() -> dict[str, str]:
    """Get the Inbox project ID."""
    return {"inboxId": _get_client().get_inbox_id()}


@op(ticktick_read)
def list_projects() -> list[ProjectDict]:
    """List all TickTick projects (task lists). Does NOT include the Inbox — use GetInbox for that."""
    return _get_client().list_projects()


@op(ticktick_read)
def get_project(
    projectId: Annotated[str, Field(description="Project ID returned by ListProjects.")],
) -> ProjectDict:
    """Get a TickTick project by ID."""
    return _get_client().get_project(projectId)


@op(ticktick_read)
def get_project_with_data(
    projectId: Annotated[str, Field(description="Project ID returned by ListProjects.")],
) -> SlimProjectDataDict:
    """Get a TickTick project with all its tasks and columns. For inbox tasks, use GetInbox.

    The tasks are in slim form, as in GetToday: brief is the <brief>summary</brief>
    in the content, or null if there is none. GetTask has the content.
    """
    return _slim_project_data(_get_client().get_project_with_data(projectId))


def _slim_project_data(data: ProjectDataDict) -> SlimProjectDataDict:
    out: dict[str, Any] = dict(data)
    if "tasks" in data:
        out["tasks"] = [slim_task(t) for t in data["tasks"] or []]
    return cast(SlimProjectDataDict, out)


@op(ticktick_read)
def get_task(
    projectId: Annotated[str, Field(description="Project ID — Inbox tasks use the inbox id from GetInboxId.")],
    taskId: Annotated[str, Field(description="Task ID.")],
) -> TaskDict:
    """Get a specific task by project ID and task ID.

    A successful GetTask does not prove the task is live: TickTick serves
    trashed tasks on this path with bodies identical to live ones. Listings
    (GetProjectWithData, GetToday, GetInbox) contain only live tasks.
    """
    return _get_client().get_task(projectId, taskId)


# ── Write operations ─────────────────────────────────────────────────────────

# With the default `...` a parameter is required.
_NEW_CONTENT = cast(str, ... if brief_max() else UNSET)


@op(ticktick_write)
def create_task(
    title: Annotated[str, Field(description="Task title.")],
    projectId: Annotated[str | None, Field(description="Target project ID. Omit to put the task in Inbox.")] = cast(str | None, UNSET),
    content: Annotated[str, with_brief("Long-form body.")] = _NEW_CONTENT,
    desc: Annotated[str | None, Field(description="Short note for checklist-style tasks (TickTick 'Notes' field).")] = cast(str | None, UNSET),
    startDate: Annotated[str | None, Field(description=(
        "YYYY-MM-DD (all-day) or YYYY-MM-DDTHH:MM[:SS] (local time). "
        "Manual offsets like '+0300' / 'Z' are rejected."
    ))] = cast(str | None, UNSET),
    dueDate: Annotated[str | None, Field(description=(
        "YYYY-MM-DD (all-day) or YYYY-MM-DDTHH:MM[:SS] (local time). "
        "Manual offsets like '+0300' / 'Z' are rejected."
    ))] = cast(str | None, UNSET),
    isAllDay: Annotated[bool | None, Field(description=(
        "Whether the task is all-day. Inferred from date shape if omitted. "
        "When reminders are present, this MUST be set (explicit or inferable) — "
        "reminder trigger format depends on the mode (PT9H for all-day, -PT5M for timed)."
    ))] = cast(bool | None, UNSET),
    priority: Annotated[int | None, Field(description="0 = none, 1 = low, 3 = medium, 5 = high.")] = cast(int | None, UNSET),
    tags: Annotated[list[str] | None, Field(description="Tag names (auto-created if missing).")] = cast(list[str] | None, UNSET),
    timeZone: Annotated[str | None, Field(
        description="Required when startDate/dueDate has a time of day. " + _TIMEZONE_DESC
    )] = cast(str | None, UNSET),
    reminders: Annotated[list[str] | None, Field(description=(
        "iCal TRIGGER durations. All-day: positive offsets from midnight, "
        "e.g. ['TRIGGER:PT9H'] = 9am. Timed: negative offsets from event, "
        "e.g. ['TRIGGER:-PT5M'] = 5min before. Compound forms (-P1DT2H) ok."
    ))] = cast(list[str] | None, UNSET),
    repeatFlag: Annotated[str | None, Field(description="iCal RRULE, e.g. 'RRULE:FREQ=WEEKLY'.")] = cast(str | None, UNSET),
    items: Annotated[list[dict[str, Any]] | None, Field(description="Checklist sub-items, each {'title': str, 'status': 0|2}.")] = cast(list[dict[str, Any]] | None, UNSET),
) -> dict[str, Any]:
    """Create a new task.

    Time-of-day dates (HH:MM) require timeZone; date-only dates are all-day and need no zone.

    Reminders require isAllDay to be set or inferable. Triggers must match the
    mode: PT9H (all-day) vs -PT5M (timed). The wrapper validates fail-fast.
    """
    task = prepare_task(dict(locals()))
    result = _get_client().create_task(task)
    verify_response(task, result)
    return dict(result)


@op(ticktick_write)
def update_task(
    taskId: Annotated[str, Field(description="Task ID returned by GetTask / GetProjectWithData.")],
    projectId: Annotated[str, Field(description="Project ID of the task (Inbox tasks: the inbox id).")],
    title: Annotated[str | None, Field(description="New title.")] = cast(str | None, UNSET),
    content: Annotated[str | None, with_brief(
        "Replaces the whole body, so pass the text that stays too. null changes nothing."
    )] = cast(str | None, UNSET),
    desc: Annotated[str | None, Field(description="Replacement 'Notes' field.")] = cast(str | None, UNSET),
    startDate: Annotated[str | None, Field(description="YYYY-MM-DD or YYYY-MM-DDTHH:MM[:SS]. Manual offsets rejected.")] = cast(str | None, UNSET),
    dueDate: Annotated[str | None, Field(description="YYYY-MM-DD or YYYY-MM-DDTHH:MM[:SS]. Manual offsets rejected.")] = cast(str | None, UNSET),
    isAllDay: Annotated[bool | None, Field(description=(
        "MUST be passed explicitly when changing reminders/startDate/dueDate — "
        "the API silently drops it otherwise. PT9H for all-day, -PT5M for timed."
    ))] = cast(bool | None, UNSET),
    priority: Annotated[int | None, Field(description="0 = none, 1 = low, 3 = medium, 5 = high.")] = cast(int | None, UNSET),
    tags: Annotated[list[str] | None, Field(description="Replacement tag list.")] = cast(list[str] | None, UNSET),
    timeZone: Annotated[str | None, Field(
        description="Required when startDate/dueDate has a time of day. " + _TIMEZONE_DESC
    )] = cast(str | None, UNSET),
    reminders: Annotated[list[str] | None, Field(description=(
        "Replacement TRIGGER list. PT9H (positive) for all-day, -PT5M (negative) for timed. "
        "isAllDay must be passed explicitly alongside this to avoid silent drop."
    ))] = cast(list[str] | None, UNSET),
    repeatFlag: Annotated[str | None, Field(description="iCal RRULE, e.g. 'RRULE:FREQ=WEEKLY'.")] = cast(str | None, UNSET),
    items: Annotated[list[dict[str, Any]] | None, Field(description="Replacement checklist sub-items.")] = cast(list[dict[str, Any]] | None, UNSET),
) -> dict[str, Any]:
    """Update an existing task. Provide only the fields to change.

    When changing reminders/startDate/dueDate, isAllDay MUST be passed explicitly:
    the API silently drops it otherwise, and reminder trigger format depends on it.

    Time-of-day dates (HH:MM) require timeZone; date-only dates are all-day and need no zone.
    """
    _assert_live(projectId, taskId)
    task = prepare_task(dict(locals()), is_update=True)
    result = _get_client().update_task(taskId, task)
    verify_response(task, result)
    return dict(result)


@op(ticktick_write)
def move_task(
    taskId: Annotated[str, Field(description="Task ID to move.")],
    fromProjectId: Annotated[str, Field(description="Project the task is in now (Inbox tasks: the inbox id).")],
    toProjectId: Annotated[str, Field(description="Target project ID.")],
) -> dict[str, Any]:
    """Move a task to another project via copy+delete (the TickTick API has no move).

    The task gets a NEW id, returned in the result. Only fields readable via
    GetTask survive the move: comments, attachments, sort order, repeat
    progress, completed status, and parent/child links are lost. Checklist
    items survive. The copy is created in the target project, and its content
    and desc are compared, before the original is deleted, so a failure cannot
    lose the task. If they differ or cannot be read, or if deleting the original
    fails, the error names both tasks. The source must be live: moving a trashed
    task would resurrect it.
    """
    if fromProjectId == toProjectId:
        raise ValueError(
            f"fromProjectId and toProjectId are both {toProjectId!r}: the task is "
            "already in that project. No copy was made."
        )

    _assert_live(fromProjectId, taskId)
    src = _get_client().get_task(fromProjectId, taskId)
    # Bypass prepare_task: GetTask returns wire-format dates whose offsets _normalize_date rejects.
    payload = {k: v for k, v in src.items() if k in _TASK_API_FIELDS and v is not None}
    payload["projectId"] = toProjectId

    created = _get_client().create_task(payload)
    verify_response(payload, created)
    if created.get("projectId") != toProjectId:
        raise ValueError(
            f"copy {created.get('id')} landed in project {created.get('projectId')!r} "
            f"instead of {toProjectId!r}; the original {taskId} was NOT deleted."
        )
    _assert_same_texts(taskId, src, created, toProjectId)

    try:
        _get_client().delete_task(fromProjectId, taskId)
    except TickTickError as e:
        raise TickTickError(
            e.status, e.method, e.path,
            f"copy {created['id']} already created in {toProjectId}; "
            f"original {taskId} was NOT deleted: {e.body}",
        ) from e
    except httpx.HTTPError as e:
        raise ValueError(
            f"copy {created['id']} already created in {toProjectId}; it is not known whether "
            f"original {taskId} was deleted: {type(e).__name__}: {e}"
        ) from e
    return dict(created)


@op(ticktick_write)
def complete_task(
    projectId: Annotated[str, Field(description="Project ID of the task (Inbox tasks: the inbox id).")],
    taskId: Annotated[str, Field(description="Task ID.")],
) -> str:
    """Mark a task as completed."""
    _assert_live(projectId, taskId)
    _get_client().complete_task(projectId, taskId)
    return f"Task {taskId} marked as completed."


_ProjectColor = Annotated[str | None, Field(description="Hex color, e.g. '#FF0000'.")]
_ProjectViewMode = Annotated[str | None, Field(description="One of: 'list', 'kanban', 'timeline'.")]
_ProjectKind = Annotated[str | None, Field(description="One of: 'TASK', 'NOTE'.")]


@op(ticktick_write)
def create_project(
    name: Annotated[str, Field(description="Project name.")],
    color: _ProjectColor = cast(str | None, UNSET),
    viewMode: _ProjectViewMode = cast(str | None, UNSET),
    kind: _ProjectKind = cast(str | None, UNSET),
) -> ProjectDict:
    """Create a new TickTick project. viewMode: list, kanban, or timeline. kind: TASK or NOTE."""
    proj = prepare_project(dict(locals()))
    result = _get_client().create_project(proj)
    verify_response(proj, result)
    return result


@op(ticktick_write)
def update_project(
    projectId: Annotated[str, Field(description="Project ID.")],
    name: Annotated[str | None, Field(description="New project name.")] = cast(str | None, UNSET),
    color: _ProjectColor = cast(str | None, UNSET),
    viewMode: _ProjectViewMode = cast(str | None, UNSET),
    kind: _ProjectKind = cast(str | None, UNSET),
) -> ProjectDict:
    """Update an existing TickTick project. viewMode: list, kanban, or timeline. kind: TASK or NOTE."""
    proj = prepare_project(dict(locals()), is_update=True)
    result = _get_client().update_project(projectId, proj)
    verify_response(proj, result)
    return result


# ── Delete operations ────────────────────────────────────────────────────────


@op(ticktick_delete)
def delete_task(
    projectId: Annotated[str, Field(description="Project ID of the task (Inbox tasks: the inbox id).")],
    taskId: Annotated[str, Field(description="Task ID.")],
) -> str:
    """Delete a task from TickTick."""
    _get_client().delete_task(projectId, taskId)
    return f"Task {taskId} deleted."


@op(ticktick_delete)
def delete_project(
    projectId: Annotated[str, Field(description="Project ID.")],
) -> str:
    """Delete a TickTick project."""
    _get_client().delete_project(projectId)
    return f"Project {projectId} deleted."
