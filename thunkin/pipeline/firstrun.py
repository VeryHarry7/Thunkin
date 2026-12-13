"""The first-run message (PRD section 9), shown once; the marker is `$THUNKIN_CACHE/first_run`."""

import os
from pathlib import Path

FIRST_RUN_MESSAGE = """\
Welcome to Thunkin.

Thunkin is a tool for editing video content that you have the rights to (your own work, or
material you are licensed to modify). It works only on files you give it and never downloads
video or images from the internet. Do not use it to redistribute edited copyrighted material.
Edited videos are tagged "edited with thunkin" in their metadata.

This message is shown once.
"""


def cache_dir() -> Path:
    return Path(os.environ.get("THUNKIN_CACHE", Path.home() / ".cache" / "thunkin"))


def first_run_marker() -> Path:
    return cache_dir() / "first_run"


def first_run_message_due() -> str | None:
    """The message if this is the first run (and records that it was shown), else None.

    If the cache directory cannot be written the message is shown every time rather than never.
    """
    marker = first_run_marker()
    if marker.exists():
        return None
    try:
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text("shown\n", encoding="utf-8")
    except OSError:
        pass
    return FIRST_RUN_MESSAGE
