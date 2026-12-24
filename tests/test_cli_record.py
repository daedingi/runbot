"""The record command, against the local test app and a made-up workbook."""

import logging
import os
import subprocess
import sys
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
from conftest import Site, describe_app
from fake_app import PASSWORD, SECOND_PASSWORD, SECOND_USER, USER
from fake_book import BARE, Line, write_book
from fake_person import Person
from fake_words import write_words
from playwright.sync_api import Dialog, Page
from playwright.sync_api import Error as BrowserError

from runbot import browser, csvfile
from runbot.accounts import register
from runbot.cli import build_parser, main
from runbot.logbook import MESSAGES, PHOTOS, REQUESTS, STEPS
from runbot.scenario import Layout

PLAN = {
    "TS-01": [
        Line(
            1, "주문 목록을 조회한다", "주문이 표시된다", case="TS-01-01", name="주문"
        ),
        Line(
            2,
            "주문을 선택하고 [승인]을 누른다",
            "「승인되었습니다.(M-201)」가 표시된다",
        ),
    ],
    "TS-02": [
        Line(1, "회원을 찾는다", "회원이 표시된다", case="TS-02-01", name="회원")
    ],
}


@pytest.fixture
def app(site: Site, sites_file: Path, tmp_path: Path) -> Site:
    """The local site, with its app described for recording as `app`."""
    words = write_words(tmp_path / "i18n")
    described = describe_app(site.url, labels=words, start="screens/orders")
    sites_file.write_text(described, encoding="utf-8")
    return site


@pytest.fixture
def plan(tmp_path: Path, layout: Layout) -> Path:
    """A workbook of two scenarios, with the layout it has in the settings."""
    return write_book(tmp_path / "plan_r3.xlsx", PLAN)


def at_the_keyboard(monkeypatch: pytest.MonkeyPatch, person: Person) -> None:
    """Put a stand-in for the person at the terminal."""
    monkeypatch.setattr("runbot.cli._at_terminal", lambda: True)
    monkeypatch.setattr("runbot.cli._keyboard", lambda: person)


def command(plan: Path, out: Path, *more: str) -> list[str]:
    return [
        "browser",
        "record",
        "--site",
        "app",
        "--scenario",
        str(plan),
        "--out",
        str(out),
        "--headless",
        *more,
    ]


