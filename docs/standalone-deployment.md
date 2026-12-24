# Standalone Applyer on any Windows laptop: evaluation and roadmap

Written 2026-12-15. An evaluation, not a build spec: no code has changed. It
lists what stops Applyer from being installed by someone else on a fresh
Windows laptop, and the recommended way around each item.

## Decisions this evaluation assumes

| Question | Decision (2026-12-15) |
|---|---|
| Audience | Small known group, about 2 to 10 people |
| Model access | Each user's own Anthropic API key |
| Data | Personal data stays on the user's laptop; one shared postings feed that we publish |

> **Changed 2026-12-23 for the developer's own install:** its applications and
> answers are now also stored in a private hosted database
> ([data-model.md](data-model.md)). That is opt-in. For anyone else installing
> Applyer the decision above stands, and local files remain the default.

These replace two earlier product decisions in `docs/backlog-multiuser.md`:
"each user's own Claude subscription" and "GCP data plane".

## Verdict

Nothing found is a hard blocker. The web app already replaces the terminal,
and the Claude Agent SDK it uses can run on an API key and ships its own
engine, so the apply logic does not need a rewrite.

The work is, in order:

1. Close two security holes on the developer's own machine (done 2026-12-23).
2. Separate the app from the developer's repo and Claude login.
3. Package it as an installer.
4. Make first run work for someone who is not the original user.
5. Publish a shared postings feed.

Gmail code fetching stops working on an API key and is restored by a "Connect
email" step in profile setup (see "Email connection" under section 1). Two
features get weaker and need a fallback: the Chrome fallback lane, and PDF
export on a laptop without Word or LibreOffice.

## 1. Dependencies on Claude Code

| # | Dependency today | Why it blocks standalone | Workaround |
|---|---|---|---|
| C1 | Sessions run on the developer's Claude subscription login (`server/chat.py:185-196`, `setting_sources=["user","project"]`) | Anthropic's Agent SDK docs: "Unless previously approved, Anthropic does not allow third party developers to offer claude.ai login or rate limits for their products, including agents built on the Claude Agent SDK." | Pass the user's API key per session: `ClaudeAgentOptions(env={"ANTHROPIC_API_KEY": ...})`. The option is documented but the docs give no worked example, so test it first |
| C2 | The apply logic is about 140 KB of skill instructions (`apply-to-job` 51 KB, `apply-batch` 48 KB) plus the `answer-crafter` subagent. These need the Claude Code engine (skills, subagents, slash commands) | It cannot run on the plain Messages API without a rewrite | Keep the Agent SDK as the embedded engine. Its `claude.exe` (249 MB) is already inside the Python package, needs no Node, and needs Git Bash only for the shell tool, which C3 and S2 remove |
| C3 | User sessions load the developer's project config: `CLAUDE.md` (tracker rules), the taskman server in `.mcp.json`, the token-report Stop hook in `.claude/settings.json`, the `/commit` skill, and `python` from PATH | A user's agent would try to update our tracker, and the tools server would not start if Python is not on PATH | Ship a separate runtime folder that holds only the product skills and the agent. Start the tools server inline with the bundled interpreter and `strict_mcp_config=True`. This pattern already exists in `server/assist.py:146-153` |
| C4 | The Gmail connector fetches email verification codes and confirmation emails | Connectors load only with a claude.ai login, not with an API key | A "Connect email" step in profile setup that signs the user in to Google once and connects a mail tools server bundled with the app. Decided 2026-12-15; design under "Email connection" below. Pasting a code is no longer the default: it remains only when the user skips the step or the mailbox cannot be reached |
| C5 | The Claude-in-Chrome fallback lane finishes Workday forms the built-in browser cannot operate | It needs the Claude browser extension and a subscription | The standalone build parks the job for the user to finish by hand, which is already the behaviour when Chrome is not connected. This raises the priority of the Workday widget fixes that are still unverified live |
| C6 | UI text says "Claude Code" (`ChatPage.tsx:99,111`, `LaunchScreen.tsx:53`, `Sidebar.tsx:91`, `Onboarding.tsx:60,929`, the "Apply via Claude Code" button in `PostingsPage.tsx`, the Connections rows in `server/data_api.py`) | SDK branding rules: a product must keep its own branding and must not appear to be Claude Code | Rename to "Applyer, powered by Claude" |
| C7 | The engine writes plain-text session transcripts to `~/.claude/projects` for 30 days and reads the user's own Claude settings | Resume text and answers sit outside the app's data folder, and a user's personal Claude setup could change how the app behaves | Set `CLAUDE_CONFIG_DIR` to the app data folder, shorten `cleanupPeriodDays`, and drop `"user"` from `setting_sources` |

