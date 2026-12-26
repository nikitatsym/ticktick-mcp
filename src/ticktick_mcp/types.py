"""TypedDict shapes for TickTick API responses, and for the list views made from them.

The fields of a response are `NotRequired` — TickTick omits fields rather than
returning null, so the safe stance is "anything could be missing."
"""

from __future__ import annotations

from typing import NotRequired, Required, TypedDict


class ItemDict(TypedDict, total=False):
    """A checklist sub-item within a task."""
    id: NotRequired[str]
    title: NotRequired[str]
    status: NotRequired[int]


class TaskDict(TypedDict, total=False):
    """TickTick task as returned by the Open API."""
    id: NotRequired[str]
    projectId: NotRequired[str]
    title: NotRequired[str]
    content: NotRequired[str]
    desc: NotRequired[str]
    status: NotRequired[int]
    priority: NotRequired[int]
    startDate: NotRequired[str]
    dueDate: NotRequired[str]
    isAllDay: NotRequired[bool]
    timeZone: NotRequired[str]
    tags: NotRequired[list[str]]
    reminders: NotRequired[list[str]]
    repeatFlag: NotRequired[str]
    items: NotRequired[list[ItemDict]]
    parentId: NotRequired[str]
    childIds: NotRequired[list[str]]
    sortOrder: NotRequired[int]
    etag: NotRequired[str]
    modifiedTime: NotRequired[str]
    completedTime: NotRequired[str]
    kind: NotRequired[str]
    columnId: NotRequired[str]


class SlimTaskDict(TypedDict, total=False):
    """Compact task projection for list views; `brief` is the summary in the content."""
    id: NotRequired[str]
    projectId: NotRequired[str]
    title: NotRequired[str]
    status: NotRequired[int]
    priority: NotRequired[int]
    dueDate: NotRequired[str]
    tags: NotRequired[list[str]]
    parentId: NotRequired[str]
    childIds: NotRequired[list[str]]
    brief: Required[str | None]


class ProjectDict(TypedDict, total=False):
    """TickTick project as returned by the Open API."""
    id: NotRequired[str]
    name: NotRequired[str]
    color: NotRequired[str]
    viewMode: NotRequired[str]
    kind: NotRequired[str]
    closed: NotRequired[bool]
    groupId: NotRequired[str]
    sortOrder: NotRequired[int]
    permission: NotRequired[str]


class ProjectDataDict(TypedDict, total=False):
    """`/project/{id}/data` response shape: project + tasks + columns."""
    project: NotRequired[ProjectDict]
    tasks: NotRequired[list[TaskDict]]
    columns: NotRequired[list[dict[str, object]]]


class SlimProjectDataDict(TypedDict, total=False):
    """`ProjectDataDict` with its tasks as a list view."""
    project: NotRequired[ProjectDict]
    tasks: NotRequired[list[SlimTaskDict]]
    columns: NotRequired[list[dict[str, object]]]
