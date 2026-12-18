"""Startup-discovery sources: enumerate candidate companies from company-list
feeds, then confirm each against the public ATS board APIs.

Three source kinds today (config: discovery.yaml):
  - **Published ATS slug lists** — open-source company -> board lists, parsed
    as untrusted data in providers/sluglists.py. Exact (ats, slug), but with no
    quality signal: a VC board naming the same board wins the attribution.
  - **YC directory** — the yc-oss mirror of YC's public company index. Gives a
    company name + website but no ATS slug, so we guess slug variants from the
    domain/name and probe all three ATSes (the JOB-26 board-sweep technique).
  - **Consider VC boards** — VC portfolio job boards powered by Consider
    (a16z, USV, …). Each job's applyUrl points at the company's REAL ATS, so the
    (ats, slug) falls out exactly — no guessing.
    The search call needs a session handshake first (see _consider_handshake).

A "probe" fetches a candidate's board via the existing watchlist fetchers and
counts roles passing the job_criteria baseline (store.count_board_baseline), so
a candidate's qualifying number is exactly what it would show once added to the
watchlist. Pure Python, LLM-free — same lane as src/refresh.py.
"""

import asyncio
import re
from urllib.parse import urlparse

import httpx

from .. import config
from . import sluglists
from . import watchlist as wl
from . import workday

_UA = "Mozilla/5.0 (compatible; job-applier-discovery/1.0)"
_TIMEOUT = httpx.Timeout(30.0)

YC_ALL = "https://yc-oss.github.io/api/companies/all.json"


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #
def _domain(url: str | None) -> str | None:
    if not url:
        return None
    host = urlparse(url if "//" in url else "https://" + url).hostname or ""
    return host.lower().removeprefix("www.") or None


def board_url(ats: str, slug: str) -> str:
    """A board URL add_company understands, reconstructed from (ats, slug)."""
    if ats == "greenhouse":
        return f"https://boards.greenhouse.io/{slug}"
    if ats == "ashby":
        return f"https://jobs.ashbyhq.com/{slug}"
    if ats == "lever":
        return f"https://jobs.lever.co/{slug}"
    if ats == "workday":
        # slug is "tenant:shard:site"; a malformed one should degrade to the
        # raw slug in the report rather than kill the whole discovery run.
        try:
            return workday.board_url(slug)
        except ValueError:
            return slug
    return slug


def _slug_variants(company: str | None, domain: str | None) -> list[str]:
    """High-probability ATS slug guesses for a company with no known board.
    Ordered most-likely-first; short-circuit probing stops at the first hit."""
    variants: list[str] = []
    if domain:
        variants.append(domain.split(".")[0])
    name = (company or "").lower()
    norm = re.sub(r"[^a-z0-9]", "", name)
    if norm:
        variants.append(norm)
    hyph = re.sub(r"[^a-z0-9]+", "-", name).strip("-")
    if hyph:
        variants.append(hyph)
    out: list[str] = []
    for v in variants:
        if v and len(v) >= 2 and v not in out:
            out.append(v)
    return out


# --------------------------------------------------------------------------- #
# source: YC directory
# --------------------------------------------------------------------------- #
async def yc_candidates(client: httpx.AsyncClient, cfg: dict) -> list[dict]:
    r = await client.get(YC_ALL)
    r.raise_for_status()
    hiring_only = cfg.get("hiring_only", True)
    min_team = cfg.get("min_team_size", 0) or 0
    statuses = set(cfg.get("statuses") or [])
    out = []
    for c in r.json():
        if hiring_only and not c.get("isHiring"):
            continue
        if min_team and (c.get("team_size") or 0) < min_team:
            continue
        if statuses and c.get("status") not in statuses:
            continue
        out.append({
            "source": "yc",
            "source_key": c.get("slug") or c.get("name"),
            "company": c.get("name"),
            "domain": _domain(c.get("website")),
            "ats": None, "slug": None,
        })
    return out


# --------------------------------------------------------------------------- #
# source: Consider VC portfolio boards
# --------------------------------------------------------------------------- #
class ConsiderError(Exception):
    """A Consider board could not be read. Raised, not swallowed: a board that
    answers nothing must show up in the run's source errors, never as a quiet
    zero-candidate source."""


_CONSIDER_CONCURRENCY = 1   # VC boards read at once (override: limits.consider_concurrency)
_CONSIDER_NET_RETRIES = 2   # timeouts/drops tolerated per board after page one

_CSRF_RE = re.compile(r'"csrfToken"\s*:\s*"([^"]+)"')
_FIXED_BOARD_RE = re.compile(r'"fixedBoard"\s*:\s*"([^"]+)"')