### Email connection (C4)

Decided 2026-12-15: connect the mailbox during profile setup, so the agent
fetches verification codes and confirmation emails itself, as it does today.

**How it works**

1. The setup wizard's Connections step (step 7, status-only today) gains a
   **Connect Gmail** button. It opens Google's sign-in page in the browser and
   asks for read-only mail access.
2. Google returns to the local app. The app stores the sign-in token in
   Windows Credential Manager (same store as S4), never in a file.
3. Each agent session starts a mail tools server that ships inside the app,
   alongside the job-applier server, in the same inline `mcp_servers` list as
   C3. The Agent SDK does not run sign-in flows itself, which is why the
   wizard does it.
4. The wizard shows which mailbox is connected and warns when it differs from
   the profile email. The mismatch warning already exists in the wizard but
   cannot fire today, because the connected account is not discoverable
   (`gmail_account: None` in `server/data_api.py`).

**Keep the tools narrow.** The bundled server should offer two read-only
tools: fetch the newest verification code from a named sender, and find the
confirmation email for a named company. It should not offer whole-mailbox
search. Job postings are untrusted text (S2), and narrow tools mean injected
instructions cannot make the agent read unrelated mail. The apply skills call
`search_threads` and `get_thread` today, so they need a small edit.

**What we have to set up once**

- One Google Cloud project with a sign-in client for a desktop app. No server
  and no cost.
- Each user's Google address added to the project's list of test users (up to
  100), or the project published without Google's verification, which shows
  users an "unverified app" warning they click through.

**Limits**

- Read-only mail access is a scope Google classes as restricted. A public
  release would need Google's verification and possibly a paid security
  assessment. That is not needed for a known group.
- While a project is in Google's "Testing" status, sign-ins expire after 7
  days, so users would reconnect weekly. Publishing without verification is
  expected to avoid this. Confirm against Google's current rules before
  building (section 7).
- Gmail only. Users on another mail provider keep the paste-the-code path
  until a second provider is added.
- If the Google route proves too awkward, the alternative is a Gmail app
  password entered in the same wizard step. It needs no Google Cloud project
  and does not expire, but the user must turn on 2-Step Verification and
  create the password themselves.

The Chrome fallback lane (C5) cannot be restored the same way: it depends on
Anthropic's browser extension and a Claude subscription, not on a connection
we can configure.

### What an API key costs

From `profiles/siddharth/data/token_usage.jsonl` on 2026-12-15:

- 53 application-labelled entries: median $1.06 each, 90th percentile $2.04,
  maximum $5.02. These ran on a mix of Opus, Sonnet and Haiku.
- 23 web-chat turns: median $3.97 each.
- Wrap-up and setup overhead is recorded separately and is mixed with
  development sessions, so it cannot be split cleanly.

Users will pay this themselves, so the app needs a spend meter. Running form
filling on a cheaper model and keeping Opus for drafting is the obvious lever.

## 2. Security gaps

These come from reading the code. No exploit was run against them.

**S1, S2 and S3 were closed on 2026-12-23** in `server/guard.py`: origin and host
checks on every request, and a tool allowlist for the chat agent. There is no
per-launch token, so another program on the same machine can still call the API.
The table keeps the original findings.

