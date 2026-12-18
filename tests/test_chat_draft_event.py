"""The chat bridge turns create_draft / propose_revision tool results into a
small {"type": "draft"} WS message carrying ids only (server/chat.py)."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from server import chat  # noqa: E402


def test_create_draft_result_becomes_a_draft_event():
    content = [{"type": "text", "text": json.dumps(
        {"draft_id": "d_20261126_8f3a", "kind": "cover_letter", "status": "draft"})}]
    assert chat.draft_event("mcp__job-applier__create_draft", content) == {
        "type": "draft", "draft_id": "d_20261126_8f3a", "event": "created"}


def test_revision_result_and_fallback_id_scan():
    ev = chat.draft_event("mcp__job-applier__propose_revision",
                          "saved d_20261126_00ab as proposed")
    assert ev == {"type": "draft", "draft_id": "d_20261126_00ab", "event": "revised"}


def test_other_tools_and_errors_are_ignored():
    assert chat.draft_event("mcp__job-applier__get_draft", "d_20261126_8f3a") is None
    assert chat.draft_event("mcp__job-applier__create_draft",
                            "d_20261126_8f3a", is_error=True) is None
    assert chat.draft_event("mcp__job-applier__create_draft", "no id here") is None
