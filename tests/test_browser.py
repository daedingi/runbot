"""The browser base, exercised with a real headless browser against a local site."""

import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from runbot.browser import (
    default_profile_dir,
    open_browser,
    open_unsigned,
    save_download,
)

if TYPE_CHECKING:
    from conftest import Site


def test_profile_folder_follows_runbot_home(runbot_home: Path) -> None:
    assert default_profile_dir("msedge").is_relative_to(runbot_home)


def test_profile_folder_defaults_to_local_app_data(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("RUNBOT_HOME")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))

    assert default_profile_dir("msedge").is_relative_to(tmp_path)


def test_each_browser_gets_its_own_profile_folder() -> None:
    assert default_profile_dir("msedge") != default_profile_dir("chrome")


def test_login_survives_between_browser_sessions(site: Site) -> None:
    with open_browser() as page:
        page.goto(site.url + "/me")
        assert page.inner_text("body") == "user=anonymous"
        page.goto(site.url + "/login")

    with open_browser() as page:
        page.goto(site.url + "/me")
        assert page.inner_text("body") == "user=runbot"


def test_saved_download_outlives_the_browser(site: Site, tmp_path: Path) -> None:
    folder = tmp_path / "reports"

    with open_browser() as page:
        page.goto(site.url + "/files")
        with page.expect_download() as download:
            page.get_by_role("link", name="report").click()
        saved = save_download(download.value, folder)

    assert saved == folder / "report.csv"
    assert saved.read_text() == "name,amount\nrunbot,1\n"


def test_windows_of_an_unsigned_browser_each_keep_a_login_of_their_own(
    site: Site,
) -> None:
    with open_unsigned() as engine:
        one, other = engine.new_context().new_page(), engine.new_context().new_page()
        one.goto(site.url + "/login")
        one.goto(site.url + "/me")
        other.goto(site.url + "/me")

        assert one.inner_text("body") == "user=runbot"
        assert other.inner_text("body") == "user=anonymous"
        # A window the first one opens is logged in with it.
        with one.expect_popup() as opened:
            one.evaluate("window.open('/me')")
        assert opened.value.inner_text("body") == "user=runbot"

    # Nothing of it is kept: neither for the next such browser, nor in the profile.
    with open_unsigned() as engine:
        page = engine.new_context().new_page()
        page.goto(site.url + "/me")
        assert page.inner_text("body") == "user=anonymous"
    assert not default_profile_dir("msedge").exists()


# Opens an unsigned browser, presses Ctrl+C at its own console, and writes
# down whether it heard the Ctrl+C itself and whether the browser still works.
PRESSES_CTRL_C = """
import ctypes, signal, sys, time
from pathlib import Path
from runbot.browser import open_unsigned

heard = []
signal.signal(signal.SIGINT, lambda *told: heard.append(told[0]))
with open_unsigned() as engine:
    page = engine.new_context().new_page()
    page.goto(sys.argv[1] + "/me")
    ctypes.windll.kernel32.GenerateConsoleCtrlEvent(0, 0)
    until = time.monotonic() + 5
    while not heard and time.monotonic() < until:
        time.sleep(0.05)
    # Long enough for a browser that was told to close to be gone.
    page.wait_for_timeout(1500)
    page.goto(sys.argv[1] + "/one-table")
    Path(sys.argv[2]).write_text(f"{len(heard)} {page.inner_text('td')}", "utf-8")
"""


def test_ctrl_c_at_the_console_leaves_an_unsigned_browser_open(
    site: Site, tmp_path: Path
) -> None:
    result = tmp_path / "result.txt"
    hidden = subprocess.STARTUPINFO()
    hidden.dwFlags = subprocess.STARTF_USESHOWWINDOW
    hidden.wShowWindow = subprocess.SW_HIDE

    # A console of its own, because Ctrl+C goes to everything at a console.
    subprocess.run(
        [sys.executable, "-c", PRESSES_CTRL_C, site.url, str(result)],
        creationflags=subprocess.CREATE_NEW_CONSOLE,
        startupinfo=hidden,
        timeout=60,
        check=True,
    )

    # The program heard its Ctrl+C, and its browser went on working.
    assert result.read_text("utf-8") == "1 가"