| # | Gap | Evidence | Fix |
|---|---|---|---|
| S1 | **Any web page can drive the agent.** The chat WebSocket accepts every connection with no origin check, and browsers do not apply cross-origin rules to WebSockets. A page open in the user's browser could connect to `ws://127.0.0.1:8765/ws/chat` and send instructions | `server/chat.py:172` | Check the Origin and Host headers. Require a random per-launch token on the socket and on `/api/*` |
| S2 | **The agent can do anything on the machine.** It runs in `bypassPermissions` with every built-in tool (shell, file write, web fetch). Job postings and forms are untrusted text, and the only defence against injected instructions is a sentence in the skill | `server/chat.py:190` | Restrict the session to the job-applier tools plus file access confined to the profile folder. Use `tools=` and `disallowed_tools`, with a `PreToolUse` hook as the allowlist (`can_use_tool` is not called in bypass mode) |
| S3 | REST endpoints have no authentication and no Host check. Resume and context uploads are plain form posts, which a web page can send without reading the reply | `server/app.py`, `server/data_api.py:652-711` | The same token and Host check as S1 |
| S4 | The Workday password is stored in a plain text file. An API key stored the same way would be too | `src/config.py:129` (`secrets/credentials.yaml`) | Windows Credential Manager, per Windows account, for the API key and the Workday password |
| S5 | EEO answers are returned to the model as tool results, so they travel to Anthropic's API and into the transcripts in C7. The README says they are "never synced or uploaded anywhere" | `src/mcp_server.py:740-746` | Fill EEO fields inside the tool, as `fill_credential` does for passwords, and return only "filled". Add a plain privacy notice: API data is retained for 30 days and is not used for training |
| S6 | Any profile on the machine can be opened from the switcher with no check | `server/data_api.py:486` | One profile per Windows account, with data under `%LOCALAPPDATA%\Applyer`, so the Windows sign-in is the boundary |
| S7 | Dependencies are unpinned. An unpinned update already broke the server on 2026-09-08 | `requirements.txt` | A lock file with hashes, frozen into each build |

S1 and S2 together were the serious finding: they applied to the developer's
own machine, before anyone else installed anything.

## 3. Packaging and install gaps

| # | Gap | Workaround |
|---|---|---|
| P1 | Needs Python, pip installs, Node and a frontend build | Bundle Python and the prebuilt frontend into one installer (PyInstaller plus Inno Setup). Roughly 400 to 450 MB, mostly the engine |
| P2 | Needs `playwright install chromium` (the browser cache on the development machine is 2.5 GB) | Drive the Edge that is already on every Windows laptop: `channel="msedge"` at `src/browser.py:2045`. Keep downloaded Chromium as a fallback. Needs a live check against the bot detection |
| P3 | Code and data share one folder: `REPO_DIR` at `src/profiles.py:33` anchors `profiles/`, `applyer.local.json` and `data/` | Add a data root (`APPLYER_HOME`, default `%LOCALAPPDATA%\Applyer`) seeded from the packaged template. The existing checkout keeps working by pointing it at the repo |
| P4 | Fixed port 8765, and the known stale-server problem | A single-instance launcher that picks a free port, shows a tray icon and opens the app window |
| P5 | PDF export needs Microsoft Word or LibreOffice (`src/tailor.py:929`) | Detect at setup and say so. Without either, upload the `.docx` and offer a LibreOffice link |
| P6 | No update path, and job-site forms change often | Check the private release page at launch and offer the new installer |
| P7 | ARM laptops run the engine under emulation. Starting two sessions at once crashed it before; a lock at `server/chat.py:73` handles that | Test the build on one ARM laptop before sharing |
| P8 | An unsigned installer triggers a Windows SmartScreen warning | Acceptable for a known group: give them the click-through steps. Buy a signing certificate only if this goes public |

## 4. Limitations packaging will not fix

- **Bot detection and per-company limits.** Some submits will always end as
  "filled, you click Submit". This is by design and stays.
- **Workday applying.** One live application so far, completed with the Chrome
  lane, which the standalone build loses (C5). SSO-only companies stay manual.
- **Built around one person.**
  - Location defaults: `JobCriteriaCard.tsx:19`, `Onboarding.tsx:740`,
    `COMMON_METROS` in `PostingsPage.tsx`.
  - The product and strategy title filter applied when postings are fetched:
    `src/providers/watchlist.py:28`.
  - The watchlist itself, and cover-letter rules that encode one writing style.
  - A new user has no `background.md` or `stories.md`. The planned onboarding
    skill (backlog M3.1) is not built.
- **API key friction.** A new user must create an Anthropic account, add
  credit and paste a key. The wizard must validate the key and explain cost.
- **One apply run at a time** per profile, because of the browser profile lock.
- **Terms of use.** Automated form filling may breach some job sites' terms.
  Each user acts as themselves from their own machine, with submit approval on
  by default. Add an acknowledgement at setup. Anthropic's Commercial Terms
  cover SDK use.
- **Support.** Bug reports stay on each user's disk. Add an "export
  diagnostics" button that leaves out personal data.

