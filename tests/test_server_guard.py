"""server/guard.py: other sites cannot use the app, and the chat agent keeps
to the tools and files the apply skills need."""

import asyncio
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi import FastAPI, WebSocket
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from src import clouddb, config
from server import guard


@pytest.fixture
def app():
    app = FastAPI()
    app.add_middleware(guard.LocalOnly)

    @app.post("/api/x")
    def x():
        return "ok"

    @app.websocket("/ws/chat")
    async def ws(ws: WebSocket):
        await ws.accept()
        await ws.send_text("ready")
    return app


@pytest.mark.parametrize("host, origin, ok", [
    ("localhost:8765", "http://localhost:8765", True),
    ("127.0.0.1:8765", "http://localhost:5173", True),      # Vite in development
    ("localhost:8765", None, True),                         # scripts, plain page loads
    ("localhost:8765", "https://evil.test", False),
    ("localhost:8765", "null", False),                      # sandboxed frames
    ("localhost:8765", "http://localhost.evil.test", False),
    ("evil.test", "http://evil.test", False),               # DNS rebinding
])
def test_only_this_app_is_answered(app, host, origin, ok):
    headers = {"host": host, **({"origin": origin} if origin else {})}
    client = TestClient(app)
    assert client.post("/api/x", headers=headers).status_code == (200 if ok else 403)
    if ok:
        with client.websocket_connect("/ws/chat", headers=headers) as ws:
            assert ws.receive_text() == "ready"
    else:
        with pytest.raises(WebSocketDisconnect):
            with client.websocket_connect("/ws/chat", headers=headers):
                pass


def test_the_real_app_is_guarded():
    from server.app import app
    assert app.user_middleware[0].cls is guard.LocalOnly


def test_chat_agent_tools(profile, monkeypatch):
    monkeypatch.delenv("APPLYER_CHAT_FULL_ACCESS", raising=False)
    root, base = profile.root, config.BASE_DIR
    for name, args in (
            ("mcp__job-applier__fill_many", {}), ("Skill", {"skill": "find-jobs"}), ("Agent", {}),
            ("mcp__claude_ai_Gmail__search_threads", {}),
            ("Read", {"file_path": str(base / ".claude/skills/find-jobs/SKILL.md")}),
            ("Read", {"file_path": "docs/data-model.md"}),
            ("Write", {"file_path": str(root / "data/prep/x.md")}),
            ("Grep", {"path": str(root / "context")})):
        assert guard.check_tool(name, args) is None, (name, args)
    for name, args in (
            ("Bash", {"command": "ls"}), ("PowerShell", {}), ("WebFetch", {}), ("Monitor", {}),
            ("mcp__claude_ai_Gmail__send_message", {}),
            ("Read", {"file_path": str(base / ".env")}),
            ("Read", {"file_path": str(root / "secrets/credentials.yaml")}),
            ("Read", {"file_path": str(root / "eeo.yaml")}),
            ("Read", {"file_path": str(root / "data/../secrets/credentials.yaml")}),
            ("Read", {"file_path": str(base.parent / "other/notes.txt")}),
            ("Write", {"file_path": str(base / "src/data.py")}),
            ("Edit", {"file_path": str(base / ".claude/settings.json")}),
            ("Grep", {}), ("Grep", {"path": str(root)})):
        assert guard.check_tool(name, args), (name, args)
    monkeypatch.setenv("APPLYER_CHAT_FULL_ACCESS", "1")
    assert guard.check_tool("Bash", {}) is None


def test_a_check_that_fails_denies():
    out = asyncio.run(guard.pre_tool_use({"tool_name": "Read", "tool_input": {"file_path": "\0"}}, None, None))
    assert out == {} or out["hookSpecificOutput"]["permissionDecision"] == "deny"
    out = asyncio.run(guard.pre_tool_use({"tool_name": "Read", "tool_input": "x"}, None, None))
    assert out["hookSpecificOutput"]["permissionDecision"] == "deny"


def test_tests_never_read_the_live_env_file(tmp_path, monkeypatch):
    env = tmp_path / ".env"
    env.write_text("JOB_APPLIER_DATASTORE=cloud\n", encoding="utf-8")
    monkeypatch.setattr(clouddb, "_ENV_PATH", env)
    monkeypatch.delenv("JOB_APPLIER_DATASTORE", raising=False)
    assert not clouddb.enabled()
    monkeypatch.setattr(clouddb, "_under_test", lambda: False)
    assert clouddb.enabled()
