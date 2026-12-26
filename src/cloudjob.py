"""Start the scheduled refresh (docs/deploy-gcp.md) by hand.

`APPLYER_CLOUD_JOB` names it as `project/region/job`, in the environment or the
gitignored `.env`. The gcloud CLI starts it with this user's own Google login,
so no key is stored for it.
"""

import os
import shutil
import subprocess
import time
from pathlib import Path

from . import clouddb

_BUSY_MINUTES = 10
_started: float | None = None


def _gcloud() -> str | None:
    found = shutil.which("gcloud")
    if found:
        return found
    # The Windows installer does not always put it on PATH.
    path = Path(os.environ.get("LOCALAPPDATA", ""),
                "Google", "Cloud SDK", "google-cloud-sdk", "bin", "gcloud.cmd")
    return str(path) if path.is_file() else None


def start() -> None:
    """Start one run and return at once. Does nothing while a run started here
    may still be going. Raises RuntimeError with a reason fit to show the user."""
    global _started
    if _started is not None and time.monotonic() - _started < _BUSY_MINUTES * 60:
        return
    parts = (clouddb.setting("APPLYER_CLOUD_JOB") or "").split("/")
    if len(parts) != 3 or not all(parts):
        raise RuntimeError("APPLYER_CLOUD_JOB is not set")
    project, region, job = parts
    gcloud = _gcloud()
    if not gcloud:
        raise RuntimeError("the gcloud command is not installed")
    try:
        done = subprocess.run(
            [gcloud, "run", "jobs", "execute", job, f"--region={region}",
             f"--project={project}", "--async", "--quiet"],
            stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=45)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RuntimeError(f"gcloud did not answer ({type(exc).__name__})") from None
    if done.returncode:
        # Its output can name the project and the account, so it is not passed on.
        login = any(w in done.stderr.lower() for w in ("auth login", "reauth"))
        raise RuntimeError("the Google login has expired: run `gcloud auth login`" if login
                           else "Google Cloud refused to start it")
    _started = time.monotonic()


def finished() -> None:
    """The run's results have arrived, so the next one may start."""
    global _started
    _started = None
