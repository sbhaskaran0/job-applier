"""Live agent edit (the sparkle button): a one-shot, read-only Claude query
that rewrites one part of a draft or document and streams it into the page.

Deliberately NOT the chat session: a sparkle edit must never collide with a
running chat turn or the chat's browser lock. Each request spawns its own
short-lived ClaudeSDKClient pinned to Opus, with the answer-crafter rules as
its system prompt and ONLY the read-only job-applier tools allowed (anything
else is denied by `can_use_tool`). Context the user ticked in the editor
(posting, background.md, stories.md, template, voice samples, answer history)
is inlined into the prompt so most edits need no tool call at all.

Server-sent events (POST, so the client reads them with fetch + a stream
reader, not EventSource):
    start  {}
    delta  {"text"}            append to the streamed preview
    reset  {}                  the agent is about to call a tool: discard
                               any preamble streamed so far
    tool   {"name"}
    done   {"text", "draft"?, "lint"}   drafts: a new agent version was saved
    error  {"message", "draft"?}
Stopping = the client aborts the fetch; nothing is saved.
"""

import json
import re
import sys

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from src import config, data as appdata, drafts, profiles, store, tailor

from . import chat

router = APIRouter(prefix="/api")

READ_ONLY_TOOLS = ("search_context", "search_history", "get_cover_letter_examples",
                   "get_profile_field", "lint_text", "get_posting")
_ALLOWED = {f"mcp__job-applier__{t}" for t in READ_ONLY_TOOLS} | {"ToolSearch"}

_SOURCE_CAP = 12000      # chars per inlined source
_OUTPUT_CONTRACT = """

## Output contract for this edit (overrides anything above about output shape)

You are editing ONE part of a document inside the user's editor. Your reply is
streamed straight into the page, so:
- Use tools first if you need them, silently. Then reply with ONLY the
  replacement text for the target: no preamble, no explanation, no quotes, no
  Markdown code fences, no labels.
- Keep the user's voice and every fact they wrote. Never invent facts.
- No em dashes, en dashes or double hyphens. No parenthetical asides.
- Cover letters: never type a letterhead (name, contact lines, date)."""


class AssistBody(BaseModel):
    instruction: str
    target: dict = {"whole": True}   # {"paragraph": n} | {"essay_key": k} |
    #                                   {"whole": true} | {"document": true}
    base_version: int | None = None
    sources: list[str] = []          # posting|background|stories|template|voice|history
    text: str | None = None          # documents: the current editor text


def _crafter_rules() -> str:
    path = config.BASE_DIR / ".claude" / "agents" / "answer-crafter.md"
    try:
        body = path.read_text(encoding="utf-8")
    except OSError:
        return "You draft application text in the applicant's own voice."
    body = re.sub(r"^---.*?---\s*", "", body, flags=re.S)
    idx = body.find("## Rules")
    return body[idx:] if idx >= 0 else body


def _read_ctx(name: str) -> str:
    p = config.CONTEXT_DIR / name
    try:
        return p.read_text(encoding="utf-8", errors="replace")[:_SOURCE_CAP]
    except OSError:
        return ""


def _sources_block(sources: list, job: dict | None, essay_label: str = "") -> str:
    parts = []
    if "posting" in sources and job and job.get("url"):
        try:
            jd = store.posting_description(job["url"]) \
                if config.POSTINGS_DB_PATH.exists() else ""
        except Exception:  # noqa: BLE001
            jd = ""
        parts.append(("Job posting", jd[:_SOURCE_CAP] if jd else
                      f"(not cached: call get_posting with {job['url']})"))
    if "background" in sources:
        parts.append(("background.md", _read_ctx("background.md")))
    if "stories" in sources:
        parts.append(("stories.md", _read_ctx("stories.md")))
    if "template" in sources:
        parts.append(("cover_letter_template.md", _read_ctx("cover_letter_template.md")))
    if "voice" in sources:
        ex = tailor.cover_letter_examples()
        voice = "\n\n---\n\n".join(i["text"] for i in
                                   (ex["cover_letters"] + ex["writing_samples"])[:3])
        parts.append(("Voice samples (the user's own writing)", voice[:_SOURCE_CAP]))
    if "history" in sources and essay_label:
        rows = [r for r in appdata.search_history(essay_label, 8)
                if len(r["answer"]) > appdata.SHORT_ANSWER_CHARS][:3]
        parts.append(("Past answers to similar questions",
                      "\n\n---\n\n".join(f"Q: {r['question']}\nA: {r['answer']}"
                                         for r in rows)))
    return "\n\n".join(f"### {title}\n{body.strip() or '(empty)'}"
                       for title, body in parts)


