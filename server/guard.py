"""Who may talk to this server, and what its chat agent may do.

Two gaps from docs/standalone-deployment.md (S1/S3 and S2):

- `LocalOnly`: any web page the user has open can send requests to
  127.0.0.1, and browsers do not apply cross-origin rules to WebSockets, so a
  page could have driven the chat agent. Requests must name this machine in
  `Host` and, when a browser sends an `Origin`, come from this app.
- `check_tool`: the chat agent reads job postings and forms, which are
  untrusted text, and runs without permission prompts. It gets the tools the
  apply skills use, and files only where those skills need them. Development
  work belongs in a terminal session; APPLYER_CHAT_FULL_ACCESS=1 lifts this.
"""

import os
from pathlib import Path
from urllib.parse import urlsplit

from src import config, profiles

_LOCAL = {"localhost", "127.0.0.1", "::1"}


def _host_of(value: str) -> str:
    try:
        return (urlsplit(value if "//" in value else f"//{value}").hostname or "").lower()
    except ValueError:
        return ""


def allowed(host: str, origin: str | None) -> bool:
    """`origin` is None when the header is absent (not a browser page, or a
    plain same-site read, which other sites cannot see the answer to)."""
    return _host_of(host) in _LOCAL and (origin is None or _host_of(origin) in _LOCAL)


class LocalOnly:
    """ASGI middleware covering both HTTP and WebSocket requests."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "websocket"):
            return await self.app(scope, receive, send)
        headers = {k.lower(): v.decode("latin-1") for k, v in scope["headers"]}
        if allowed(headers.get(b"host", ""), headers.get(b"origin")):
            return await self.app(scope, receive, send)
        if scope["type"] == "websocket":
            await receive()
            return await send({"type": "websocket.close", "code": 1008})
        await send({"type": "http.response.start", "status": 403,
                    "headers": [(b"content-type", b"text/plain")]})
        await send({"type": "http.response.body", "body": b"This app only answers itself."})


# --------------------------------------------------------------------------- #
# the chat agent's tools
# --------------------------------------------------------------------------- #
_TOOLS = {"Skill", "Agent", "Task", "ToolSearch", "TodoWrite", "AskUserQuestion",
          "TaskCreate", "TaskUpdate", "TaskGet", "TaskList", "TaskOutput", "TaskStop",
          "SendMessage", "WebSearch"}
_SERVERS = ("mcp__job-applier__", "mcp__taskman__", "mcp__claude-in-chrome__")
_GMAIL_READS = ("search_threads", "get_thread", "get_message", "list_labels")
_READS = {"Read": "file_path", "NotebookRead": "notebook_path", "Glob": "path", "Grep": "path"}
_WRITES = {"Write": "file_path", "Edit": "file_path", "MultiEdit": "file_path"}


def _is_secret(path: Path) -> bool:
    names = [p.lower() for p in path.parts]
    return (path.name.lower().startswith(".env") or path.name.lower() == "eeo.yaml"
            or "secrets" in names or ".git" in names
            or path.is_relative_to(profiles.active().browser_dir.resolve()))


def check_tool(name: str, args: dict) -> str | None:
    """None when the call is fine, else the reason shown to the agent."""
    if os.environ.get("APPLYER_CHAT_FULL_ACCESS") == "1":
        return None
    if name in _TOOLS or name.startswith(_SERVERS):
        return None
    if "Gmail__" in name and name.rsplit("__", 1)[-1] in _GMAIL_READS:
        return None
    if name not in _READS and name not in _WRITES:
        return f"{name} is not available in the Applyer chat; use a terminal session"
    base = config.BASE_DIR.resolve()
    raw = str(args.get(_READS.get(name) or _WRITES[name]) or "")
    path = (base / raw).resolve()
    root = profiles.active().root.resolve()
    if _is_secret(path):
        return "that file holds private settings"
    if name in _WRITES:
        return None if path.is_relative_to(root) else \
            "the Applyer chat can only change files in the active profile's folder"
    # Claude Code parks oversized tool results here for the agent to read.
    sessions = Path.home() / ".claude" / "projects"
    if not any(path.is_relative_to(p) for p in (base, root, sessions)):
        return "that file is outside this project"
    if name == "Grep" and any(p.is_relative_to(path) for p in (base, root)):
        # A search over a folder that contains the private files would print them.
        return "search one folder inside the profile or the code (context/, docs/, src/ ...)"
    return None


async def pre_tool_use(data, _tool_use_id, _context) -> dict:
    """PreToolUse hook. It also runs for subagents, and unlike can_use_tool it
    is asked even when permission prompts are off."""
    try:
        reason = check_tool(data["tool_name"], data.get("tool_input") or {})
    except Exception as exc:
        reason = f"could not check this call ({type(exc).__name__})"
    if reason is None:
        return {}
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse",
                                   "permissionDecision": "deny",
                                   "permissionDecisionReason": reason}}
