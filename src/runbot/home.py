"""Where Runbot keeps what it has to remember on this PC."""

import os
from pathlib import Path


def data_dir() -> Path:
    """Return the folder that holds Runbot's own files.

    Browser profiles and registered accounts live here. They contain login
    cookies and passwords, so the folder is outside the project and nothing in
    it can be committed. `RUNBOT_HOME` moves it.
    """
    home = os.environ.get("RUNBOT_HOME")
    return Path(home) if home else Path(os.environ["LOCALAPPDATA"]) / "Runbot"
