"""Sweeping screens, with a real headless browser against the local test app.

The browser is opened once for the whole file; every test starts signed out.
"""

import json
from collections.abc import Iterator
from pathlib import Path

import pytest
from conftest import Site, describe_app, serve_site
from fake_app import LABELS, PASSWORD, USER
from playwright.sync_api import Page

from runbot.accounts import register
from runbot.browser import open_browser
from runbot.errors import RunbotError
from runbot.signin import sign_in
from runbot.sites import find
from runbot.sweep import HEADER, Report, looking, read_addresses, ready, sweep

LABEL_ROWS, CONTRAST_ROWS = "라벨", "대비"


@pytest.fixture(scope="module")
def shared_site() -> Iterator[Site]:
    with serve_site() as site:
        yield site


@pytest.fixture(scope="module")
def page(shared_site: Site, tmp_path_factory: pytest.TempPathFactory) -> Iterator[Page]:
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("RUNBOT_HOME", str(tmp_path_factory.mktemp("runbot-home")))
        with open_browser() as shared_page:
            yield shared_page


@pytest.fixture
def labels(tmp_path: Path) -> Path:
    """The file that lists the labels the app has a translation for."""
    path = tmp_path / "labels.json"
    path.write_text(json.dumps(LABELS, ensure_ascii=False), encoding="utf-8")
    return path


@pytest.fixture(autouse=True)
def fresh_app(page: Page, shared_site: Site, sites_file: Path, labels: Path) -> None:
    """Start signed out, with the app described and nothing on its record."""
    page.context.clear_cookies()
    shared_site.app.attempts.clear()
    shared_site.app.sessions.clear()
    described = describe_app(shared_site.url, labels=labels)
    sites_file.write_text(described, encoding="utf-8")


def screens(report: Report) -> list[tuple[str, str]]:
    """How each screen came up, and the note about it, in the order visited."""
    return [(row[1], row[7]) for row in report.rows[1:] if not row[2]]


def findings(report: Report, check: str, verdict: str) -> dict[str, list[str]]:
    """The rows one check gave one verdict, by the place each was found."""
    return {row[5]: row for row in report.rows if row[2] == check and row[3] == verdict}


def test_finds_label_keys_shown_in_place_of_their_text(page: Page) -> None:
    site = find("app")

    report = sweep(page, site, [site.address("screens/labels")], ["labels"])

    assert report.rows[0] == HEADER
    known = findings(report, LABEL_ROWS, "키 그대로 보임")
    assert {place: row[4] for place, row in known.items()} == {
        "label.field": "LBL_NAME",
        "input@placeholder": "LBL_SEARCH",
        "p.two": "LBL_RESULT",
    }
    # The text around a key is kept, to find the place by.
    assert known["p.two"][7] == "LBL_RESULT: 확인"
    shaped = findings(report, LABEL_ROWS, "키 모양")
    assert {place: row[4] for place, row in shaped.items()} == {
        "p.message": "MSG-0123",
        "p.data": "LBL_NOT_IN_ANY_FILE",
    }


def test_a_screen_with_nothing_wrong_gives_one_row(page: Page) -> None:
    site = find("app")

    report = sweep(page, site, [site.address("screens/clean")])

    assert report.rows[1:] == [[site.address("screens/clean"), "열림", *[""] * 6]]
    assert (report.asked, report.opened, report.stopped) == (1, 1, None)


def test_measures_text_against_what_is_behind_it(page: Page) -> None:
    site = find("app")
    address = site.address("screens/contrast")

    with looking(page, site, ["dark"]):
        report = sweep(page, site, [address], ["contrast"], modes=["dark"])

    low = {
        place: row[7] for place, row in findings(report, CONTRAST_ROWS, "낮음").items()
    }
    assert low == {
        "p.hard-coded": "글자 #333333 · 배경 #121212 · 대비 1.5 · 기준 4.5",
        # Too faint at this size; the same grey in large type passes.
        "p.grey": "글자 #777777 · 배경 #121212 · 대비 4.2 · 기준 4.5",
        # A see-through background is laid over what is under it.
        "p.veil": "글자 #999999 · 배경 #898989 · 대비 1.2 · 기준 4.5",
        # Faded text is measured as faded.
        "p.faint": "글자 #545454 · 배경 #121212 · 대비 2.5 · 기준 4.5",
        "button.off": "글자 #555555 · 배경 #444444 · 대비 1.3 · 기준 4.5 · 비활성",
    }
    assert list(findings(report, CONTRAST_ROWS, "잴 수 없음")) == ["p.photo"]


def test_the_same_screen_reads_differently_without_the_mode(page: Page) -> None:
    site = find("app")

    report = sweep(page, site, [site.address("screens/contrast")], ["contrast"])

    assert "p.hard-coded" not in findings(report, CONTRAST_ROWS, "낮음")


def test_a_screen_in_the_wrong_mode_is_not_passed_as_clean(
    page: Page, shared_site: Site, sites_file: Path
) -> None:
    sites_file.write_text(
        describe_app(shared_site.url, dark_proof="body.never"), encoding="utf-8"
    )
    site = find("app")

    with looking(page, site, ["dark"]):
        report = sweep(
            page, site, [site.address("screens/contrast")], ["contrast"], modes=["dark"]
        )

    assert screens(report) == [("모드 미적용", "dark")]
    assert len(report.rows) == 2
    assert report.opened == 0


def test_a_mode_does_not_outlast_the_sweep(page: Page) -> None:
    site = find("app")
    address = site.address("screens/labels")

    with looking(page, site, ["dark", "en"]):
        page.goto(address)
        assert page.locator('html[lang="en"]').count() == 1
        assert [cookie["name"] for cookie in page.context.cookies()] == ["theme"]

    page.goto(address)
    assert page.locator('html[lang="ko"]').count() == 1
    assert page.context.cookies() == []


