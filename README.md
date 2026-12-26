# TickTick MCP Server

MCP server for [TickTick](https://ticktick.com) task manager. Create, update,
complete, and delete tasks and projects with support for subtasks,
priorities, tags, reminders, and recurrence — from Claude, MetaMCP, or any
MCP client.

## Features

- Tasks, projects, and the Inbox
- **Risk-graded meta-tools** (`ticktick_read` / `ticktick_write` / `ticktick_delete`) — agents pick a tool surface by side-effect kind
- Pydantic param validation with `extra='forbid'` — unknown keys, missing required fields, and wrong types fail loudly
- Per-op `operation='schema'` returning a full JSON Schema; `operation='help'` with substring search (`params={'search':'X'}`)
- Summaries in lists: the content of a task has a `<brief>summary</brief>`, and lists show it
- Fail-fast on the API's silent-drop trap: `isAllDay` must be passed explicitly when changing `reminders`/`startDate`/`dueDate`
- Liveness guard on writes - UpdateTask/CompleteTask/MoveTask refuse a task that is provably in TickTick's trash (writes to trashed tasks silently vanish); completed tasks cannot be verified and pass unchecked
- Explicit timezone contract - any operation where a zone matters takes an explicit timeZone parameter; no env or system fallback
- Zero-config install via `uvx`

## Quick Start

Go to the **[setup page](https://nikitatsym.github.io/ticktick-mcp/)** — it
walks you through creating a TickTick app, authorizing, and generating the
ready-to-paste MCP config.

Works with Claude Desktop, MetaMCP, Cursor, and any MCP client that supports
stdio servers. For Claude Code global config on macOS: `~/.claude.json` →
`"mcpServers"`.

### Manual config

```json
{
  "mcpServers": {
    "ticktick": {
      "command": "uvx",
      "args": ["--python", "3.14", "--refresh", "--extra-index-url", "https://nikitatsym.github.io/ticktick-mcp/simple", "ticktick-mcp"],
      "env": {
        "TICKTICK_CLIENT_ID": "YOUR_CLIENT_ID",
        "TICKTICK_CLIENT_SECRET": "YOUR_CLIENT_SECRET",
        "TICKTICK_ACCESS_TOKEN": "YOUR_ACCESS_TOKEN"
      }
    }
  }
}
```

Requires [uv](https://docs.astral.sh/uv/getting-started/installation/). Keep
`--python 3.14`: with an older Python uv installs an old release and does not
say so.

### HTTP

`ticktick-mcp --http` serves streamable HTTP at `http://127.0.0.1:8000/mcp` (`--host`, `--port`) instead of stdio, same environment variables. No authentication: put a gateway in front.

The package can also be imported: `mcp`, `Settings`, `TickTickClient`, and `client_var` (a `ContextVar` the host sets per request) let one process serve several instances.

## Configuration

| Variable | Required | Default | Description |
|---|---|---|---|
| `TICKTICK_CLIENT_ID` | Yes | — | OAuth client id from `developer.ticktick.com`. |
| `TICKTICK_CLIENT_SECRET` | Yes | — | OAuth client secret. |
| `TICKTICK_ACCESS_TOKEN` | Yes | — | Bearer token issued by the OAuth flow. The setup page generates this for you. |
| `MCP_BRIEF_MAX` | No | `100` | The most characters of a [`<brief>` summary](#summaries). With `0` no content needs one. |

The server checks the token at startup with one authenticated request
(`GET /project`) and refuses to start if it is missing or rejected, printing
the failing request. A broken credential never waits for the first tool call.

## Tool Groups

Operations are exposed through risk-graded meta-tools — one tool surface per
scope, dispatched via `operation` + `params`.

| Meta-tool | Scope | Operations |
|---|---|---|
| `ticktick_read` | GET, safe / read-only | `GetToday`, `GetInbox`, `GetInboxId`, `ListProjects`, `GetProject`, `GetProjectWithData`, `GetTask` |
| `ticktick_write` | Create + update | `CreateTask`, `UpdateTask`, `MoveTask`, `CompleteTask`, `CreateProject`, `UpdateProject` |
| `ticktick_delete` | Destructive | `DeleteTask`, `DeleteProject` |

`MoveTask` moves a task between projects as copy+delete (the API has no move);
the copy gets a new id, returned in the result. The original is deleted only if
`content` and `desc` of the copy are the same; otherwise the error names both tasks.

`GetToday` takes a required `timeZone` - "today" is computed in that zone.

Each meta-tool takes `operation` (PascalCase op name, or `help` / `schema`)
plus a `params` dict:

```
ticktick_read(operation="help")                                                  # list every op in this group
ticktick_read(operation="help", params={"search": "today"})                      # filter by substring; surfaces cross-group hits
ticktick_read(operation="schema", params={"op": "GetTask"})                      # full JSON Schema for one op
ticktick_read(operation="GetTask", params={"projectId": "p1", "taskId": "t1"})   # invoke

ticktick_write(operation="CreateTask", params={"title": "Buy milk", "content": "<brief>2 l for the cake</brief>"})
ticktick_delete(operation="DeleteTask", params={"projectId": "p1", "taskId": "t1"})
```

Params are validated strictly via Pydantic: unknown keys, wrong types, and
missing required fields fail the tool call with field-level detail and a
pointer to `operation='schema'`. Every expected failure (bad params, unknown
operation, TickTick API error, transport failure) comes back as a failed tool
result carrying its cause, with credentials and query values redacted.

## Important semantics

### Summaries

`GetToday`, `GetInbox` and `GetProjectWithData` do not return the content of the
tasks. They show the `<brief>summary</brief>` in it as `brief`, or `null` if there
is none; `GetTask` returns the whole content. So `CreateTask` needs content with
the tag, and `UpdateTask` needs the tag when it changes the content:

```json
{"title": "Q1 plan", "content": "<brief>Outline Q1 OKRs</brief>\nFull notes..."}
```

`UpdateTask` replaces the whole content, so to change only the summary, pass the
rest of the text too.

`MCP_BRIEF_MAX` limits the length of a summary, counted as one line. Of a longer
one, which a person has written in TickTick, lists show that many characters and
`...`. With `0` no content needs a summary, but lists still show those that are
there, up to 100 characters.

### Timezone semantics

When a task date carries a time of day (`YYYY-MM-DDTHH:MM[:SS]`) the wrapper
needs an IANA timezone to normalize it, and `GetToday` needs one to compute
day boundaries. There is exactly one source: the `timeZone` parameter of
the call. There is no environment or system fallback - a missing zone is
an error, so every applied zone is an explicit decision by the caller.
Date-only values (`YYYY-MM-DD`) are all-day and need no zone. Manual UTC
offsets (`+0300`, `Z`) are rejected - pass local time plus `timeZone`.

### `isAllDay` and reminder triggers

TickTick reminder triggers are iCal duration strings whose shape depends on
whether the task is all-day or timed:

| Task mode | Trigger shape | Example |
|---|---|---|
| All-day (`isAllDay=true`) | positive offset from midnight | `TRIGGER:PT9H` = 9am |
| Timed (`isAllDay=false`) | negative offset from event | `TRIGGER:-PT5M` = 5min before |

`UpdateTask` requires `isAllDay` to be passed **explicitly** when changing
`reminders`, `startDate`, or `dueDate` — the TickTick API silently drops
`isAllDay` if you omit it on a partial update, which causes the mode (and
therefore the reminder interpretation) to flip. The wrapper rejects the call
with an error before it reaches the API.

`CreateTask` infers `isAllDay` from the date shape: date-only
(`YYYY-MM-DD`) implies all-day; date+time implies timed. Pass `isAllDay`
explicitly to override or when there's no date.

## Development

```bash
python3 dev.py check   # lint (ruff, mypy, tackbox) + tests; the pre-commit and CI gate
python3 dev.py lint
python3 dev.py test
python3 dev.py hook    # install the tracked pre-commit hook
```

`src/` is type-checked under `mypy --strict`. The two intentionally dynamic
surfaces (`server.py::_build_params_model`, `_coerce_call`) use explicit
typed escape hatches (`Any`, `Callable[..., Any]`, `cast`); no `# type: ignore`
is allowed.

## License

[MIT](LICENSE) — [GitHub](https://github.com/nikitatsym/ticktick-mcp)