def _clean_output(text: str) -> str:
    t = (text or "").strip()
    t = re.sub(r"^```[a-z]*\n|\n```$", "", t).strip()
    if len(t) > 1 and t[0] == t[-1] == '"':
        t = t[1:-1].strip()
    return t


def _sse(event: str, payload: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"


async def _run_agent(prompt: str, system_prompt: str):
    """Yield ("delta", text) / ("reset", None) / ("tool", name) and finally
    ("final", text)."""
    from claude_agent_sdk import (AssistantMessage, ClaudeAgentOptions,
                                  ClaudeSDKClient, PermissionResultAllow,
                                  PermissionResultDeny, ResultMessage, TextBlock,
                                  ToolUseBlock)
    from claude_agent_sdk.types import StreamEvent

    async def can_use_tool(name, _input, _ctx):
        if name in _ALLOWED:
            return PermissionResultAllow()
        return PermissionResultDeny(message="read-only edit: tool not allowed")

    env = {}
    prof = profiles.active()
    if not prof.legacy:
        env["JOB_APPLIER_PROFILE"] = prof.profile_id
    options = ClaudeAgentOptions(
        cwd=str(config.BASE_DIR), model="opus", system_prompt=system_prompt,
        mcp_servers={"job-applier": {"type": "stdio", "command": sys.executable,
                                     "args": ["-m", "src.mcp_server"], "env": env}},
        strict_mcp_config=True, tools=["ToolSearch"], allowed_tools=sorted(_ALLOWED),
        can_use_tool=can_use_tool, setting_sources=["user"],
        include_partial_messages=True, max_turns=8, cli_path=chat.find_cli(),
        max_buffer_size=chat.MAX_SDK_MESSAGE_BYTES)
    client = ClaudeSDKClient(options=options)
    buf, last_text, streamed = "", "", False
    try:
        async with chat._connect_lock:
            await client.connect()
        await client.query(prompt)
        async for msg in client.receive_response():
            if isinstance(msg, StreamEvent):
                ev = msg.event or {}
                if ev.get("type") == "content_block_start" and \
                        (ev.get("content_block") or {}).get("type") == "tool_use":
                    buf = ""
                    yield "reset", None
                elif ev.get("type") == "content_block_delta":
                    delta = ev.get("delta") or {}
                    if delta.get("type") == "text_delta" and delta.get("text"):
                        streamed = True
                        buf += delta["text"]
                        yield "delta", delta["text"]
            elif isinstance(msg, AssistantMessage):
                texts = [b.text for b in msg.content if isinstance(b, TextBlock)]
                tools = [b for b in msg.content if isinstance(b, ToolUseBlock)]
                for t in tools:
                    yield "tool", t.name.replace("mcp__job-applier__", "")
                if tools:
                    last_text = ""
                    if not streamed:
                        yield "reset", None
                elif texts:
                    last_text = "".join(texts)
                    if not streamed:  # SDK without partial messages
                        yield "delta", last_text
            elif isinstance(msg, ResultMessage):
                if msg.is_error:
                    raise RuntimeError(msg.result or "the agent run failed")
        yield "final", _clean_output(buf if streamed else last_text)
    finally:
        try:
            await client.disconnect()
        except Exception:  # noqa: BLE001
            pass


def _target_for(kind: str, content: dict, target: dict):
    """(label for the prompt, current target text, essay dict or None)."""
    if "essay_key" in target:
        essay = next((e for e in content.get("essays", [])
                      if e["key"] == target["essay_key"]), None)
        if essay is None:
            raise HTTPException(404, "no such question in this draft")
        limit = f" (limit {essay['limit_words']} words)" if essay.get("limit_words") else ""
        return f'the answer to "{essay["label"]}"{limit}', essay["text"], essay
    text = content.get("text", "") if kind == "cover_letter" else content.get("markdown", "")
    if "paragraph" in target:
        n = int(target["paragraph"])
        bl = drafts.blocks(text)
        if not 1 <= n <= len(bl) + 1:
            raise HTTPException(400, f"no paragraph {n}")
        cur = bl[n - 1] if n <= len(bl) else ""
        return f"paragraph {n} of this {kind.replace('_', ' ')}", cur, None
    return f"the whole {kind.replace('_', ' ')}", text, None


def _apply(kind: str, content: dict, target: dict, new: str) -> dict:
    c = json.loads(json.dumps(content))
    if "essay_key" in target:
        for e in c.get("essays", []):
            if e["key"] == target["essay_key"]:
                e["text"], e["source"] = new, "agent_edit"
        return c
    field = "text" if kind == "cover_letter" else "markdown"
    if "paragraph" in target:
        bl = drafts.blocks(c.get(field, ""))
        n = int(target["paragraph"])
        if n <= len(bl):
            bl[n - 1] = new
        else:
            bl.append(new)
        c[field] = "\n\n".join(b for b in bl if b.strip())
    else:
        c[field] = new
    return c


def _prompt(instruction: str, label: str, current: str, whole: str,
            sources: str) -> str:
    out = [f"Instruction from the user: {instruction.strip()}",
           f"\nTarget: {label}.",
           "\nCurrent target text:\n<<<\n" + (current or "(empty)") + "\n>>>"]
    if whole and whole != current:
        out.append("\nThe full document, for context only (rewrite ONLY the "
                   "target):\n<<<\n" + whole[:20000] + "\n>>>")
    if sources:
        out.append("\nSources the user selected:\n" + sources)
    return "\n".join(out)


@router.post("/drafts/{draft_id}/assist")
async def draft_assist(draft_id: str, body: AssistBody):
    try:
        d = drafts.get(draft_id)
        drafts._check_writable(d)
    except drafts.DraftError as e:
        raise HTTPException(404 if isinstance(e, drafts.DraftNotFound) else 400, str(e))
    kind = d["kind"]
    if kind not in ("cover_letter", "answers", "note"):
        raise HTTPException(400, f"live editing is not available for {kind}")
    base = body.base_version or d["current_version"]
    content = drafts.current_content(d)
    label, current, essay = _target_for(kind, content, body.target)
    whole = content.get("text") or content.get("markdown") or ""
    prompt = _prompt(body.instruction, label, current, whole,
                     _sources_block(body.sources, d.get("job"),
                                    essay["label"] if essay else ""))
    system = _crafter_rules() + _OUTPUT_CONTRACT

    async def gen():
        yield _sse("start", {})
        final = ""
        try:
            async for ev, val in _run_agent(prompt, system):
                if ev == "delta":
                    yield _sse("delta", {"text": val})
                elif ev == "reset":
                    yield _sse("reset", {})
                elif ev == "tool":
                    yield _sse("tool", {"name": val})
                elif ev == "final":
                    final = val
        except Exception as e:  # noqa: BLE001
            yield _sse("error", {"message": f"The agent edit failed: {e}"})
            return
        if not final:
            yield _sse("error", {"message": "The agent returned no text."})
            return
        new_content = _apply(kind, content, body.target, final)
        lint = (tailor.lint_cover_letter(new_content["text"],
                                         posting_company=(d.get("job") or {}).get("company", ""))
                if kind == "cover_letter" else tailor.lint_text(final, "answer"))
        try:
            saved = drafts.append_agent_version(draft_id, base, new_content,
                                                note=body.instruction.strip()[:200])
        except drafts.DraftConflict as e:
            yield _sse("error", {"message": str(e), "draft": e.draft})
            return
        except drafts.DraftError as e:
            yield _sse("error", {"message": str(e)})
            return
        yield _sse("done", {"text": final, "draft": saved, "lint": lint,
                            "previous_version": base})

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache",
                                      "X-Accel-Buffering": "no"})


