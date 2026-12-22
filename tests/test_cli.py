"""The command line, exercised with a real headless browser against a local site."""

import re
from typing import TYPE_CHECKING

import pytest

from runbot.browser import open_browser
from runbot.cli import build_parser, main

if TYPE_CHECKING:
    from conftest import Site


def test_no_command_lists_what_runbot_can_do(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert main([]) == 0

    assert "browser" in capsys.readouterr().out


def test_browser_check_reports_the_browser_it_controls(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert main(["browser", "check"]) == 0

    assert re.search(r"msedge \d+\.\d+\.\d+\.\d+", capsys.readouterr().out)


def test_browser_check_fails_cleanly_when_the_browser_cannot_start(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert main(["browser", "check", "--channel", "no-such-browser"]) == 1

    assert "no-such-browser" in capsys.readouterr().err


def test_only_login_shows_the_browser_window_by_default() -> None:
    parser = build_parser()

    login = parser.parse_args(["browser", "login", "https://example.com"])
    check = parser.parse_args(["browser", "check"])

    assert login.headless is False
    assert check.headless is True


def test_browser_login_waits_for_the_person_then_keeps_the_session(
    site: Site, monkeypatch: pytest.MonkeyPatch
) -> None:
    visits_when_asked: list[str] = []

    def press_enter(prompt: str = "") -> str:
        visits_when_asked.extend(site.visits)
        return ""

    monkeypatch.setattr("builtins.input", press_enter)

    assert main(["browser", "login", site.url + "/login", "--headless"]) == 0

    assert "/login" in visits_when_asked
    with open_browser() as page:
        page.goto(site.url + "/me")
        assert page.inner_text("body") == "user=runbot"


def test_browser_login_fails_cleanly_without_a_keyboard(
    site: Site, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def no_keyboard(prompt: str = "") -> str:
        raise EOFError

    monkeypatch.setattr("builtins.input", no_keyboard)

    assert main(["browser", "login", site.url + "/login", "--headless"]) == 1

    assert capsys.readouterr().err
