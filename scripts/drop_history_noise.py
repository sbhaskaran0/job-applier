"""One-off: drop captured form chrome from the active profile's history.json.

Rows like "Security code", "security input 1..7", "Start typing...",
"Search schools...", "Pick date..." and bracketed-GUID field keys are form
widgets the submit-time capture used to record, not answers. Since
`data.is_noise_entry` landed they are hidden from every reader and refused on
write; this removes the ones already on disk.

Dry run by default (prints what would go). Pass --apply to write, which keeps
a timestamped backup next to history.json. Run only with the user's OK.

    python scripts/drop_history_noise.py            # preview
    python scripts/drop_history_noise.py --apply    # write
"""

import json
import shutil
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src import config, data, profiles  # noqa: E402


def main(apply: bool) -> int:
    history = config.load_history()
    noise = [e for e in history if isinstance(e, dict) and data.is_noise_entry(e)]
    keep = [e for e in history if not (isinstance(e, dict) and data.is_noise_entry(e))]
    print(f"{len(history)} rows, {len(noise)} noise:")
    for e in noise:
        print(f"  - {e.get('question')!r} = {str(e.get('answer'))[:40]!r}")
    if not apply:
        print("dry run: nothing written (pass --apply to remove them)")
        return 0
    path = profiles.active().history_json
    if path.exists():
        backup = path.with_name(
            f"history.backup-{datetime.now().strftime('%Y%m%d-%H%M%S')}.json")
        shutil.copy2(path, backup)
        print(f"backup: {backup}")
    config.save_history(keep)
    print(f"wrote {len(keep)} rows")
    return 0


if __name__ == "__main__":
    sys.exit(main("--apply" in sys.argv[1:]))
