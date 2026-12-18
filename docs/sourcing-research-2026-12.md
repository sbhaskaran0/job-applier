# Sourcing research, 2026-12-15

What was checked for finding more and better job postings, what it would
yield, and what to build next. "Verified" means the endpoint was called on
2026-12-15 and the result seen. "Read" means provider documentation only.

## Where sourcing stands today

- The feed holds **231 qualifying roles at 60 employers**, from 104 watchlist
  boards.
- **15 of the 20 Workday boards have been dark since 2026-11-16** (see the last
  section). 22 of the 231 roles come from boards that have not been read in
  weeks. A slow fetch lane for them was measured on 2026-12-15 and is not
  viable.
- The VC-board discovery source had been returning **zero companies with no
  error**. Fixed this session (below).
- `python -m src.discover` last ran on 2026-07-24.

**Update 2026-12-17:** the user adopted every discovery proposal. 325 boards
were added to `watchlist.yaml` (429 boards now), and the refresh that followed
brought the feed to **709 qualifying roles at 345 employers** (486 new
qualifying roles in that run). The figures above are the starting point.

## Done this session

- **VC-board discovery repaired.** Consider boards now answer
  `412 INVALID_CSRF` to a bare search call. `consider_candidates` in
  `src/providers/discovery.py` now opens a session first (GET `{board}/jobs`,
  keep the cookies, send the page's `csrfToken` as `x-csrf-token`), reads the
  board id from the page, renews an expired session once, and raises
  `ConsiderError` when a board cannot be read, so a dead board shows up in the
  run's source errors. Tests: `tests/test_consider_handshake.py`.
- **16 more VC boards added to `discovery.yaml`** (18 total). Each one was read
  with the project's own code before it was added. Discovery only proposes
  companies; nothing is added to `watchlist.yaml` without `add_company`.

- **First discovery run with the fix (2026-12-15):** 1,788 candidate companies
  enumerated, 250 probed (the per-run cap), 1,538 queued. Those 250 probes
  found **36 new boards with 75 qualifying roles**, led by Reddit (7), Glean
  (6), Supabase (6), Chainguard (5), Volta (5) and ClickHouse (4). The full
  list is in `data/discovery-latest.md`. About six more runs drain the queue.
- **Report flaw fixed:** `data/discovery-latest.md` used to list about 21
  companies already on the watchlist (Zip, Headway, ClickUp and others adopted
  in July), because their ledger rows kept the "not on watchlist" flag from
  when they were probed. The report now checks the watchlist when it is
  written.
- **Slug-list source built** (recommendation 1, below).
- **VC boards must be read one at a time.** Reading all 18 at once got 7
  boards refused with HTTP 405, and three at a time got 8 refused. Read one at
  a time (about 11 minutes) none were refused, though one board timed out in
  each of two runs. One at a time is the default; `consider_concurrency` under
  `limits` in `discovery.yaml` overrides it. A timeout after the first page
  now keeps the companies already read.
- **Workday slow lane measured and not built** (last section).

## Recommendations, in order

### 1. Import published ATS slug lists as a discovery source (built 2026-12-15)

Other projects publish live-checked company-to-board lists, harvested from
Common Crawl, that are 30 to 80 times the size of the watchlist.

| List | Rows | Licence |
|---|---|---|
| `raw.githubusercontent.com/kalil0321/ats-scrapers/main/ats-companies/{ashby,greenhouse,lever,workday}.csv` | Ashby 4,172, Greenhouse 7,347, Lever 2,369, Workday 5,401 | MIT, data CC0 |
| `raw.githubusercontent.com/Riley-Dorrington/job-board-aggregator/main/data/{ats}_companies.json` | Greenhouse 8,333, Lever 4,368, Ashby 3,161, Workday 6,785 | MIT |
| `raw.githubusercontent.com/storesignalhq/ats-job-boards/main/boards.csv` | 31,647, with an `open_jobs` column | none stated |

Verified yield, using the project's own baseline filter
(`store.count_board_baseline`) on a random 150-board sample per ATS from the
first list, boards already on the watchlist excluded:

| ATS | Boards with a qualifying role | Qualifying roles | Scaled to the whole list |
|---|---|---|---|
| Ashby | 15 of 150 | 20 | about 400 boards, 540 roles |
| Greenhouse | 5 of 150 | 8 | about 240 boards, 390 roles |
| Lever | 2 of 150 | 2 | about 30 boards, 30 roles |

The sample is small, so the scaled figures are rough (the Ashby hit rate is
10%, give or take 5 points). Even at the low end this is several times the
current feed.

**Built.** `src/providers/sluglists.py` reads the three kalil0321 lists
(Ashby, Greenhouse, Lever) as a third discovery source, configured under
`slug_lists:` in `discovery.yaml`. The Workday list is configured but switched
off.

- **Budget:** listed boards have their own per-run budget
  (`max_list_probes_per_run`, 500), separate from the 250 for VC and YC
  candidates, so the lists cannot crowd those out. A listed board with no
  qualifying role is not probed again for 90 days.
- **Result so far:** two runs probed 2,000 Ashby boards from the list. 1,944
  were live and **184 had a qualifying role (9.2%)**, in line with the sample.
  `data/discovery-latest.md` now holds 326 proposals not on the watchlist (142
  from a VC board or YC, 184 from a list only), led by Bjak (21), Horizon3 AI
  (12), Airwallex (9), Baseten (6), MeridianLink (6) and Marqeta (5).
- **Still queued:** about 10,600 listed boards, roughly 22 more runs at 500 a
  run. Greenhouse and Lever boards from the lists have not been probed live
  yet; that path is covered by tests only.
- **Quality signal:** the lists carry none. The report says whether a proposal
  came from a VC board or YC, or from a list only, and shows the top 150 by
  qualifying roles (`report_max_rows`).
- **Run time:** 12 to 19 minutes a run, most of it reading the VC boards one
  at a time.
- **Not handled:** Ashby slugs that contain a space are skipped by the list
  reader; those boards reach the ledger only through a VC board.

### 2. Run discovery again, now that the VC boards work

Verified Consider boards (all in `discovery.yaml`):

| Fund | Board | Jobs listed |
|---|---|---|
| a16z | portfoliojobs.a16z.com | 18,411 |
| Lightspeed | jobs.lsvp.com | 17,489 |
| Sequoia | jobs.sequoiacap.com | 11,422 |
| GV | jobs.gv.com | 8,070 |
| Bain Capital Ventures | jobs.baincapitalventures.com | 7,243 |
| Bessemer | jobs.bvp.com | 7,137 |
| IVP | careers.ivp.com | 4,743 |
| Felicis | jobs.felicis.com | 3,961 |
| Kleiner Perkins | jobs.kleinerperkins.com | 3,255 |
| First Round | jobs.firstround.com | 2,732 |
| Forerunner | jobs.forerunnerventures.com | 2,530 |
| Abstract | jobs.abstractvc.com | 2,466 |
| QED | careers.qedinvestors.com | 2,358 |
| USV | jobs.usv.com | 1,179 |
| Contrary | jobs.contrary.com | 1,106 |
| Costanoa | jobs.costanoa.vc | 745 |
| TenOneTen (LA) | jobs.tenoneten.net | 291 |
| Amplify LA | jobs.amplify.la | 43 |

- About 70 to 78% of apply links on these boards point at Greenhouse, Ashby,
  Workday or Lever, which the pipeline already reads.
- The search call accepts a server-side filter, for example
  `"query":{"jobTypes":["product-manager"],"remoteOnly":true}` (Sequoia: 254
  product-manager jobs, 113 remote). Not used yet; it would let these boards
  act as a direct posting source and not only a company list.
- Each job carries `salary`, `timeStamp`, `companyStaffCount` and funding
  fields, which could become the quality signal recommendation 1 lacks.

### 3. Getro VC boards as a second company feed

About 20 more funds publish on Getro, including Accel (43,185 jobs, 733
companies), General Catalyst (20,409), Thrive (12,392), 8VC (10,624), Insight
(10,620), Lux (10,201), Battery (9,674), Khosla (5,585), Menlo, Redpoint,
Sapphire, Greycroft, and LA funds Upfront (870) and M13 (380).

- **Do not use `api.getro.com`.** Its robots.txt disallows everything.
- The board hosts allow crawling with a one-second delay and expose
  `/sitemap.xml` (every job URL, with company and title in the path),
  `/companies` (domain, stage, head count, open-job count) and per-job pages
  with the description and the apply link.
- Apply-link quality varies: Battery and Notable mostly link to the real ATS,
  Accel mostly links to LinkedIn. Use the company domain as the fallback and
  resolve the board by slug probe, as the YC source does.
- More work than recommendation 2: paging goes through sitemaps and job pages,
  not one JSON call.

### 4. Big-tech search endpoints (discover only)

These companies do not use an ATS the tool can apply on, so they would be
found here and applied to by hand or through the Chrome lane.

| Company | Endpoint | Result |
|---|---|---|
| Amazon | `amazon.jobs/en/search.json?base_query=&loc_query=&result_limit=&offset=&sort=recent` | 727 hits for "product manager" in Los Angeles; full text and posted date |
| Netflix | `explore.jobs.netflix.net/api/apply/v2/jobs?domain=netflix.com&query=&start=&num=` | 171 hits |
| Microsoft | `apply.careers.microsoft.com/api/pcsx/search?domain=microsoft.com&query=&location=` | works, throttles (429 then 200) |
| LinkedIn | SmartRecruiters company id `LinkedIn3` | 202 hits |
| Oracle | Oracle Cloud `recruitingCEJobRequisitions` finder | 1,970 hits |
| Airbnb, SpaceX | Greenhouse slugs `airbnb`, `spacex` | plain watchlist additions |

Not usable: Google (results are robots-disallowed), Meta (token-gated), Uber
(API gone), Tesla (blocked), Apple (needs its own session token).

These are the one place a title query string is the right tool: the search is
server-side, so one request with the title and location returns only relevant
rows.

### 5. More ATS providers

In the order they showed up on the VC boards:

| ATS | Keyless endpoint | Salary | Verified on |
|---|---|---|---|
| Rippling | `ats.rippling.com/api/v2/board/{slug}/jobs`, detail at `api.rippling.com/platform/api/ats/v1/board/{slug}/jobs/{id}` | yes | `rippling` |
| Gem | `api.gem.com/job_board/v0/{slug}/job_posts/` | no | `gem` |
| Workable | `apply.workable.com/api/v1/widget/accounts/{slug}?details=true` | no | `huggingface` |
| SmartRecruiters | `api.smartrecruiters.com/v1/companies/{id}/postings` | no | `LinkedIn3`, `Canva` |
| Eightfold | `{host}/api/apply/v2/jobs` or `/api/pcsx/search` | no | Netflix, Microsoft |

SmartRecruiters returns 200 with zero results for an unknown company id, so it
cannot be slug-probed; it needs ids from a list. The slug lists in
recommendation 1 include files for Rippling (2,661), Gem (496), Workable
(4,754) and SmartRecruiters (11,871). A new provider also needs the apply side
to cope with that ATS's form before roles from it are worth listing.

## Search query strings

Search-engine queries are a weak primary source for this pipeline and a
reasonable top-up for one gap.

- **Why weak:** the free routes are closed. Google's Custom Search API is
  closed to new users and ends 2027-01-01. Bing's search API was retired on
  2025-08-11. Scraping result pages is disallowed by robots.txt on Google,
  Bing and Brave, and DuckDuckGo challenged the first request (verified). This
  is very likely what rate-limited the old search path.
- **Why a top-up:** Lever blocks Common Crawl, so the slug lists are thinnest
  there. A paid search API can find Lever boards the lists miss.

| Provider | Free allowance | Paid | `site:` and dates |
|---|---|---|---|
| Brave Search API | $5 credit a month, about 1,000 queries | $5 per 1,000 | `site:`, `intitle:`, no `inurl:`; `freshness=pw` |
| Serper.dev | 2,500 once | $1 per 1,000 | Google operators passed through |
| SerpApi | 250 a month | from $25 a month | Google operators; has a Google Jobs engine |
| Exa | $10 credit a month | $4 to $7 per 1,000 | `includeDomains`, `startPublishedDate`; semantic, exact phrases not guaranteed |
| Tavily | 1,000 a month | $0.008 each | `include_domains`; 20 results a call |

Pricing was read from the providers' pages, not tested with a key.

Query templates (Google syntax; Brave needs one host per query and fewer
operators):

```
(site:job-boards.greenhouse.io OR site:boards.greenhouse.io OR site:jobs.lever.co OR site:jobs.ashbyhq.com)
(intitle:"product strategy" OR intitle:"strategy & operations" OR intitle:"bizops" OR intitle:"business operations" OR intitle:"product manager")
("Los Angeles" OR "Remote") -intitle:intern -intitle:director after:2026-12-08

site:myworkdayjobs.com intitle:"product manager" ("Los Angeles" OR "Remote") -intern -director

(site:apply.workable.com OR site:jobs.smartrecruiters.com OR site:jobs.gem.com OR site:ats.rippling.com) "senior product manager" "Los Angeles"

site:jobs.lever.co intitle:"strategy" "operations" "Los Angeles"        (Brave, with freshness=pw)
```

Pull the board slug from each result with
`(?:boards|job-boards)\.greenhouse\.io/([^/?#]+)`,
`jobs\.lever\.co/([^/?#]+)` or `jobs\.ashbyhq\.com/([^/?#]+)`, drop
`search, jobs, job, apply, embed, postings, api`, then fetch the whole board
as usual. Date filters reflect when a page was indexed, not when the job was
posted.

A weekly Lever sweep of about 64 queries (4 hosts, 8 titles, 2 locations) fits
inside Brave's monthly credit.

## Checked and not worth pursuing

- **Aggregator APIs** (Himalayas, Jobicy, Remotive, RemoteOK, Arbeitnow): free
  and working, but every link points at the aggregator's own page, not the
  ATS form, and coverage is remote-only or small. Himalayas is the largest
  (4,165 US "product manager" results). The Muse API returns 404.
- **Paid job data** (TheirStack, Fantastic.jobs, Coresignal): not tested.
  TheirStack states it returns the company's own job URL and has a free 350
  jobs a month; it is the one to try if the free routes fall short.
- **LinkedIn, Indeed, Glassdoor scraping** (JobSpy and similar): against their
  terms.
- **levels.fyi, hiring.cafe, hnhiring.com, Welcome to the Jungle, Wellfound,
  Work at a Startup**: paywalled, bot-challenged or login-gated.
- **Hacker News "Who is hiring"**: works through the Algolia API, but 9 noisy
  free-text hits for "product manager" in the December thread.
- **Certificate transparency and ATS-wide sitemaps** for listing boards: no
  customer tenants in the certificates, and no ATS publishes a sitemap of its
  boards.
- **Simplify and Jobright GitHub lists**: new-grad and intern roles only.
- **YC role pages** (`ycombinator.com/jobs/role/product-manager`): 41 postings
  with salary, but the apply link is a YC login. Low volume; the YC directory
  source already covers the companies.

## Workday boards are dark

15 of the 20 Workday boards have failed every refresh since 2026-11-16.

- **Cause (measured):** Workday's Cloudflare front returns a managed challenge
  (HTTP 429, `cf-mitigated: challenge`) after about 8 list requests from this
  machine, even at one request a second, and keeps challenging for at least 40
  seconds. A single request succeeds. Capital One, Salesforce, Expedia, Etsy
  and Disney still fetch.
- **Why it takes the whole board down:** the list path in
  `src/providers/workday.py` has no retry or pacing, and a board needs 13 to
  141 list requests.
- **Side effect:** removal is frozen while a board fails, so 13,101 Workday
  rows are still marked active. The Postings page now tags those employers
  "NOT RE-CHECKED".
- **Title search does not help:** `searchText` is fuzzy. `"product manager"`
  in quotes on NVIDIA returned 1,222 of about 2,700 rows.

### Slow lane: measured 2026-12-15, not built

The plan was a background lane that pages only the product, strategy and
operations job families, at a request rate measured to be safe. The
measurement ruled it out.

- **Rate the Cloudflare hosts accept:** about one request every 8 minutes,
  with no usable burst. On Gartner, Zendesk and Visa, with requests 10 seconds
  apart, the second or third request was challenged, after 6 to 71 minutes of
  quiet. After a challenge on Adobe, requests 60, 121, 173 and 242 seconds
  later were still challenged; the next pass came at 483 seconds. Job-detail
  requests are challenged the same way. So is the sitemap that robots.txt
  advertises (one try on Snap, 10 seconds after robots.txt).
- **What a scoped pass needs:** 4 to 27 list requests a board (Zendesk 4,
  Gartner 15, Visa 20), about 150 to 250 for the 17 boards behind Cloudflare,
  before any job details. At one request per 8 minutes that is 20 to 33 hours.
- **Not settled:** whether the limit is per board or shared. One reading
  suggests it is shared at least per Workday data centre. Also not known:
  whether this is a rule Workday turned on in mid-November or a mark against
  this machine's address. Boards fetched at full speed until 2026-11-14.
- **Why a few Cloudflare boards still refresh:** the daily refresh sends its
  requests in a burst, and small boards finish before the challenge starts
  (Etsy, 81 rows, and Disney, 4 rows, were read on 2026-12-15 after failing
  the three days before). Sending faster to get more through was not pursued.
- **Three boards are not behind Cloudflare** (Capital One, Salesforce and
  Expedia) and accepted every request.
- **Family scoping works, but the default keywords miss roles.** Run on a copy
  of the database against those three boards, it cut active rows from 3,559
  to 441 (Capital One), 1,511 to 78 (Salesforce) and 150 to 9 (Expedia) and
  kept every role that passes the baseline (3 of 3 and 2 of 2; Expedia had
  none). But all 20 of Expedia's title-matched roles sit under "Technology
  Group" and were dropped, and Salesforce lost 3 of 24.

The lane code is parked, not applied: `docs/parked/workday-slow-lane/` holds
the patch (pacing, bounded retry on a challenge, deferral that is not counted
as a failure, family scoping with a per-board `families:` override, retiring
out-of-scope rows, a Refresh button that skips Workday, `--no-workday` and
`--workday-only` flags), its 49 tests and the request log behind the numbers
above. The patch applies cleanly to the tree as of 2026-12-15. Applied as it
is, it would defer the Cloudflare boards every day without ever reading them.

Options now:

1. **Leave the 15 boards dark** (current state). The Postings page tags their
   employers NOT RE-CHECKED. Optionally retire their 7,796 stale rows, or
   take the boards off the watchlist, so the feed stops showing roles nobody
   has confirmed since November.
2. **Apply the parked patch for the three open boards only**, after widening
   the family keywords. Small gain: those boards already refresh; scoping
   only trims rows that never pass the baseline.
3. **Sitemap-only lane:** one sitemap request per board per day, more than 8
   minutes apart, taking title and location from each job URL (no salary or
   description). Untested: the one sitemap request made was the second
   request in 10 seconds, so it does not show whether a lone request passes.
4. **Find these employers' roles by hand** on their career sites and apply
   through the existing Workday lanes.

Driving the fetch through a real browser to pass the challenge is not
recommended: it works around a bot control the site put there on purpose.

Also dark: the Cursor board on Ashby (`cursor`) has returned 404 for 16 runs.