async def _consider_handshake(client: httpx.AsyncClient, base: str) -> tuple[str, str | None]:
    """Open a session on a Consider board: (csrf token, the board's own id).

    Since late 2026 the search endpoint answers 412 INVALID_CSRF unless the
    POST carries BOTH the session cookies set by the board's /jobs page and
    that page's csrfToken as an x-csrf-token header. The cookies land in the
    client's jar; the token and the board id (`fixedBoard`) are read from the
    page's inline bootstrap JSON."""
    r = await client.get(f"{base}/jobs")
    if r.status_code != 200:
        raise ConsiderError(f"board page HTTP {r.status_code}")
    token = _CSRF_RE.search(r.text)
    if not token:
        raise ConsiderError("no csrfToken on the board page")
    board = _FIXED_BOARD_RE.search(r.text)
    return token.group(1), (board.group(1) if board else None)


async def consider_candidates(client: httpx.AsyncClient, board: dict,
                              max_pages: int = 200) -> list[dict]:
    """Page a Consider board's jobs; resolve each job's applyUrl to (ats, slug).
    Deduped by (ats, slug) — one company appears once regardless of open-role
    count. Cursor pagination via meta.sequence.

    The board id comes from the page itself when it states one (ids are not
    guessable: Bessemer's is `bessemer-ventures`), else from discovery.yaml.
    Raises ConsiderError when the board cannot be read at all; a failure after
    some pages were read keeps what was gathered."""
    base = board["url"].rstrip("/")
    endpoint = f"{base}/api-boards/search-jobs"
    token, page_board_id = await _consider_handshake(client, base)
    board_id = page_board_id or board.get("board_id")
    if not board_id:
        raise ConsiderError("no board id on the page or in discovery.yaml")
    body_base = {"board": {"id": board_id, "isParent": True}, "query": {}}
    seen: dict[tuple, dict] = {}
    seq = None
    renewed = False
    net_retries = 0
    pages = 0
    while pages < max_pages:
        meta = {"size": 100}
        if seq:
            meta["sequence"] = seq
        try:
            r = await client.post(endpoint, json={**body_base, "meta": meta},
                                  headers={"x-csrf-token": token})
        except httpx.TransportError:
            # one slow page must not throw away the pages already read
            if pages == 0 or net_retries >= _CONSIDER_NET_RETRIES:
                if pages == 0:
                    raise
                break
            net_retries += 1
            continue
        if r.status_code == 412 and not renewed:
            # the session expired mid-run: one fresh handshake, same page again
            token, _ = await _consider_handshake(client, base)
            renewed = True
            continue
        if r.status_code != 200:
            if pages == 0:
                raise ConsiderError(f"search HTTP {r.status_code}")
            break
        pages += 1
        d = r.json()
        jobs = d.get("jobs") or []
        if not jobs:
            break
        for j in jobs:
            got = wl.detect_ats_slug(j.get("applyUrl") or "")
            if not got:
                continue
            ats, slug = got
            if ats not in wl._FETCHERS or (ats, slug) in seen:
                continue
            seen[(ats, slug)] = {
                "source": f"consider:{board['name']}",
                "source_key": f"{ats}:{slug}",
                "company": j.get("companyName") or slug,
                "domain": _domain(j.get("companyDomain")),
                "ats": ats, "slug": slug,
            }
        seq = (d.get("meta") or {}).get("sequence")
        if not seq:
            break
    return list(seen.values())


# --------------------------------------------------------------------------- #
# gather + dedupe candidates across all enabled sources
# --------------------------------------------------------------------------- #
async def gather_candidates(cfg: dict) -> tuple[list[dict], list[dict]]:
    """Enumerate every enabled source. Returns (candidates, source_errors).
    Candidates already resolved to (ats, slug) are deduped globally by board
    (slug compared case-insensitively); unresolved (YC) candidates keep their
    per-source identity. Sources are read in order YC, Consider boards, slug
    lists and the first to name a board keeps it, so a VC board's attribution
    always wins over a bare list entry."""
    errors: list[dict] = []
    resolved: dict[tuple, dict] = {}   # (ats, slug) -> candidate
    unresolved: dict[tuple, dict] = {} # (source, source_key) -> candidate

    async with httpx.AsyncClient(timeout=_TIMEOUT, headers={"User-Agent": _UA},
                                 follow_redirects=True) as client:
        tasks = []
        yc = cfg.get("yc") or {}
        if yc.get("enabled"):
            tasks.append(("yc", yc_candidates(client, yc)))
        limits = cfg.get("limits") or {}
        page_cap = limits.get("max_pages_per_board") or 200
        # Consider boards sit behind one shared backend that refuses a busy
        # client with HTTP 405. Measured 2026-12-15: all 18 at once -> 7
        # boards refused; 3 at a time -> 8 refused after about 3 minutes; one
        # at a time (about 11 minutes for all 18) -> none refused. So the
        # default is one at a time, alongside the YC and slug-list downloads.
        consider_sem = asyncio.Semaphore(
            int(limits.get("consider_concurrency") or _CONSIDER_CONCURRENCY))

        async def one_board(board: dict) -> list[dict]:
            async with consider_sem:
                return await consider_candidates(client, board, page_cap)

        for board in cfg.get("consider_boards") or []:
            tasks.append((f"consider:{board.get('name')}", one_board(board)))

        row_cap = limits.get("max_list_rows") or sluglists.MAX_ROWS
        for entry in cfg.get("slug_lists") or []:
            if not isinstance(entry, dict) or not entry.get("enabled", True):
                continue
            tasks.append((f"{sluglists.SOURCE_PREFIX}{entry.get('name')}",
                          sluglists.fetch_slug_list(client, entry, row_cap)))

        # Sources run concurrently with each other; the VC boards queue
        # behind their own semaphore (above).
        # Results are merged in task order, so precedence is unchanged.
        results = await asyncio.gather(*(coro for _, coro in tasks),
                                       return_exceptions=True)
        for (label, _), cands in zip(tasks, results):
            if isinstance(cands, BaseException):
                e = cands
                errors.append({"source": label, "reason": f"{type(e).__name__}: {e}"})
                continue
            for c in cands:
                if c.get("ats") and c.get("slug"):
                    resolved.setdefault((c["ats"], c["slug"].lower()), c)
                else:
                    unresolved[(c["source"], c["source_key"])] = c

    # A board resolved by a Consider feed shouldn't also be guess-probed by YC.
    return list(resolved.values()) + list(unresolved.values()), errors


