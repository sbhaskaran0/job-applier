"""Alembic environment for the hosted database. The URL is APPLYER_OWNER_URL
(environment or .env), or `-x url=...`; it is never written to a tracked file.

    python -m alembic -c cloud/alembic.ini upgrade head
"""

import sys
from pathlib import Path

from alembic import context
from sqlalchemy import create_engine, pool, text

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from src import clouddb  # noqa: E402

url = (context.get_x_argument(as_dictionary=True).get("url")
       or clouddb.setting("APPLYER_OWNER_URL"))
if not url:
    raise SystemExit("APPLYER_OWNER_URL is not set (see docs/deploy-gcp.md)")
engine = create_engine(url.replace("postgresql://", "postgresql+psycopg://", 1),
                       poolclass=pool.NullPool)
with engine.connect() as conn:
    # The bookkeeping table sits outside both domain schemas.
    conn.execute(text("CREATE SCHEMA IF NOT EXISTS meta"))
    conn.commit()
    context.configure(connection=conn, version_table_schema="meta")
    with context.begin_transaction():
        context.run_migrations()
