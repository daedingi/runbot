"""The browser base, exercised with a real headless browser against a local site."""

from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from runbot.browser import default_profile_dir, open_browser, save_download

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