# --------------------------------------------------------------------------- #
# probe one candidate → confirmed board + baseline counts
# --------------------------------------------------------------------------- #
_GONE = (404, 410)      # the ATS says there is no such board
BREAKER_TRIP = 25       # consecutive transient failures before an ATS is left alone


async def _fetch_board(client: httpx.AsyncClient, ats: str,
                       slug: str) -> tuple[list[dict] | None, str]:
    """Fetch a board via the watchlist ATS fetchers: (postings, outcome).
    Outcome is "ok", "gone" (the ATS answered 404/410: no such board) or
    "error" (rate limit, timeout, 5xx, bad payload: says nothing about the
    board, so it must not be written down as dead)."""
    fetcher = wl._FETCHERS.get(ats)
    if not fetcher:
        return None, "gone"
    try:
        return await fetcher(client, {"name": slug, "ats": ats, "slug": slug}), "ok"
    except httpx.HTTPStatusError as e:
        return None, ("gone" if e.response.status_code in _GONE else "error")
    except Exception:
        return None, "error"


async def probe_candidate(client: httpx.AsyncClient, cand: dict, baseline: dict,
                          watchset: set, sem: asyncio.Semaphore,
                          breaker: dict | None = None) -> dict | None:
    """Confirm a candidate's board and count qualifying roles. For resolved
    candidates it fetches the known board; for unresolved ones it tries slug
    variants across the ATSes, short-circuiting on the first live board.

    Status: confirmed (board answered), dead (ATS says no such board), error
    (transient failure: retried next run), unresolved (no guess hit).

    `breaker` ({ats: consecutive transient failures}) is shared across one
    run's probes. Once an ATS reaches BREAKER_TRIP the remaining resolved
    candidates on it return None: not probed, not recorded, still queued."""
    from .. import store

    outcomes: dict[tuple, str] = {}

    async def probe(ats: str, slug: str):
        async with sem:
            if breaker is not None and breaker.get(ats, 0) >= BREAKER_TRIP:
                outcomes[(ats, slug)] = "skipped"
                return None
            postings, outcome = await _fetch_board(client, ats, slug)
            outcomes[(ats, slug)] = outcome
            if breaker is not None:
                breaker[ats] = breaker.get(ats, 0) + 1 if outcome == "error" else 0
            return postings

    result = {**cand, "status": "unresolved", "active_count": 0,
              "title_matched": 0, "qualifying": 0, "on_watchlist": 0}

    if cand.get("ats") and cand.get("slug"):
        postings = await probe(cand["ats"], cand["slug"])
        attempts = [(cand["ats"], cand["slug"], postings)]
    else:
        attempts = []
        for slug in _slug_variants(cand.get("company"), cand.get("domain")):
            hit = None
            for ats in ("greenhouse", "ashby", "lever"):
                postings = await probe(ats, slug)
                if postings is not None and len(postings) > 0:
                    hit = (ats, slug, postings)
                    break
            if hit:
                attempts = [hit]
                break

    for ats, slug, postings in attempts:
        if postings is None:
            continue
        active, tm, q = store.count_board_baseline(postings, baseline)
        result.update({"ats": ats, "slug": slug, "status": "confirmed",
                       "active_count": active, "title_matched": tm, "qualifying": q,
                       "on_watchlist": int((ats, slug) in watchset)})
        return result

    # nothing lived — keep any resolved (ats,slug) but mark it dead vs unresolved
    if cand.get("ats") and cand.get("slug"):
        outcome = outcomes.get((cand["ats"], cand["slug"]))
        if outcome == "skipped":
            return None
        result["status"] = "error" if outcome == "error" else "dead"
    else:
        if "skipped" in outcomes.values():
            return None     # guesses were cut short: say nothing, retry next run
        result["status"] = "unresolved"
    return result