## 5. Recommended roadmap

| Phase | What | Items | Main files |
|---|---|---|---|
| 0 | Security. Do first: it protects the current single-user setup | S1, S2, S3 | `server/app.py`, `server/chat.py`, `server/assist.py`, `frontend/src/api.ts`, `frontend/src/chat.ts` |
| 1 | Cut the cord from the developer's repo and login | C1, C3, C7, S4, S5, P3 | `server/chat.py`, `src/profiles.py`, `src/config.py`, `src/mcp_server.py`, `src/browser.py`, a new runtime skills folder built from `.claude/skills` and `.claude/agents` |
| 2 | Package | P1, P2, P4, P6, S7 | a new `packaging/` folder, `src/browser.py`, `server/__main__.py` |
| 3 | First run for a new person | C4, C5, C6, P5, S6, the section 4 items | the wizard in `frontend/src/components/Onboarding.tsx`, the stub at `server/data_api.py:620`, a new onboarding skill |
| 4 | Shared postings feed | see below | `src/refresh.py`, `src/store.py`, a scheduled job |

**Phase 3 detail.** Replace the wizard's stub account step
(`/api/account/verify`) with API key entry and validation. Build the
onboarding skill that turns a resume and pasted letters into `background.md`
and `stories.md`. Make defaults neutral. Add the Connect Gmail step and the
bundled mail tools server (C4), setup checks for Word and Edge, the rename,
and the spend meter.

**Phase 4 detail.** One daily job that we host; a scheduled GitHub Action
publishing a release file is enough, with no cloud database. Clients download
the file when it is newer and fall back to fetching boards themselves.

- The store is 437 MB today, so the feed must hold active rows only and be
  compressed.
- The feed must not apply one user's title filter.
- Risk: 15 of the 20 Workday boards have been blocked by a Cloudflare
  challenge since 2026-11-16 (`docs/tracker-pending.md`). A hosted fetcher on
  data-centre addresses is likely to be challenged at least as often. Settle
  the Workday fetch approach before relying on the feed for those boards.

### What this replaces in the multi-user backlog

| Backlog item | Outcome |
|---|---|
| M2.1 to M2.3, M2.5, M2.6 (cloud database, accounts, cloud API, sync) | Not needed for this direction |
| M2.4 (shared refresh job) | Becomes Phase 4 |
| M3 (onboarding) | Becomes Phase 3 |
| M4 (per-user filtering on the server) | Not needed: filtering stays local |

## 6. How to tell it works

- **Whole roadmap.** On a clean Windows 11 virtual machine with no Python,
  Node, Git or Claude installed: run the installer, create a profile, paste an
  API key, and complete one Greenhouse application up to the Submit gate.
  Repeat on an ARM laptop.
- **Phase 0.** A test page on another origin fails to open the chat socket and
  fails to post an upload. An agent turn that asks for a shell command is
  refused.

## 7. Unknowns to test early

The documentation does not settle these:

1. Whether the per-session API key through `env` works as described.
2. Whether the engine starts without Git Bash once the shell tool is removed.
3. Whether skills load from a plugin folder when project settings are excluded.
4. Whether Edge passes the same bot checks as Playwright's Chromium.
5. How long a Google sign-in lasts for an unverified project with read-only
   mail access, in "Testing" status and when published. This decides between
   Google sign-in and an app password for the Connect Gmail step.
6. Whether a user signing in with their own Claude subscription inside a
   third-party app counts as "offering claude.ai login". Only matters if the
   API key decision is revisited; ask Anthropic.

## Sources

- Agent SDK overview and quickstart (authentication, third-party login
  policy, branding): https://code.claude.com/docs/en/agent-sdk/overview.md,
  https://code.claude.com/docs/en/agent-sdk/quickstart.md
- Python options (`env`, `tools`, `disallowed_tools`, `can_use_tool`,
  `strict_mcp_config`, `cli_path`): https://code.claude.com/docs/en/agent-sdk/python.md
- Settings sources, connectors, skills and plugins:
  https://code.claude.com/docs/en/agent-sdk/claude-code-features.md
- Data retention, transcripts and telemetry switches:
  https://code.claude.com/docs/en/data-usage.md
- Windows requirements and Git Bash: https://code.claude.com/docs/en/setup.md
