"""Prepare the hosted database: migrate, create the two logins, grant access.

    python scripts/setup_cloud_db.py

Needs APPLYER_OWNER_URL (environment or .env). Creates `applyer_ingest` (the
scheduled refresh, public job data only) and `applyer_app` (this machine), and
appends their connection strings to .env. A login already in .env keeps its
password, so this is safe to re-run after a new migration. Prints no secrets.
"""

import secrets
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src import clouddb  # noqa: E402

LOGINS = {"applyer_ingest": "APPLYER_INGEST_URL", "applyer_app": "APPLYER_APP_URL"}


def _login_url(owner_url: str, user: str, password: str) -> str:
    u = urlsplit(owner_url)
    host = u.netloc.rpartition("@")[2]
    return urlunsplit((u.scheme, f"{user}:{password}@{host}", u.path, u.query, ""))


def main() -> int:
    from psycopg import sql

    owner_url = clouddb.setting("APPLYER_OWNER_URL")
    if not owner_url:
        print("APPLYER_OWNER_URL is not set (environment or .env)")
        return 1
    subprocess.run([sys.executable, "-m", "alembic", "-c", "cloud/alembic.ini",
                    "upgrade", "head"], cwd=ROOT, check=True)
    new_lines = []
    with clouddb.connect("APPLYER_OWNER_URL") as conn:
        for user, var in LOGINS.items():
            exists = conn.execute("SELECT 1 FROM pg_roles WHERE rolname=%s",
                                  (user,)).fetchone()
            if exists and clouddb.setting(var):
                print(f"{user}: kept")
                continue
            password = secrets.token_urlsafe(32)
            conn.execute(sql.SQL("{} ROLE {} LOGIN PASSWORD {}").format(
                sql.SQL("ALTER" if exists else "CREATE"),
                sql.Identifier(user), sql.Literal(password)))
            new_lines.append(f"{var}={_login_url(owner_url, user, password)}")
            print(f"{user}: {'password reset' if exists else 'created'}")
        conn.execute((ROOT / "cloud" / "grants.sql").read_text(encoding="utf-8"))
        conn.commit()
        if new_lines:
            env = ROOT / ".env"
            old = env.read_text(encoding="utf-8").splitlines() if env.exists() else []
            names = {line.partition("=")[0] for line in new_lines}
            kept = [line for line in old if line.partition("=")[0].strip() not in names]
            env.write_text("\n".join(kept + new_lines) + "\n", encoding="utf-8")
            print(f"wrote {', '.join(sorted(names))} to .env")
    return 0


if __name__ == "__main__":
    sys.exit(main())
