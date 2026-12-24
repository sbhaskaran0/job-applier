"""Initial schema: `sourcing` (public job data) and `applying` (personal data).

`applying` may reference `sourcing`, never the reverse. Roles are created
outside this file because they carry passwords; the grants are in
`cloud/grants.sql`, applied by `scripts/setup_cloud_db.py`.

Ids are UUIDv7 made by the app, so an insert can be retried safely. Text keys
(ats + slug, company + title, ...) are unique constraints, never identity.
"""
from alembic import op

revision = "0001"
down_revision = None

_UP = """
CREATE SCHEMA sourcing;
CREATE SCHEMA applying;

CREATE TABLE sourcing.companies (
  id uuid PRIMARY KEY,
  name text NOT NULL,
  name_norm text NOT NULL UNIQUE,
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE sourcing.boards (
  id uuid PRIMARY KEY,
  company_id uuid NOT NULL REFERENCES sourcing.companies(id),
  ats text NOT NULL,
  slug text NOT NULL,
  active boolean NOT NULL DEFAULT true,      -- on the watchlist
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (ats, slug)
);
CREATE INDEX boards_company ON sourcing.boards (company_id);

-- run_no is the sync cursor: the ingest lock lets one run write at a time, so
-- a client that has seen run N has seen every change up to N.
CREATE TABLE sourcing.refresh_runs (
  id uuid PRIMARY KEY,
  run_no bigint GENERATED ALWAYS AS IDENTITY UNIQUE,
  run_at timestamptz NOT NULL,
  source text NOT NULL DEFAULT 'manual',
  total_scanned integer NOT NULL DEFAULT 0,
  new_count integer NOT NULL DEFAULT 0,
  removed_count integer NOT NULL DEFAULT 0,
  relisted_count integer NOT NULL DEFAULT 0
);

CREATE TABLE sourcing.board_fetches (
  run_id uuid NOT NULL REFERENCES sourcing.refresh_runs(id) ON DELETE CASCADE,
  board_id uuid NOT NULL REFERENCES sourcing.boards(id),
  result text NOT NULL CHECK (result IN ('ok', 'incomplete', 'failed')),
  reason text,
  postings integer NOT NULL DEFAULT 0,
  PRIMARY KEY (run_id, board_id)
);
CREATE INDEX board_fetches_board ON sourcing.board_fetches (board_id);

CREATE TABLE sourcing.postings (
  id uuid PRIMARY KEY,
  board_id uuid NOT NULL REFERENCES sourcing.boards(id),
  company_id uuid NOT NULL REFERENCES sourcing.companies(id),
  external_id text NOT NULL,
  title text NOT NULL,
  title_norm text NOT NULL,
  location text,
  remote boolean NOT NULL DEFAULT false,
  work_mode text,
  salary_min double precision,   -- some boards send an hourly rate (77.88)
  salary_max double precision,
  salary_source text,
  min_years integer,
  min_years_source text,
  url text,
  posted text,
  posted_at text,
  first_seen timestamptz NOT NULL,
  removed_at timestamptz,
  missed_runs integer NOT NULL DEFAULT 0,
  is_primary boolean NOT NULL DEFAULT false,
  meta_hash text,          -- everything the board sends except the description
  jd_hash text,            -- kept when an old description is dropped
  changed_run bigint NOT NULL REFERENCES sourcing.refresh_runs(run_no),
  description text,        -- null: never fetched, or dropped to save space
  UNIQUE (board_id, external_id),
  CHECK (NOT is_primary OR removed_at IS NULL)
);
CREATE INDEX postings_changed ON sourcing.postings (changed_run);
CREATE INDEX postings_group ON sourcing.postings (company_id, title_norm);
CREATE UNIQUE INDEX postings_one_primary ON sourcing.postings (company_id, title_norm)
  WHERE is_primary;

CREATE TABLE sourcing.posting_locations (
  posting_id uuid NOT NULL REFERENCES sourcing.postings(id) ON DELETE CASCADE,
  position integer NOT NULL,
  name text NOT NULL,
  kind text NOT NULL CHECK (kind IN ('city', 'region', 'remote')),
  PRIMARY KEY (posting_id, name)
);

CREATE TABLE sourcing.location_observations (
  raw text NOT NULL,
  canonical text NOT NULL,
  kind text NOT NULL,
  seen integer NOT NULL DEFAULT 1,
  last_seen timestamptz,
  PRIMARY KEY (raw, canonical)
);

-- Counts that depend on someone's search criteria stay on their machine.
CREATE TABLE sourcing.candidate_boards (
  id uuid PRIMARY KEY,
  source text NOT NULL,
  source_key text NOT NULL,
  company text,
  ats text,
  slug text,
  status text NOT NULL,
  active_count integer NOT NULL DEFAULT 0,
  board_id uuid REFERENCES sourcing.boards(id),
  first_seen timestamptz NOT NULL,
  last_probed timestamptz,
  UNIQUE (source, source_key)
);

CREATE TABLE applying.profiles (
  id uuid PRIMARY KEY,
  name text NOT NULL UNIQUE,
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE applying.applications (
  id uuid PRIMARY KEY,
  profile_id uuid NOT NULL REFERENCES applying.profiles(id),
  company_id uuid NOT NULL REFERENCES sourcing.companies(id),
  posting_id uuid REFERENCES sourcing.postings(id),
  title text NOT NULL,
  title_norm text NOT NULL,
  applied_on date NOT NULL,
  status text NOT NULL,
  url text,
  outcome text,
  outcome_date date,
  note text,
  version integer NOT NULL DEFAULT 1,
  updated_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (profile_id, company_id, title_norm, applied_on)
);
CREATE INDEX applications_posting ON applying.applications (posting_id);

CREATE TABLE applying.answers (
  id uuid PRIMARY KEY,
  profile_id uuid NOT NULL REFERENCES applying.profiles(id),
  company_id uuid REFERENCES sourcing.companies(id),
  scope text NOT NULL CHECK (scope IN ('evergreen', 'company', 'conditional')),
  question text NOT NULL,
  question_norm text NOT NULL,
  answer text NOT NULL,
  alternates jsonb NOT NULL DEFAULT '[]',
  answered_on date,
  version integer NOT NULL DEFAULT 1,
  updated_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE NULLS NOT DISTINCT (profile_id, scope, company_id, question_norm)
);

CREATE TABLE applying.application_answers (
  id uuid PRIMARY KEY,
  application_id uuid NOT NULL REFERENCES applying.applications(id) ON DELETE CASCADE,
  answer_id uuid REFERENCES applying.answers(id) ON DELETE SET NULL,
  position integer NOT NULL,
  question text NOT NULL,
  answer text NOT NULL,
  UNIQUE (application_id, position)
);
CREATE INDEX application_answers_answer ON applying.application_answers (answer_id);
"""


def upgrade() -> None:
    op.execute(_UP)


def downgrade() -> None:
    op.execute("DROP SCHEMA applying CASCADE; DROP SCHEMA sourcing CASCADE;")
