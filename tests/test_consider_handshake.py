"""Consider VC boards: the session handshake and loud failure.

Consider's search endpoint answers 412 INVALID_CSRF unless the POST carries
the session cookies from the board's /jobs page AND that page's csrfToken as
an x-csrf-token header. Before this was handled, consider_candidates broke
out of its loop on the 412 and returned an empty list, so every VC board
looked like a healthy source with no companies.

These tests pin: the handshake is made and its token and board id are used,
an expired session is renewed once, a board that cannot be read raises
(so gather_candidates records a source error) and a later-page failure keeps
what was already gathered. No network: httpx.MockTransport stands in.

Standalone, like the rest of tests/ -- `python tests/test_consider_handshake.py`.
"""

import asyncio
import json
import sys
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.providers import discovery as disc     # noqa: E402

BOARD = {"name": "fund", "url": "https://jobs.fund.test", "board_id": "from-yaml"}
PAGE = ('<html><script>window.serverInitialData = {"csrfToken":"tok-%d",'
        '"fixedBoard":"fund-real-id"};</script></html>')


def _job(slug):
    return {"applyUrl": f"https://jobs.ashbyhq.com/{slug}/abc",
            "companyName": slug.title(), "companyDomain": f"{slug}.com"}


class FakeBoard:
    """A Consider board: GET /jobs hands out a token, POST checks it."""

    def __init__(self, pages, expire_after=None, page_status=200, fail_page=None):
        self.pages = pages                  # list of job lists, one per page
        self.expire_after = expire_after    # POSTs before the session expires once
        self.page_status = page_status
        self.fail_page = fail_page          # 0-based page index that answers 500
        self.handshakes = 0
        self.posts = []                     # (token, board id, sequence)
        self.valid = None

    def handler(self, request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            assert request.url.path == "/jobs"
            if self.page_status != 200:
                return httpx.Response(self.page_status, text="nope")
            self.handshakes += 1
            self.valid = f"tok-{self.handshakes}"
            return httpx.Response(200, text=PAGE % self.handshakes)
        body = json.loads(request.content)
        token = request.headers.get("x-csrf-token")
        if self.expire_after is not None and len(self.posts) == self.expire_after:
            self.expire_after = None
            self.valid = "expired"
        if token != self.valid:
            return httpx.Response(412, json={"error": "INVALID_CSRF"})
        seq = (body.get("meta") or {}).get("sequence")
        self.posts.append((token, body["board"]["id"], seq))
        idx = int(seq) if seq else 0
        if self.fail_page == idx:
            return httpx.Response(500, text="boom")
        nxt = str(idx + 1) if idx + 1 < len(self.pages) else None
        return httpx.Response(200, json={"jobs": self.pages[idx],
                                         "meta": {"sequence": nxt}})


def _run(fake, board=BOARD, max_pages=200):
    async def go():
        async with httpx.AsyncClient(
                transport=httpx.MockTransport(fake.handler)) as client:
            return await disc.consider_candidates(client, board, max_pages)
    return asyncio.run(go())


def test_handshake_token_and_page_board_id_are_used():
    fake = FakeBoard([[_job("acme"), _job("acme")], [_job("globex")]])
    got = _run(fake)
    assert sorted(c["slug"] for c in got) == ["acme", "globex"], got
    assert fake.handshakes == 1
    # the page's own board id wins over the discovery.yaml guess
    assert [p[:2] for p in fake.posts] == [("tok-1", "fund-real-id")] * 2, fake.posts
    assert got[0]["source"] == "consider:fund" and got[0]["ats"] == "ashby"


def test_expired_session_is_renewed_once():
    fake = FakeBoard([[_job("acme")], [_job("globex")]], expire_after=1)
    got = _run(fake)
    assert sorted(c["slug"] for c in got) == ["acme", "globex"], got
    assert fake.handshakes == 2


def test_unreadable_board_raises_instead_of_returning_empty():
    for fake in (FakeBoard([[_job("acme")]], page_status=403),
                 FakeBoard([[_job("acme")]], fail_page=0)):
        try:
            _run(fake)
        except disc.ConsiderError:
            continue
        raise AssertionError("an unreadable board must raise ConsiderError")


def test_page_without_token_raises():
    def handler(request):
        return httpx.Response(200, text="<html>no bootstrap here</html>")

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
            return await disc.consider_candidates(c, BOARD)
    try:
        asyncio.run(go())
    except disc.ConsiderError:
        return
    raise AssertionError("a page with no csrfToken must raise ConsiderError")


def test_later_page_failure_keeps_what_was_gathered():
    fake = FakeBoard([[_job("acme")], [_job("globex")]], fail_page=1)
    got = _run(fake)
    assert [c["slug"] for c in got] == ["acme"], got


def test_timeout_after_first_page_keeps_what_was_gathered():
    """A VC board that times out mid-run (seen live on USV and Sequoia) keeps
    the companies from the pages already read; a timeout on page one raises."""
    fake = FakeBoard([[_job("acme")], [_job("globex")], [_job("initech")]])
    inner = fake.handler
    state = {"posts": 0}

    def flaky(request):
        if request.method == "POST":
            state["posts"] += 1
            if state["posts"] == 2:
                raise httpx.ReadTimeout("slow", request=request)   # retried
        return inner(request)

    fake.handler = flaky
    got = _run(fake)
    assert sorted(c["slug"] for c in got) == ["acme", "globex", "initech"], got

    dead = FakeBoard([[_job("acme")], [_job("globex")]])
    inner2 = dead.handler
    seen = {"posts": 0}

    def always_slow(request):
        if request.method == "POST":
            seen["posts"] += 1
            if seen["posts"] >= 2:
                raise httpx.ReadTimeout("slow", request=request)
        return inner2(request)

    dead.handler = always_slow
    got = _run(dead)
    assert [c["slug"] for c in got] == ["acme"], got

    def first_page_slow(request):
        if request.method == "POST":
            raise httpx.ReadTimeout("slow", request=request)
        return httpx.Response(200, text=PAGE % 1)

    async def go():
        async with httpx.AsyncClient(
                transport=httpx.MockTransport(first_page_slow)) as c:
            return await disc.consider_candidates(c, BOARD)
    try:
        asyncio.run(go())
    except httpx.ReadTimeout:
        return
    raise AssertionError("a timeout on the first page must raise")


def test_gather_records_a_source_error():
    """The whole point: a dead board is a reported error, not a silent zero."""
    fake = FakeBoard([[_job("acme")]], page_status=503)
    real = httpx.AsyncClient

    def patched(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(fake.handler)
        return real(*args, **kwargs)

    disc.httpx.AsyncClient = patched
    try:
        cands, errors = asyncio.run(disc.gather_candidates(
            {"consider_boards": [BOARD]}))
    finally:
        disc.httpx.AsyncClient = real
    assert cands == [], cands
    assert len(errors) == 1 and errors[0]["source"] == "consider:fund", errors
    assert "ConsiderError" in errors[0]["reason"], errors


if __name__ == "__main__":
    failed = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print(f"ok   {name}")
            except Exception as exc:     # noqa: BLE001
                failed += 1
                print(f"FAIL {name}: {type(exc).__name__}: {exc}")
    sys.exit(1 if failed else 0)