@router.post("/documents/{name}/assist")
async def document_assist(name: str, body: AssistBody):
    """Same agent edit for a context document. Nothing is written server-side:
    the client applies the streamed text and Keep saves it via PUT."""
    from .drafts_api import _doc_path
    p = _doc_path(name)
    if p.suffix.lower() not in (".md", ".txt"):
        raise HTTPException(400, "only .md and .txt documents can be edited")
    whole = body.text if body.text is not None else (
        p.read_text(encoding="utf-8", errors="replace") if p.exists() else "")
    content = {"markdown": whole}
    label, current, _ = _target_for("note", content, body.target)
    label = label.replace("note", f"document {name}")
    prompt = _prompt(body.instruction, label, current, whole,
                     _sources_block(body.sources, None))
    system = _crafter_rules() + _OUTPUT_CONTRACT + (
        "\n- This is a Markdown document in the user's knowledge base: "
        "Markdown formatting is fine." if p.suffix.lower() == ".md" else "")

    async def gen():
        yield _sse("start", {})
        final = ""
        try:
            async for ev, val in _run_agent(prompt, system):
                if ev in ("delta",):
                    yield _sse("delta", {"text": val})
                elif ev == "reset":
                    yield _sse("reset", {})
                elif ev == "tool":
                    yield _sse("tool", {"name": val})
                elif ev == "final":
                    final = val
        except Exception as e:  # noqa: BLE001
            yield _sse("error", {"message": f"The agent edit failed: {e}"})
            return
        if not final:
            yield _sse("error", {"message": "The agent returned no text."})
            return
        new = _apply("note", content, body.target, final)["markdown"]
        yield _sse("done", {"text": final, "content": new,
                            "lint": tailor.lint_text(final, "answer")})

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache",
                                      "X-Accel-Buffering": "no"})
