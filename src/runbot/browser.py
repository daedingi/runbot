"""Browser automation base: drives the installed browser with a profile Runbot owns."""

import os
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from playwright.sync_api import Download, Page

DEFAULT_CHANNEL = "msedge"


def default_profile_dir(channel: str = DEFAULT_CHANNEL) -> Path:
    """Return the folder that holds Runbot's browser profile for `channel`.

    The profile contains login cookies, so it lives outside the project and can
    never be committed. Each browser gets its own folder so that one browser
    never opens a profile written by another.
    """
    home = os.environ.get("RUNBOT_HOME")
    data_dir = Path(home) if home else Path(os.environ["LOCALAPPDATA"]) / "Runbot"
    return data_dir / "browser-profiles" / channel


@contextmanager
def open_browser(
    *, channel: str = DEFAULT_CHANNEL, headless: bool = True
) -> Iterator[Page]:
    """Open the installed browser with Runbot's profile and yield its tab.

    The profile keeps cookies between runs, so a site stays logged in after one
    manual login (`runbot browser login`). It is separate from the profile the
    person browses with every day.
    """
    # Imported here so that commands which never open a browser start fast.
    from playwright.sync_api import sync_playwright

    with sync_playwright() as playwright:
        context = playwright.chromium.launch_persistent_context(
            default_profile_dir(channel), channel=channel, headless=headless
        )
        try:
            yield context.pages[0]
        finally:
            context.close()


def save_download(download: Download, folder: Path) -> Path:
    """Keep a downloaded file in `folder` under the name the site gave it.

    The browser deletes its own copy when it closes, so a download that is not
    saved is lost.
    """
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / download.suggested_filename
    download.save_as(target)
    return target