def test_browser_record_keeps_a_record_of_the_run_where_asked(
    app: Site,
    plan: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    out = tmp_path / "기록"
    at_the_keyboard(monkeypatch, Person().types("1", "2 알림이 안 뜸", "q"))

    assert main(command(plan, out)) == 0

    shown = capsys.readouterr()
    assert shown.out == (
        "판정 2건(통과 1건, 실패 1건, 막힘 0건, 미실시 0건), "
        "메시지 0건(예상과 다름 0건), 요청 2건(실패 1건), 사진 2장을 "
        f"{out}에 적었습니다.\n"
    )
    assert [
        [row["Case No"], row["No"], row["판정"], row["사유·메모"], row["코드 대조"]]
        for row in csvfile.read_rows(out / STEPS)
    ] == [
        ["TS-01-01", "1", "통과", "", ""],
        ["TS-01-01", "2", "실패", "알림이 안 뜸", "예상 코드 안 뜸"],
    ]
    assert {row["경로"] for row in csvfile.read_rows(out / REQUESTS)} >= {
        "/app/screens/orders",
        "/app/no-such-picture.png",
    }
    assert len(list((out / PHOTOS).iterdir())) == 2
    # The person is shown each step in turn, and is asked for a command.
    assert f"기록을 {out}에 적습니다." in shown.err
    assert "[1/3] TS-01 · TS-01-01 주문 · No 1" in shown.err
    assert "[3/3] TS-02 · TS-02-01 회원 · No 1" in shown.err
    assert "\n> " in shown.err


def test_browser_record_goes_through_the_sheets_and_cases_asked_for(
    app: Site,
    plan: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    at_the_keyboard(monkeypatch, Person().types("1", "q"))

    assert main(command(plan, tmp_path / "기록", "--sheet", "TS-02")) == 0

    shown = capsys.readouterr().err
    assert "[1/1] TS-02 · TS-02-01 회원 · No 1" in shown
    assert "TS-01-01" not in shown


def test_browser_record_adds_to_a_folder_it_is_given_again(
    app: Site,
    plan: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    out = tmp_path / "기록"
    at_the_keyboard(monkeypatch, Person().types("1", "q"))
    assert main(command(plan, out)) == 0
    earlier = (out / STEPS).read_bytes()
    capsys.readouterr()
    at_the_keyboard(monkeypatch, Person().types("g 2", "3", "q"))

    assert main(command(plan, out)) == 0

    assert "이미 단계 1줄이 있어 이어서 적습니다." in capsys.readouterr().err
    assert (out / STEPS).read_bytes().startswith(earlier)
    assert [row["판정"] for row in csvfile.read_rows(out / STEPS)] == ["통과", "막힘"]


def test_browser_record_says_so_when_ctrl_c_ended_it(
    app: Site,
    plan: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    out = tmp_path / "기록"
    at_the_keyboard(monkeypatch, Person().types("1").presses_ctrl_c())

    assert main(command(plan, out)) == 130

    assert capsys.readouterr().out.startswith("Ctrl+C로 끝냈습니다. 판정 1건(통과 1건,")
    assert [row["판정"] for row in csvfile.read_rows(out / STEPS)] == ["통과"]


def test_browser_record_ends_in_order_when_the_browser_went_before_it_was_closed(
    app: Site,
    plan: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    out = tmp_path / "기록"
    opening = browser.open_browser
    lost = "BrowserContext.close: Target page, context or browser has been closed"

    @contextmanager
    def gone_first(**settings: Any) -> Iterator[Page]:
        # As when the person closes the window, or Ctrl+C takes the browser
        # along: by the time it is to be closed, there is nothing to close.
        with opening(**settings) as page:
            yield page
            raise BrowserError(lost)

    monkeypatch.setattr("runbot.browser.open_browser", gone_first)
    # What the command switches off to end quietly is put back after the test.
    monkeypatch.setattr(logging.getLogger("asyncio"), "level", logging.WARNING)
    at_the_keyboard(monkeypatch, Person().types("1", "q"))

    assert main(command(plan, out)) == 0

    shown = capsys.readouterr()
    assert shown.out.startswith("판정 1건(통과 1건,")
    assert "오류" not in shown.err
    assert [row["판정"] for row in csvfile.read_rows(out / STEPS)] == ["통과"]


def test_browser_record_ends_with_a_window_of_the_sites_own_still_unanswered(
    app: Site,
    plan: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    out = tmp_path / "기록"
    opening = browser.open_browser
    pages: list[Page] = []
    windows: list[Dialog] = []

    @contextmanager
    def watched(**settings: Any) -> Iterator[Page]:
        with opening(**settings) as page:
            pages.append(page)
            # Seen by the test as well, and answered by nobody.
            page.on("dialog", windows.append)
            yield page

    monkeypatch.setattr("runbot.browser.open_browser", watched)
    person = (
        Person()
        # Pressed without waiting for what comes of it, which is the question.
        .does(lambda: pages[0].dispatch_event(".cancel", "click"))
        .waits(lambda: windows)
        # The person leaves with the question still on the screen.
        .types("q")
    )
    at_the_keyboard(monkeypatch, person)

    assert main(command(plan, out)) == 0

    (asked,) = csvfile.read_rows(out / MESSAGES)
    assert [asked[name] for name in ("종류", "코드", "누른 답")] == [
        "확인 창",
        "M-205",
        "",
    ]


def test_browser_record_reports_a_site_it_could_not_open(
    app: Site,
    plan: Path,
    tmp_path: Path,
    sites_file: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    # Nothing listens where the settings say the site is.
    words = write_words(tmp_path / "i18n")
    sites_file.write_text(
        describe_app("http://127.0.0.1:9", labels=words), encoding="utf-8"
    )
    at_the_keyboard(monkeypatch, Person().types("1", "q"))

    assert main(command(plan, tmp_path / "기록")) == 1

    shown = capsys.readouterr()
    assert shown.err.startswith("오류: ")
    assert shown.out == ""


def test_browser_record_takes_verdicts_only_from_a_person_at_the_keyboard(
    app: Site, plan: Path, tmp_path: Path
) -> None:
    out = tmp_path / "기록"

    # A fresh process, because what counts is where its input really comes
    # from: here the null device, as for a command run unattended.
    result = subprocess.run(
        [sys.executable, "-m", "runbot", *command(plan, out)],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        encoding="utf-8",
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
        check=False,
    )

    assert result.returncode == 1
    assert "터미널" in result.stderr
    # It stopped before it made or opened anything.
    assert not out.exists()
    assert app.visits == []


def test_browser_record_finds_what_is_wrong_before_it_opens_the_browser(
    app: Site,
    plan: Path,
    tmp_path: Path,
    sites_file: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    out = tmp_path / "기록"
    at_the_keyboard(monkeypatch, Person().types("q"))

    def refused(*arguments: str) -> str:
        assert main(["browser", "record", "--headless", *arguments]) == 1
        return capsys.readouterr().err

    known = ["--site", "app", "--scenario", str(plan)]
    unknown_site = refused("--site", "ap", "--scenario", str(plan), "--out", str(out))
    no_such_place = refused(*known, "--out", str(tmp_path / "없는 곳" / "기록"))
    no_workbook = refused(
        "--site", "app", "--scenario", str(tmp_path / "없는 판.xlsx"), "--out", str(out)
    )
    no_such_sheet = refused(*known, "--out", str(out), "--sheet", "TS-09")
    sites_file.write_text(describe_app(app.url, record=None), encoding="utf-8")
    untold = refused(*known, "--out", str(out))

    assert "'ap'" in unknown_site
    assert "없는 곳" in no_such_place
    assert "없는 판.xlsx" in no_workbook
    assert "TS-09" in no_such_sheet
    assert "[app.record]" in untold
    # None of them made the folder, and none of them opened the site.
    assert not out.exists()
    assert app.visits == []


def test_record_shows_the_window_and_wants_to_be_told_where_to_keep_the_record() -> (
    None
):
    parser = build_parser()
    needed = ["--site", "app", "--scenario", "plan.xlsx", "--out", "기록"]

    asked = parser.parse_args(["browser", "record", *needed, "--site", "shop"])

    # A person works in the window, so it is there unless asked not to be.
    assert asked.headless is False
    assert asked.site == ["app", "shop"]
    assert (asked.sheet, asked.case) == ([], [])
    # Windows for each of the people are opened only when asked for.
    assert asked.people is False
    for left_out in ("--site", "--scenario", "--out"):
        at = needed.index(left_out)
        with pytest.raises(SystemExit):
            parser.parse_args(["browser", "record", *needed[:at], *needed[at + 2 :]])


SEATS = """
[people."접수"]
actors = ["담당자"]
accounts = ["clerk"]

[people."승인자"]
accounts = ["boss"]
"""
TURNS = {
    "TS-01": [
        Line(1, "주문을 조회한다", "주문이 표시된다", case="TS-01-01", name="주문"),
        Line(2, "주문을 살펴본다", "주문이 표시된다", role="승인자"),
    ]
}


@pytest.fixture
def seated_plan(
    app: Site, sites_file: Path, scenario_file: Path, tmp_path: Path, layout: Layout
) -> Path:
    """A workbook two people take turns in, with an account for each of them."""
    words = write_words(tmp_path / "i18n")
    sites_file.write_text(describe_app(app.url, labels=words), encoding="utf-8")
    scenario_file.write_text(BARE + SEATS, encoding="utf-8")
    register("clerk", "app", USER, PASSWORD)
    register("boss", "app", SECOND_USER, SECOND_PASSWORD)
    return write_book(tmp_path / "plan_r4.xlsx", TURNS)


def test_browser_record_opens_windows_for_each_of_the_people_when_asked(
    app: Site,
    seated_plan: Path,
    tmp_path: Path,
    runbot_home: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    out = tmp_path / "기록"
    at_the_keyboard(monkeypatch, Person().types("1", "1", "q"))

    assert main(command(seated_plan, out, "--people")) == 0

    shown = capsys.readouterr()
    assert shown.out.startswith("판정 2건(통과 2건,")
    assert "Runbot이 로그인하는 창(계정): 접수(clerk), 승인자(boss)" in shown.err
    assert app.app.attempts == [(USER, True), (SECOND_USER, True)]
    assert app.app.sessions == {}
    judged = [row for row in csvfile.read_rows(out / STEPS) if row["판정"] == "통과"]
    assert [row["화면"] for row in judged] == [
        "접수 1: /app/main",
        "승인자 1: /app/main",
    ]
    # Runbot's own profile, with whatever it is signed in to, was not used.
    assert not (runbot_home / "browser-profiles").exists()


@pytest.mark.parametrize(
    ("more", "named"),
    [(["--mode", "en"], "--people"), (["--people", "--mode", "eng"], "'eng'")],
    ids=["without the people", "a mode the site has not"],
)
def test_browser_record_refuses_a_mode_it_cannot_open_windows_in(
    app: Site,
    seated_plan: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    more: list[str],
    named: str,
) -> None:
    out = tmp_path / "기록"
    at_the_keyboard(monkeypatch, Person().types("q"))

    assert main(command(seated_plan, out, *more)) == 1
    assert named in capsys.readouterr().err
    assert not out.exists()
    assert app.visits == []


def test_browser_record_signs_the_people_out_when_ctrl_c_ends_it(
    app: Site,
    seated_plan: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    out = tmp_path / "기록"
    at_the_keyboard(monkeypatch, Person().types("1").presses_ctrl_c())

    assert main(command(seated_plan, out, "--people")) == 130

    assert capsys.readouterr().out.startswith("Ctrl+C로 끝냈습니다. 판정 1건(통과 1건,")
    assert app.app.sessions == {}


def test_browser_record_finds_what_is_wrong_with_the_people_before_it_opens_anything(
    app: Site,
    seated_plan: Path,
    tmp_path: Path,
    scenario_file: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    out = tmp_path / "기록"
    at_the_keyboard(monkeypatch, Person().types("q"))
    scenario_file.write_text(BARE + SEATS.replace("boss", "bos"), encoding="utf-8")

    assert main(command(seated_plan, out, "--people")) == 1
    assert "'bos'" in capsys.readouterr().err
    assert not out.exists()
    assert app.visits == []

    # A run that does not ask for the windows has no use for the accounts.
    assert main(command(seated_plan, out)) == 0
    assert app.app.attempts == []


def test_browser_record_takes_a_helper_only_where_the_settings_let_it(
    app: Site,
    plan: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    out = tmp_path / "기록"
    at_the_keyboard(monkeypatch, Person())

    assert main(command(plan, out, "--helper")) == 1

    assert "세션이 조작해도 되는 사이트가 없습니다" in capsys.readouterr().err
    assert not out.exists()


def test_browser_record_works_for_a_helper_and_shuts_the_door_after_it(
    app: Site,
    sites_file: Path,
    plan: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    out = tmp_path / "기록"
    described = sites_file.read_text("utf-8").replace(
        "auto_login = true", "auto_login = true\nhelper = true"
    )
    screens = """
[app.screens."주문"]
path = "screens/orders"
press = { "조회" = "button.search" }
"""
    sites_file.write_text(described + screens, encoding="utf-8")
    codes: list[int] = []

    def helps() -> None:
        for words in (["press", "조회"], ["judge", "TS-01-01", "1", "실패", "빔"]):
            codes.append(main(["browser", "hand", *words]))

    other = threading.Thread(target=helps, daemon=True)
    person = Person().does(other.start).waits(lambda: not other.is_alive()).types("q")
    at_the_keyboard(monkeypatch, person)

    # Not a site with accounts of its own to sign in: the browser's profile.
    assert main(command(plan, out, "--helper")) == 0

    assert codes == [0, 0]
    assert [
        [row["No"], row["판정"], row["사유·메모"]]
        for row in csvfile.read_rows(out / STEPS)
    ] == [["1", "실패", "세션 판정: 빔"]]
    assert "세션: press 조회" in capsys.readouterr().err
    assert main(["browser", "hand", "look"]) == 1
    assert "떠 있지 않습니다" in capsys.readouterr().err
