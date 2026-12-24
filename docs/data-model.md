# Data model: the hosted database

Job Applier can keep its data in a hosted Postgres database (Neon) with a
scheduled refresh running on Google Cloud. It is optional: with
`JOB_APPLIER_DATASTORE=file`, the default, everything stays in local files.

## Three domains, no shared tables

| Domain | Question it answers | Home |
|---|---|---|
| Work | What are we building? | taskman, a separate system |
| Market | What jobs exist? | schema `sourcing`: public job data |
| Candidate | What did I apply to, and what did I say? | schema `applying`: personal data |

`applying` may reference `sourcing`, never the reverse. The scheduled refresh
logs in as `applyer_ingest`, which has no access to `applying`. The user's
machine logs in as `applyer_app`, which has both. Neither can change tables.

These are not taskman nodes on purpose. taskman has no natural keys, so nothing
would stop one posting being stored twice; its statuses must all map to a work
state; its API writes one node per call; and any of its keys can read everything.

## Tables

Every solid line is a foreign key. Definitions are in
`cloud/migrations/versions/0001_initial.py`.

```mermaid
erDiagram
    COMPANIES ||--o{ BOARDS : "has"
    COMPANIES ||--o{ POSTINGS : "offers"
    BOARDS ||--o{ POSTINGS : "lists"
    POSTINGS ||--o{ POSTING_LOCATIONS : "located in"
    REFRESH_RUNS ||--o{ BOARD_FETCHES : "includes"
    BOARDS ||--o{ BOARD_FETCHES : "result of"
    BOARDS |o--o{ CANDIDATE_BOARDS : "adopted"

    COMPANIES {
        uuid id PK
        text name_norm UK
    }
    BOARDS {
        uuid id PK
        uuid company_id FK
        text ats
        text slug
        bool active
    }
    POSTINGS {
        uuid id PK
        uuid board_id FK
        uuid company_id FK
        text external_id
        text title_norm
        bool is_primary
        timestamp first_seen
        text jd_hash
        bigint changed_run
        timestamp removed_at
        text description
    }
    POSTING_LOCATIONS {
        uuid posting_id FK
        text name
    }
    REFRESH_RUNS {
        uuid id PK
        bigint run_no UK
        timestamp run_at
    }
    BOARD_FETCHES {
        uuid run_id FK
        uuid board_id FK
        text result
    }
    CANDIDATE_BOARDS {
        uuid id PK
        text source
        text source_key
        uuid board_id FK
    }
```

```mermaid
erDiagram
    PROFILES ||--o{ APPLICATIONS : "makes"
    PROFILES ||--o{ ANSWERS : "owns"
    COMPANIES ||--o{ APPLICATIONS : "received"
    COMPANIES |o--o{ ANSWERS : "scoped to"
    POSTINGS |o--o{ APPLICATIONS : "through"
    APPLICATIONS ||--o{ APPLICATION_ANSWERS : "contains"
    ANSWERS |o--o{ APPLICATION_ANSWERS : "reused as"

    PROFILES {
        uuid id PK
        text name UK
    }
    APPLICATIONS {
        uuid id PK
        uuid profile_id FK
        uuid company_id FK
        uuid posting_id FK
        text title_norm
        date applied_on
        text status
        text outcome
    }
    ANSWERS {
        uuid id PK
        uuid profile_id FK
        uuid company_id FK
        text scope
        text question_norm
        text answer
    }
    APPLICATION_ANSWERS {
        uuid id PK
        uuid application_id FK
        uuid answer_id FK
        text question
        text answer
    }
```

| Table | Unique on |
|---|---|
| `companies` | `name_norm` |
| `boards` | `ats` + `slug` |
| `postings` | `board_id` + `external_id`; one primary per `company_id` + `title_norm` |
| `applications` | `profile_id` + `company_id` + `title_norm` + `applied_on` |
| `answers` | `profile_id` + `scope` + `company_id` + `question_norm` (blank company counts as a value) |

## Rules

- **Ids are permanent.** The app makes them, so an insert can be retried. Text
  keys are constraints, never identity.
- **Company + title is one job.** There is no roles table. Each group has one
  `is_primary` posting: the first found, until it is removed.
- **A feed card** links to the primary posting if it passes the user's criteria,
  else to the earliest listing that does. It shows the locations of the passing
  listings and the newest of their dates. Same title and location always merge.
- **`postings` holds jobs; `board_fetches` is the refresh log.** It records
  whether each board could be read in each run, so a posting that was taken
  down can be told from a board that failed. Kept 90 days.
- **`description` is null** when never fetched, or 30 days after the posting was
  removed. `jd_hash` stays, so a client that has the text keeps it.
- **One `applications` row per time applied.** A retry updates the latest row. A
  submission confirmed on a later day than one already confirmed adds a row.
- **Company-scoped answers belong to one company.** Other answers are shared.
- **Anything that depends on personal criteria is computed locally**, never
  stored in `sourcing`.
- **EEO answers, passwords and form chrome are never uploaded**
  (`personal.is_private`).

## How data moves

```mermaid
flowchart LR
    W["watchlist.yaml<br/>(edited by hand)"] -->|"src/sync.py, when it changes"| B[("sourcing.boards")]
    B --> I["src/ingest.py<br/>daily Cloud Run job,<br/>or Refresh on this machine"]
    ATS["public job boards"] --> I
    I -->|"only rows whose hash changed"| P[("sourcing.postings")]
    P -->|"src/sync.py: rows newer<br/>than the last run seen"| L[("data/postings.db")]
    L --> UI["Postings page, /find-jobs, digest"]
    S["submit, save_answer"] --> J["applications.json<br/>history.json"]
    J -->|"src/personal.py: records<br/>whose hash changed"| A[("applying.*")]
```

Screens and tools read only the local copies. If the database is unreachable,
postings are as old as the last sync and saves wait in the JSON files; nothing
is lost and nothing blocks. `python -m src.personal restore` rebuilds the JSON
files from the database, without the EEO answers, which were never uploaded.

## Setting it up

1. Create a Neon project. Put its owner connection string in `.env` as
   `APPLYER_OWNER_URL` (gitignored).
2. `python scripts/setup_cloud_db.py` creates the tables and both logins, and
   writes `APPLYER_APP_URL` and `APPLYER_INGEST_URL` to `.env`.
3. `python scripts/migrate_to_neon.py` reports what would be copied; add
   `--apply` to copy it.
4. Set `JOB_APPLIER_DATASTORE=cloud` in `.env` and restart Claude Code and the
   web app. To go back, set it to `file`: the local files are always current.
5. Optional: schedule the refresh, see [deploy-gcp.md](deploy-gcp.md).

After changing the schema, add a migration in `cloud/migrations/versions/` and
run step 2 again; existing logins keep their passwords.

Tests against Postgres need `APPLYER_TEST_DATABASE_URL` set to a throwaway
database whose name contains "test". CI runs them; locally they skip without it.
