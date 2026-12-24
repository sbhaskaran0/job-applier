"""CloudBackend: the JSON files, plus an upload after every save.

Reads and writes go to the same files as FileBackend, so switching
JOB_APPLIER_DATASTORE back to "file" needs no conversion. See src/personal.py.
"""

from .file_backend import FileBackend


class CloudBackend(FileBackend):
    """Selected by JOB_APPLIER_DATASTORE=cloud."""

    def save_history(self, history: list) -> None:
        from .. import data, personal   # deferred: both import config, which imports this
        super().save_history(data.with_ids(history))
        personal.push_soon()

    def save_applications(self, applications: list) -> None:
        from .. import data, personal
        super().save_applications(data.with_ids(applications))
        personal.push_soon()
