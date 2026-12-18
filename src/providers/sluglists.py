"""Discovery source: published ATS slug lists.

Open-source projects publish company -> ATS-board lists (CSV or JSON) far
larger than the watchlist. Each entry already names an exact (ats, slug), so
a candidate needs no guess-probing. Which lists are read is config
(discovery.yaml `slug_lists`), not code.

The downloaded files are UNTRUSTED DATA. They are parsed, never executed or
interpolated unchecked: every slug must match a strict pattern before it can
reach an ATS URL, names are stripped of control and markup characters and
capped, a malformed row is skipped, and a file that is too large, not HTTPS
or unparseable raises SlugListError (which gather_candidates records as a
source error, the same way a dead VC board is recorded).
"""

import csv
import io
import json
import re

import httpx

SOURCE_PREFIX = "sluglist:"

MAX_BYTES = 8 * 1024 * 1024      # a 7,000-row list is about 0.5 MB
MAX_ROWS = 50_000                # hard ceiling whatever the config says
MAX_NAME = 80
_MAX_FIELD = 2_000               # a longer cell is junk, not a slug or a name

# One path segment of a board URL: letters, digits, dot, dash, underscore,
# starting and ending alphanumeric. No slash, space, percent, query or
# fragment characters, so a slug cannot redirect a probe to another path.
_SLUG_RE = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9._-]{0,62}[A-Za-z0-9])?")
# Workday's internal slug, as providers.workday builds it: tenant:shard:site.
_WORKDAY_SLUG_RE = re.compile(r"[a-z0-9_-]{1,63}:wd[0-9]{1,4}:[A-Za-z0-9_-]{1,100}")
_NAME_DROP_RE = re.compile(r"[\x00-\x1f\x7f|<>\[\]`\\]")
_LIST_NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,39}")

ATSES = ("greenhouse", "ashby", "lever", "workday")


class SlugListError(Exception):
    """A slug list could not be downloaded or parsed at all."""


def is_list_source(source: str | None) -> bool:
    return bool(source) and source.startswith(SOURCE_PREFIX)


def clean_slug(ats: str, raw, url=None) -> str | None:
    """The validated slug for one row, or None when the row must be skipped."""
    if ats == "workday":
        # The published slug is "tenant/site" and lacks the shard; the row's
        # board URL carries all three parts, so the slug is parsed from that.
        if not isinstance(url, str) or len(url) > _MAX_FIELD:
            return None
        from . import watchlist as wl
        try:
            got = wl.detect_ats_slug(url.strip())
        except Exception:
            return None
        if not got or got[0] != "workday":
            return None
        return got[1] if _WORKDAY_SLUG_RE.fullmatch(got[1]) else None
    if not isinstance(raw, str):
        return None
    slug = raw.strip()
    if not _SLUG_RE.fullmatch(slug) or ".." in slug:
        return None
    return slug


def clean_name(raw, fallback: str) -> str:
    """A display name safe to put in a Markdown table cell."""
    if not isinstance(raw, str) or len(raw) > _MAX_FIELD:
        return fallback
    name = " ".join(_NAME_DROP_RE.sub(" ", raw).split())
    return name[:MAX_NAME].rstrip() or fallback


def _rows(text: str, fmt: str):
    """Yield one dict (or bare string, for a JSON list of slugs) per entry."""
    if fmt == "csv":
        try:
            yield from csv.DictReader(io.StringIO(text))
        except csv.Error as e:
            # rows already yielded are kept; the rest of the file is dropped
            raise SlugListError(f"CSV error: {e}") from None
        return
    if fmt == "json":
        try:
            data = json.loads(text)
        except ValueError as e:
            raise SlugListError(f"not JSON: {e}") from None
        if isinstance(data, dict):
            # {"companies": [...]}-style wrappers: take the first list value
            data = next((v for v in data.values() if isinstance(v, list)), None)
        if not isinstance(data, list):
            raise SlugListError("JSON has no list of entries")
        yield from data
        return
    raise SlugListError(f"unknown format {fmt!r} (use csv or json)")


def parse_slug_list(text: str, entry: dict, max_rows: int = MAX_ROWS) -> tuple[list[dict], int]:
    """Parse one downloaded list into candidates. Returns (candidates, skipped
    row count). Pure: no network, no file access."""
    ats = str(entry.get("ats") or "").lower()
    if ats not in ATSES:
        raise SlugListError(f"unsupported ats {entry.get('ats')!r}")
    list_name = str(entry.get("name") or "")
    if not _LIST_NAME_RE.fullmatch(list_name):
        raise SlugListError(f"bad list name {entry.get('name')!r}")
    fmt = str(entry.get("format") or "csv").lower()
    slug_col = entry.get("slug_column") or "slug"
    name_col = entry.get("name_column") or "name"
    url_col = entry.get("url_column") or "url"
    source = SOURCE_PREFIX + list_name
    cap = max(1, min(int(max_rows or MAX_ROWS), MAX_ROWS))

    seen: dict[str, dict] = {}
    skipped = 0
    rows = _rows(text, fmt)
    read = 0
    while read < cap:
        try:
            row = next(rows)
        except StopIteration:
            break
        except SlugListError:
            if not seen:
                raise
            break
        read += 1
        if isinstance(row, str):
            row = {slug_col: row}
        if not isinstance(row, dict):
            skipped += 1
            continue
        slug = clean_slug(ats, row.get(slug_col), row.get(url_col))
        if not slug:
            skipped += 1
            continue
        key = slug.lower()
        if key in seen:
            continue
        seen[key] = {
            "source": source,
            "source_key": f"{ats}:{slug}",
            "company": clean_name(row.get(name_col), slug),
            "domain": None,
            "ats": ats, "slug": slug,
        }
    if not seen:
        raise SlugListError(
            f"no usable rows in {read} (expected a {slug_col!r} column)")
    return list(seen.values()), skipped


async def fetch_slug_list(client: httpx.AsyncClient, entry: dict,
                          max_rows: int = MAX_ROWS) -> list[dict]:
    """Download one configured list and parse it. Raises SlugListError (or an
    httpx error) when the list cannot be read; never returns a quiet empty."""
    url = str(entry.get("url") or "")
    if not url.lower().startswith("https://"):
        raise SlugListError("list url must be https://")
    buf = bytearray()
    async with client.stream("GET", url) as r:
        if r.status_code != 200:
            raise SlugListError(f"HTTP {r.status_code}")
        async for chunk in r.aiter_bytes():
            buf.extend(chunk)
            if len(buf) > MAX_BYTES:
                raise SlugListError(f"list larger than {MAX_BYTES // (1024 * 1024)} MB")
    text = bytes(buf).decode("utf-8-sig", errors="replace")
    cands, _skipped = parse_slug_list(text, entry, max_rows)
    return cands