def test_names_the_modes_a_site_has_when_asked_for_another(page: Page) -> None:
    site = find("app")

    with pytest.raises(RunbotError) as failure, looking(page, site, ["sepia"]):
        pass

    assert "dark, en" in str(failure.value)


def test_says_which_screens_did_not_come_up(page: Page) -> None:
    site = find("app")
    paths = ["screens/broken", "screens/denied", "screens/clean"]

    report = sweep(page, site, [site.address(path) for path in paths], ["contrast"])

    assert screens(report) == [
        ("열리지 않음", "HTTP 500"),
        ("오류 화면", "401"),
        ("열림", ""),
    ]
    assert (report.asked, report.opened, report.stopped) == (3, 1, None)


def test_stops_when_the_sign_in_is_lost_on_the_way(
    page: Page, shared_site: Site
) -> None:
    register("clerk", "app", USER, PASSWORD)
    site = sign_in(page, "clerk")
    addresses = [site.address("screens/private"), site.address("main")]
    # The app forgets everyone, as when a session runs out.
    shared_site.app.sessions.clear()

    report = sweep(page, site, addresses, ["contrast"], signed_in=True, settle=1.5)

    assert screens(report) == [("로그인 풀림", "")]
    assert report.stopped is not None
    assert "screens/private" in report.stopped
    assert report.opened == 0


def test_checks_screens_behind_the_sign_in(page: Page) -> None:
    register("clerk", "app", USER, PASSWORD)
    site = sign_in(page, "clerk")

    report = sweep(page, site, [site.address("screens/private")], signed_in=True)

    assert screens(report) == [("열림", "")]
    assert list(findings(report, LABEL_ROWS, "키 그대로 보임")) == ["span.raw"]


def test_a_screen_that_asks_to_sign_in_is_not_passed_as_checked(page: Page) -> None:
    site = find("app")
    addresses = [site.address("screens/private"), site.address("screens/clean")]

    # Nobody signed in for this sweep, and the first screen is behind the sign-in.
    report = sweep(page, site, addresses)

    assert [status for status, _note in screens(report)] == ["로그인 필요", "열림"]
    assert len(report.rows) == 3
    assert (report.opened, report.stopped) == (1, None)


def test_a_screen_without_the_signed_in_mark_is_not_checked_as_signed_in(
    page: Page,
) -> None:
    register("clerk", "app", USER, PASSWORD)
    site = sign_in(page, "clerk")
    addresses = [site.address("screens/labels"), site.address("screens/private")]

    # The first screen is drawn without the frame that shows who is signed in.
    report = sweep(page, site, addresses, signed_in=True, settle=1.5)

    assert [status for status, _note in screens(report)] == [
        "로그인 표시 없음",
        "열림",
    ]
    assert list(findings(report, LABEL_ROWS, "키 그대로 보임")) == ["span.raw"]
    assert (report.opened, report.stopped) == (1, None)


def test_gives_up_when_screen_after_screen_fails(page: Page) -> None:
    site = find("app")

    report = sweep(page, site, [site.address("screens/broken")] * 7, ["contrast"])

    assert len(screens(report)) == 5
    assert report.stopped is not None
    assert report.opened == 0


def test_screens_the_site_refuses_do_not_end_the_sweep(page: Page) -> None:
    site = find("app")
    # As for an account that is not allowed on a run of screens.
    addresses = [site.address("screens/denied")] * 6 + [site.address("screens/clean")]

    report = sweep(page, site, addresses, ["contrast"])

    assert [status for status, _note in screens(report)] == [*["오류 화면"] * 6, "열림"]
    assert (report.opened, report.stopped) == (1, None)


def test_a_refused_screen_neither_counts_nor_breaks_a_run_of_failures(
    page: Page,
) -> None:
    site = find("app")
    broken, denied = site.address("screens/broken"), site.address("screens/denied")
    addresses = [broken, broken, denied, broken, broken, broken, broken]

    report = sweep(page, site, addresses, ["contrast"])

    # Stopped at the fifth that did not come up; the refused one was passed over.
    assert [status for status, _note in screens(report)] == [
        *["열리지 않음"] * 2,
        "오류 화면",
        *["열리지 않음"] * 3,
    ]
    assert report.stopped is not None


def test_reads_the_screens_to_sweep_from_a_file(tmp_path: Path) -> None:
    site = find("app")
    file = tmp_path / "screens.txt"
    file.write_text(
        f"# 훑을 화면\n\nscreens/clean\n  /app/screens/labels\n{site.url}/main\n",
        encoding="utf-8",
    )

    assert read_addresses(file, site) == [
        f"{site.url}/screens/clean",
        f"{site.url}/screens/labels",
        f"{site.url}/main",
    ]


@pytest.mark.parametrize(
    "content", ["", "# 주석뿐\n", "https://elsewhere.example/app/main\n"]
)
def test_refuses_a_file_it_cannot_sweep_from(tmp_path: Path, content: str) -> None:
    file = tmp_path / "screens.txt"
    file.write_text(content, encoding="utf-8")

    with pytest.raises(RunbotError):
        read_addresses(file, find("app"))


def test_will_not_look_for_label_keys_without_knowing_what_one_is(
    shared_site: Site, sites_file: Path
) -> None:
    sites_file.write_text(
        describe_app(shared_site.url, key_shape=False), encoding="utf-8"
    )
    site = find("app")

    with pytest.raises(RunbotError) as failure:
        ready(site, ["labels", "contrast"], [])

    assert "--check contrast" in str(failure.value)
    ready(site, ["contrast"], [])
