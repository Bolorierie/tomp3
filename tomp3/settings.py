"""Pet preferences that outlive a run: where it sat, which cat, what format.

Lives in the user's home rather than beside the audio - these describe the
pet, not the contents of a download folder, so pointing --out elsewhere
should not lose your cat.

Every read and write is best-effort. A settings file that cannot be parsed
or written is a nuisance, never a reason to fail to start.
"""
from __future__ import annotations

import json
import os

PATH = os.path.join(os.path.expanduser("~"), ".tomp3-pet.json")

DEFAULTS = {
    "x": None,              # None means "put me somewhere sensible"
    "y": None,
    "breed": "ginger",
    "audio_format": "mp3",
    "quality": "192",
    "scale": 2,
    "opacity": 0.95,        # bubble window alpha, 0.4-1.0
    "out_dir": None,        # None means "use the built-in default"
}


def load() -> dict:
    out = dict(DEFAULTS)
    try:
        with open(PATH, "r", encoding="utf-8") as fh:
            raw = json.load(fh)
        if isinstance(raw, dict):
            for k in DEFAULTS:
                if k in raw:
                    out[k] = raw[k]
    except (OSError, ValueError):
        pass
    return out


def save(values: dict) -> bool:
    """Merge and write. Returns False if it could not be persisted."""
    current = load()
    current.update({k: v for k, v in values.items() if k in DEFAULTS})
    try:
        tmp = PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(current, fh, indent=1)
        os.replace(tmp, PATH)       # atomic, so a crash cannot truncate it
        return True
    except OSError:
        return False
