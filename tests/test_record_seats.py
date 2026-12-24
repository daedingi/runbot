"""Recording with a seat for each of the scenario's people, against the local test app.

A browser nobody is signed in to is opened once for the whole file. A
stand-in for the person (see fake_person.py) works the app and types the
verdicts; the windows it works in are the ones the recording opens.
"""

import signal
from collections.abc import Callable, Iterator, Sequence
from datetime import datetime
from pathlib import Path

import pytest
from conftest import Site, describe_app, serve_site
from fake_app import (
    PASSWORD,
    REFUSAL,
    SECOND_PASSWORD,
    SECOND_USER,
    THIRD_PASSWORD,
    THIRD_USER,
    USER,
)
from fake_book import BARE, Line, write_book
from fake_person import Person
from fake_words import write_words
from playwright.sync_api import Browser, Dialog, Page
from playwright.sync_api import Error as BrowserError
from test_record import Run, asked, heard, rows

from runbot import signin
from runbot.accounts import find as find_account
from runbot.accounts import register
from runbot.browser import open_unsigned, raise_front
from runbot.logbook import MESSAGES, REQUESTS, STEPS, Logbook
from runbot.marks import LEGEND
from runbot.record import read_indexes, record, record_seated
from runbot.scenario import read_layout, read_steps
from runbot.seats import plan
from runbot.sites import find

# One case that three people take turns at. Two of the workbook's actors are
# the same person, and one is somebody the settings say nothing of.
PLAN = [
    Line(
        1,
        "주문 목록을 조회한다",
        "주문이 표시된다",
        case="TS-01-01",
        name="주문 승인",
        role="접수 담당자",
    ),
    Line(
        2,
        "주문을 선택하고 [승인]을 누른다",
        "「승인되었습니다.(M-201)」가 표시된다",
        role="승인자",
    ),
    Line(3, "승인된 주문을 다시 조회한다", "주문이 표시된다", role="접수 담당자"),
    Line(4, "주문을 마감한다", "주문이 표시된다", role="담당자"),
    Line(5, "마감된 주문을 살펴본다", "주문이 표시된다", role="감사자"),
]
SEATS = """
[people."접수"]
actors = ["담당자", "접수 담당자"]
accounts = ["clerk"]

[people."승인자"]
accounts = ["boss"]
"""
MAIN, ORDERS = "/app/main", "/app/screens/orders"
# What Runbot notes of the sign-ins it makes itself.
IN = "'{0}' 창: Runbot이 사이트 'app'에 로그인했습니다(계정 {1})."
OUT = "'{0}' 창: Runbot이 사이트 'app'에서 로그아웃했습니다."
NOT_OUT = (
    "'{0}' 창: 사이트 'app'에 로그인된 표시가 없어 Runbot이 로그아웃하지 않았습니다."
)


@pytest.fixture(scope="module")
def shared_site() -> Iterator[Site]:
    with serve_site() as site:
        yield site


@pytest.fixture(scope="module")
def engine() -> Iterator[Browser]:
    with open_unsigned() as shared:
        yield shared


@pytest.fixture(autouse=True)
def fresh_app(
    engine: Browser,
    shared_site: Site,
    sites_file: Path,
    scenario_file: Path,
    tmp_path: Path,
) -> Iterator[None]:
    """Start with nobody signed in, no window open, and two accounts to seat."""
    app = shared_site.app
    app.attempts.clear()
    app.sessions.clear()
    app.one_at_a_time = False
    words = write_words(tmp_path / "i18n")
    sites_file.write_text(describe_app(shared_site.url, labels=words), encoding="utf-8")
    scenario_file.write_text(BARE + SEATS, encoding="utf-8")
    register("clerk", "app", USER, PASSWORD)
    register("boss", "app", SECOND_USER, SECOND_PASSWORD)
    yield
    for context in engine.contexts:
        context.close()


def make(
    engine: Browser,
    tmp_path: Path,
    person: Person,
    said: list[str] | None = None,
    *,
    plan_of: Sequence[Line] = PLAN,
    on: Sequence[str] = ("app",),
    modes: Sequence[str] = (),
) -> Run:
    """Make a seated recording of `plan_of` in the folder 기록, by `person`."""
    layout = read_layout()
    book_file = write_book(tmp_path / "plan_r3.xlsx", {"TS-01": plan_of})
    steps = read_steps(book_file, layout)
    chosen = [find(name) for name in on]
    book = Logbook(tmp_path / "기록", layout, datetime.now())
    book.open()
    told = [] if said is None else said
    summary = record_seated(
        engine,
        plan(layout, steps, chosen),
        chosen,
        steps,
        layout,
        read_indexes(chosen, layout),
        book,
        person,
        told.append,
        modes=modes,
        tick=20,
    )
    return Run(summary, told, book.folder)


def window(engine: Browser, seat: int, tab: int = -1) -> Page:
    """A window of the seat taken `seat`th in the run: its newest unless told.

    The first set of windows a recording makes is the one it waits on, which
    never has a window.
    """
    return engine.contexts[seat].pages[tab]


class At:
    """What the stand-in does at the windows of the run's seats."""

    def __init__(self, engine: Browser, site: Site) -> None:
        self._engine = engine
        self._site = site

    def goes(self, seat: int, path: str = ORDERS) -> Callable[[], object]:
        return lambda: window(self._engine, seat).goto(f"{self._site.url}{path}")

    def presses(self, seat: int, button: str) -> Callable[[], object]:
        return lambda: window(self._engine, seat).click(button)

    def sees(self, seat: int, selector: str) -> Callable[[], bool]:
        return lambda: window(self._engine, seat).locator(selector).is_visible()

    def signs_in(self, seat: int, user: str, password: str) -> Callable[[], None]:
        def act() -> None:
            page = window(self._engine, seat)
            page.fill(".sign-in input[name=user]", user)
            page.fill(".sign-in input[name=password]", password)
            page.click(".sign-in button.enter")

        return act

    def who(self, seat: int) -> str:
        return window(self._engine, seat).inner_text(".who")


@pytest.fixture
def at(engine: Browser, shared_site: Site) -> At:
    return At(engine, shared_site)


def notes(run: Run) -> list[str]:
    """What the record notes beside the verdicts."""
    return [row["사유·메모"] for row in run.rows(STEPS) if row["판정"] == "메모"]


def moves(said: Sequence[str]) -> list[str]:
    """What the person was told of windows opened and put in front."""
    ends = ("창을 엽니다.", "창을 앞으로 가져왔습니다.")
    return [line for line in said if line.endswith(ends)]


def test_each_of_the_people_has_windows_with_a_sign_in_of_their_own(
    engine: Browser, tmp_path: Path, shared_site: Site, at: At
) -> None:
    out = tmp_path / "기록"
    said: list[str] = []
    seen: list[object] = []
    person = (
        Person()
        .does(lambda: seen.append(at.who(1)))
        .does(at.goes(1))
        .does(at.presses(1, ".search"))
        .waits(asked(out, "/app/orders/list.json"))
        .types("1")
        # The second person has sat down, and the first is still signed in.
        .does(lambda: seen.append(at.who(2)))
        .does(lambda: seen.append(sorted(shared_site.app.sessions.values())))
        .does(at.goes(2))
        .does(at.presses(2, ".approve"))
        .waits(heard(said, "M-201"))
        .types("1", "q")
    )

    run = make(engine, tmp_path, person, said)

    assert seen == [USER, SECOND_USER, [SECOND_USER, USER]]
    filed = run.cells(REQUESTS, "창", "경로", "No", "담당")
    # Each thing under the window it happened in, by the seat's name.
    assert ["접수 1", "/app/orders/list.json", "1", "접수 담당자"] in filed
    assert ["승인자 1", "/app/orders/approve.json", "2", "승인자"] in filed
    assert {row[0] for row in filed} == {"접수 1", "승인자 1"}
    assert run.cells(MESSAGES, "창", "코드", "No") == [["승인자 1", "M-201", "2"]]
    first, second = (row for row in run.rows(STEPS) if row["판정"] == "통과")
    assert first["화면"] == f"접수 1: {ORDERS}"
    assert second["화면"] == f"승인자 1: {ORDERS}"
    # A picture says whose window it is of.
    assert ["-단계-접수.png" in name for name in run.pictures()] == [True, False, False]
    assert ["-승인자.png" in name for name in run.pictures()] == [False, True, True]
    told = "\n".join(said)
    assert "Runbot이 로그인하는 창(계정): 접수(clerk), 승인자(boss)" in told
    assert "직접 로그인하는 창: 감사자" in told
    assert "등록된 계정의 로그인과 로그아웃 말고는 화면을 누르지 않습니다" in told
    assert "   창: 접수\n" in told
    assert "   창: 승인자\n" in told
    assert "g 가기 · w 창 · q 끝" in told
    # Whoever Runbot signed in is signed out again when the run is over.
    assert shared_site.app.sessions == {}
    assert run.summary.notices == []


def test_runbot_signing_in_and_out_leaves_nothing_but_a_note(
    engine: Browser, tmp_path: Path, shared_site: Site, at: At
) -> None:
    said: list[str] = []
    person = Person().waits(at.sees(1, ".desk")).types("1", "q")

    run = make(engine, tmp_path, person, said)

    assert shared_site.app.attempts == [(USER, True), (SECOND_USER, True)]
    # Not the screens it went to, not what they asked for, not the question
    # the app asks before it signs someone out.
    assert run.rows(REQUESTS) == []
    assert run.rows(MESSAGES) == []
    assert [[row["No"], row["판정"], row["사유·메모"]] for row in run.rows(STEPS)] == [
        ["1", "메모", IN.format("접수", "clerk")],
        ["1", "통과", ""],
        ["2", "메모", IN.format("승인자", "boss")],
        ["2", "메모", OUT.format("접수")],
        ["2", "메모", OUT.format("승인자")],
    ]
    for secret in (USER, PASSWORD, SECOND_USER, SECOND_PASSWORD, "sign-", "whoami"):
        assert secret.encode() not in run.kept()
        assert secret not in "\n".join(said)
    # The one picture is of the screen the first person was signed in to.
    assert len(run.pictures()) == 1
    assert shared_site.app.sessions == {}


def test_puts_the_windows_of_the_step_in_front_when_its_actor_changes(
    engine: Browser, tmp_path: Path, at: At
) -> None:
    said: list[str] = []
    person = Person().types(
        # On to a step of the second person's, back to one of the first's,
        # and on to one of an actor who shares the first's seat.
        "1",
        "1",
        "1",
        "w 승인자",
        "w 없는 창",
        "w",
        "u",
        "q",
    )

    run = make(engine, tmp_path, person, said)

    assert moves(said) == [
        "'접수' 창을 엽니다.",
        "'승인자' 창을 엽니다.",
        "'접수' 창을 앞으로 가져왔습니다.",
        "'승인자' 창을 앞으로 가져왔습니다.",
        "'접수' 창을 앞으로 가져왔습니다.",
    ]
    assert any(
        "'없는 창': 그런 창도 사람도 없습니다. 열어 둔 창: 접수, 승인자" in line
        for line in said
    )
    # A step is photographed in its own windows, not in those that sat idle.
    third = [row for row in run.rows(STEPS) if row["판정"] == "통과"][2]
    assert (third["No"], third["화면"]) == ("3", f"접수 1: {MAIN}")
    assert third["사진"].endswith("-단계-접수.png")
    assert "; " not in third["사진"]


def test_says_so_once_when_the_person_works_at_another_seat_and_files_it_there(
    engine: Browser, tmp_path: Path, at: At
) -> None:
    out = tmp_path / "기록"
    said: list[str] = []
    person = (
        Person()
        .types("w 승인자")
        .does(at.goes(2))
        .does(at.presses(2, ".approve"))
        .waits(heard(said, "M-201"))
        .does(at.presses(2, ".search"))
        .waits(asked(out, "/app/orders/list.json"))
        .waits(heard(said, "조작하고 있습니다"))
        .types("1")
        # The second person's step: their windows are in front already.
        .does(at.presses(2, ".search"))
        .waits(asked(out, "/app/orders/list.json", times=2))
        .types("1", "q")
    )

    run = make(engine, tmp_path, person, said)

    assert [line for line in said if "조작하고 있습니다" in line] == [
        "'승인자' 창에서 조작하고 있습니다. 지금 단계는 '접수' 창의 단계입니다"
        "(w를 치면 그 창을 앞으로 가져옵니다). 기록에는 일이 난 창을 그대로 "
        "적습니다."
    ]
    # Filed under the step in front, and under the window it happened in.
    approval = next(
        row for row in run.rows(REQUESTS) if row["경로"] == "/app/orders/approve.json"
    )
    assert [approval[name] for name in ("창", "No", "담당")] == [
        "승인자 1",
        "1",
        "접수 담당자",
    ]
    assert run.cells(MESSAGES, "창", "No") == [["승인자 1", "1"]]
    first, second = (row for row in run.rows(STEPS) if row["판정"] == "통과")
    # The step's own windows, and the ones something happened in.
    assert first["화면"] == f"접수 1: {MAIN}; 승인자 1: {ORDERS}"
    assert [name.rsplit("-", 2)[1:] for name in first["사진"].split("; ")] == [
        ["메시지", "승인자.png"],
        ["단계", "접수.png"],
        ["단계", "승인자.png"],
    ]
    assert second["화면"] == f"승인자 1: {ORDERS}"
    assert moves(said) == [
        "'접수' 창을 엽니다.",
        "'승인자' 창을 엽니다.",
        # Not at the second step, whose windows the person had in front.
        "'접수' 창을 앞으로 가져왔습니다.",
    ]


def test_a_person_signs_in_by_hand_at_a_seat_without_an_account(
    engine: Browser, tmp_path: Path, shared_site: Site, at: At
) -> None:
    said: list[str] = []
    person = (
        Person()
        .types("g 5")
        .waits(at.sees(2, ".sign-in"))
        .does(at.signs_in(2, THIRD_USER, THIRD_PASSWORD))
        .waits(at.sees(2, ".desk"))
        .types("1", "q")
    )

    run = make(engine, tmp_path, person, said)

    assert moves(said) == ["'접수' 창을 엽니다.", "'감사자' 창을 엽니다."]
    assert (THIRD_USER, True) in shared_site.app.attempts
    paths = {
        row[1] for row in run.cells(REQUESTS, "창", "경로") if row[0] == "감사자 1"
    }
    assert paths == {MAIN, "/app/whoami"}
    for secret in (THIRD_USER, THIRD_PASSWORD, "sign-in"):
        assert secret.encode() not in run.kept()
    # Runbot signs out where it signed in, and nowhere else.
    assert list(shared_site.app.sessions.values()) == [THIRD_USER]
    assert notes(run) == [IN.format("접수", "clerk"), OUT.format("접수")]


def test_leaves_a_seat_to_the_person_when_the_site_refuses_its_account(
    engine: Browser, tmp_path: Path, shared_site: Site, at: At
) -> None:
    register("clerk", "app", USER, "wrong-guess")
    said: list[str] = []
    person = (
        Person()
        .does(at.presses(1, ".notice .no"))
        .does(at.signs_in(1, USER, PASSWORD))
        .waits(at.sees(1, ".desk"))
        .types("1", "q")
    )

    run = make(engine, tmp_path, person, said, plan_of=PLAN[:1])

    # One attempt of Runbot's, and then the person's own.
    assert shared_site.app.attempts == [(USER, False), (USER, True)]
    assert find_account("clerk").blocked
    refused = next(line for line in said if "거절" in line)
    assert refused.startswith("'접수' 창: 사이트 'app'이 계정 'clerk'의 로그인을 거절")
    assert REFUSAL in refused
    assert refused.endswith("이 창에서 직접 로그인하세요.")
    assert notes(run) == [
        "'접수' 창: Runbot이 사이트 'app'에 로그인하지 못했습니다(계정 clerk)."
    ]
    for secret in (USER, PASSWORD, "wrong-guess", REFUSAL, "sign-in"):
        assert secret.encode() not in run.kept()
    assert "wrong-guess" not in "\n".join(said)
    # The person signed in, so signing out is the person's to do as well.
    assert list(shared_site.app.sessions.values()) == [USER]


def test_ctrl_c_still_signs_out_whoever_runbot_signed_in(
    engine: Browser, tmp_path: Path, shared_site: Site, at: At
) -> None:
    person = Person().types("1").waits(at.sees(2, ".desk")).presses_ctrl_c()

    run = make(engine, tmp_path, person)

    assert run.summary.interrupted
    assert run.cells(STEPS, "No", "판정")[1] == ["1", "통과"]
    assert notes(run)[-2:] == [OUT.format("접수"), OUT.format("승인자")]
    assert shared_site.app.sessions == {}


def test_a_second_ctrl_c_gives_up_the_signing_out_that_is_left(
    engine: Browser,
    tmp_path: Path,
    shared_site: Site,
    at: At,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    signing_out = signin.sign_out

    def interrupted(page: Page, site: object, *, timeout: float = 30.0) -> None:
        signing_out(page, find("app"), timeout=timeout)
        # Pressed while the first of the two is being signed out.
        signal.raise_signal(signal.SIGINT)

    monkeypatch.setattr(signin, "sign_out", interrupted)
    person = Person().types("1").waits(at.sees(2, ".desk")).types("q")

    run = make(engine, tmp_path, person)

    assert list(shared_site.app.sessions.values()) == [SECOND_USER]
    assert run.summary.notices == [
        "Ctrl+C를 한 번 더 눌러 남은 로그아웃을 건너뛰었습니다. "
        "로그인된 채로 남은 창: 승인자(app)"
    ]
    assert notes(run)[-1] == OUT.format("접수")


def test_goes_on_without_a_seat_whose_windows_were_closed_and_opens_it_again(
    engine: Browser, tmp_path: Path, shared_site: Site, at: At
) -> None:
    said: list[str] = []
    seen: list[str] = []

    def close_every_window() -> None:
        for context in engine.contexts:
            for page in context.pages:
                page.close()

    person = (
        Person()
        .types("1")
        .waits(at.sees(2, ".desk"))
        # The first person's window is closed by hand; the second's is open.
        .does(lambda: window(engine, 1).close())
        .types("1")
        .waits(at.sees(1, ".desk"))
        .does(lambda: seen.append(at.who(1)))
        .does(close_every_window)
        .types("never read")
    )

    run = make(engine, tmp_path, person, said)

    assert moves(said) == [
        "'접수' 창을 엽니다.",
        "'승인자' 창을 엽니다.",
        "'접수' 창을 엽니다.",
    ]
    # Still signed in when it opened again, without another sign-in.
    assert seen == [USER]
    assert shared_site.app.attempts == [(USER, True), (SECOND_USER, True)]
    assert run.cells(STEPS, "No", "판정")[-3] == ["2", "통과"]
    assert not run.summary.interrupted
    # With every window closed the run is over, and the accounts are signed out.
    assert notes(run)[-2:] == [OUT.format("접수"), OUT.format("승인자")]
    assert shared_site.app.sessions == {}


def test_leaves_a_seat_signed_in_when_a_window_of_the_sites_own_is_unanswered(
    engine: Browser, tmp_path: Path, shared_site: Site, at: At
) -> None:
    said: list[str] = []
    windows: list[Dialog] = []
    person = (
        Person()
        .does(lambda: engine.contexts[1].on("dialog", windows.append))
        .does(at.goes(1))
        # Pressed without waiting for what comes of it: the question does.
        .does(lambda: window(engine, 1).dispatch_event(".cancel", "click"))
        .waits(heard(said, "확인 창이 떴습니다"))
        .types("q")
    )

    try:
        run = make(engine, tmp_path, person, said, plan_of=PLAN[:1])
    finally:
        for asking in windows:
            asking.dismiss()

    assert run.cells(MESSAGES, "창", "종류", "코드", "누른 답") == [
        ["접수 1", "확인 창", "M-205", ""]
    ]
    assert run.summary.notices == [
        "'접수' 창: 답하지 않은 창이 떠 있어 'app'에서 로그아웃하지 않았습니다."
    ]
    assert list(shared_site.app.sessions.values()) == [USER]


def test_signs_in_on_each_site_a_seat_has_an_account_for(
    engine: Browser,
    tmp_path: Path,
    shared_site: Site,
    sites_file: Path,
    scenario_file: Path,
) -> None:
    # The same app under the server's other name: to a browser, another site.
    twin_url = shared_site.url.replace("127.0.0.1", "localhost")
    described = sites_file.read_text(encoding="utf-8")
    sites_file.write_text(
        f'{described}\n[twin]\nlike = "app"\nurl = "{twin_url}/app"\n'
        "auto_login = true\n",
        encoding="utf-8",
    )
    register("clerk-twin", "twin", SECOND_USER, SECOND_PASSWORD)
    scenario_file.write_text(
        BARE + '[people."접수"]\nactors = ["접수 담당자"]\n'
        'accounts = ["clerk-twin", "clerk"]\n',
        encoding="utf-8",
    )
    out = tmp_path / "기록"
    seen: list[str] = []
    person = (
        Person()
        .does(lambda: seen.extend(page.inner_text(".who") for page in tabs()))
        .does(lambda: window(engine, 1).goto(f"{twin_url}{ORDERS}"))
        .does(lambda: window(engine, 1).click(".search"))
        .waits(asked(out, "/app/orders/list.json"))
        .types("1", "q")
    )

    def tabs() -> list[Page]:
        return engine.contexts[1].pages

    run = make(engine, tmp_path, person, plan_of=PLAN[:1], on=["app", "twin"])

    # A window each, in the order the sites were given to the run.
    assert seen == [USER, SECOND_USER]
    assert ["접수 2", "twin", "/app/orders/list.json"] in run.cells(
        REQUESTS, "창", "사이트", "경로"
    )
    assert notes(run) == [
        IN.format("접수", "clerk"),
        IN.format("접수", "clerk-twin").replace("'app'", "'twin'"),
        OUT.format("접수"),
        OUT.format("접수").replace("'app'", "'twin'"),
    ]
    assert shared_site.app.sessions == {}


def test_a_seat_without_an_account_opens_at_the_site_it_starts_at(
    engine: Browser,
    tmp_path: Path,
    shared_site: Site,
    sites_file: Path,
    scenario_file: Path,
) -> None:
    twin_url = shared_site.url.replace("127.0.0.1", "localhost")
    described = sites_file.read_text(encoding="utf-8")
    sites_file.write_text(
        f'{described}\n[twin]\nlike = "app"\nurl = "{twin_url}/app"\n',
        encoding="utf-8",
    )
    # One seat says where it starts and the other does not. The one that does
    # is closed and opened again, which takes it to the same place.
    scenario_file.write_text(
        BARE + '[people."접수 담당자"]\nstart_site = "twin"\n', encoding="utf-8"
    )
    opened: list[str] = []

    def look(seat: int) -> Callable[[], None]:
        return lambda: opened.append(window(engine, seat).url)

    person = (
        Person()
        .does(look(1))
        .types("1")
        .waits(lambda: len(engine.contexts) > 2 and bool(engine.contexts[2].pages))
        .does(look(2))
        .does(lambda: window(engine, 1).close())
        .types("w 접수 담당자")
        .waits(lambda: bool(engine.contexts[1].pages))
        .does(look(1))
        .types("q")
    )

    run = make(engine, tmp_path, person, plan_of=PLAN[:2], on=["app", "twin"])

    assert opened == [
        f"{twin_url}{MAIN}",
        f"{shared_site.url}{MAIN}",
        f"{twin_url}{MAIN}",
    ]
    # Nothing of the first site is in the window of the seat that starts elsewhere.
    sites_of = {tuple(row) for row in run.cells(REQUESTS, "창", "사이트")}
    assert ("접수 담당자 1", "app") not in sites_of
    assert ("접수 담당자 1", "twin") in sites_of
    assert ("승인자 1", "app") in sites_of


def test_a_window_opens_at_the_site_of_the_portal_its_step_is_done_on(
    engine: Browser,
    tmp_path: Path,
    shared_site: Site,
    sites_file: Path,
    scenario_file: Path,
) -> None:
    twin_url = shared_site.url.replace("127.0.0.1", "localhost")
    described = sites_file.read_text(encoding="utf-8")
    sites_file.write_text(
        f'{described}\n[twin]\nlike = "app"\nurl = "{twin_url}/app"\nportal = "Shop"\n',
        encoding="utf-8",
    )
    scenario_file.write_text(
        BARE + '[people."점장"]\nstart_site = "app"\n', encoding="utf-8"
    )
    taking_turns = [
        Line(1, "살펴본다", case="TS-01-01", role="손님", screen="[SHOP] 목록"),
        # No site says it is this portal, so it is the run's first.
        Line(2, "살펴본다", role="직원", screen="[창고] 목록"),
        # What the settings say of a seat goes before what its step says.
        Line(3, "살펴본다", role="점장", screen="[Shop] 목록"),
        # Asked for before its turn, by the first of its steps to name a portal.
        Line(4, "살펴본다", role="기사", screen="목록"),
        Line(5, "살펴본다", role="기사", screen="[Shop] 목록"),
    ]
    opened: list[str] = []

    def look(seat: int) -> Callable[[], None]:
        return lambda: opened.append(window(engine, seat).url)

    def there(seat: int) -> Callable[[], bool]:
        return lambda: len(engine.contexts) > seat and bool(engine.contexts[seat].pages)

    person = Person().does(look(1))
    for seat, typed in ((2, "1"), (3, "1"), (4, "w 기사")):
        person = person.types(typed).waits(there(seat)).does(look(seat))
    # Closed once its steps are behind, it opens where it did.
    person = (
        person.does(lambda: window(engine, 1).close())
        .types("w 손님")
        .waits(there(1))
        .does(look(1))
        .types("q")
    )

    make(engine, tmp_path, person, plan_of=taking_turns, on=["app", "twin"])

    app, twin = f"{shared_site.url}{MAIN}", f"{twin_url}{MAIN}"
    assert opened == [twin, app, app, twin, twin]


def test_the_windows_open_in_the_mode_asked_for_until_the_person_changes_it(
    engine: Browser, tmp_path: Path, at: At
) -> None:
    seen: list[str] = []

    def look(seat: int) -> Callable[[], None]:
        def act() -> None:
            page = window(engine, seat)
            lang = page.evaluate("document.documentElement.lang")
            night = page.evaluate("document.cookie.includes('theme=dark')")
            seen.append(f"{lang} {night}")

        return act

    def switch() -> None:
        page = window(engine, 1)
        page.evaluate("localStorage.setItem('language', 'fr')")
        page.reload()

    person = (
        Person()
        .does(look(1))
        .does(switch)
        .does(look(1))
        .types("1")
        .waits(at.sees(2, ".desk"))
        .does(look(2))
        .types("q")
    )

    make(engine, tmp_path, person, plan_of=PLAN[:2], modes=["en", "dark"])

    # Signed in by Runbot or not, a window starts in it; the seats are apart.
    assert seen == ["en True", "fr True", "en True"]


def test_puts_the_window_above_the_terminal_whenever_it_is_put_in_front(
    engine: Browser, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    raised: list[Browser] = []
    monkeypatch.setattr("runbot.record.raise_front", raised.append)
    said: list[str] = []

    # Two seats opened, one returned to by its turn, one by asking for it.
    make(engine, tmp_path, Person().types("1", "1", "w 승인자", "q"), said)

    assert len(moves(said)) == 4
    assert raised == [engine] * 4


def test_a_browser_with_no_window_on_the_screen_is_left_alone(engine: Browser) -> None:
    engine.new_context().new_page()

    raise_front(engine)


def test_an_account_seated_twice_is_signed_out_of_its_first_seat_by_the_site(
    engine: Browser, tmp_path: Path, shared_site: Site, scenario_file: Path, at: At
) -> None:
    # The same account under two names, on a site that lets it in once at a time.
    shared_site.app.one_at_a_time = True
    register("clerk-again", "app", USER, PASSWORD)
    scenario_file.write_text(
        BARE + SEATS.replace('"boss"', '"clerk-again"'), encoding="utf-8"
    )
    seen: list[int] = []
    person = (
        Person()
        .types("1")
        .waits(at.sees(2, ".desk"))
        .does(lambda: seen.append(len(shared_site.app.sessions)))
        .does(lambda: engine.contexts[1].pages[0].reload())
        # The first seat's sign-in ended when the second one's began.
        .waits(lambda: engine.contexts[1].pages[0].locator(".sign-in").is_visible())
        .types("q")
    )

    run = make(engine, tmp_path, person)

    assert seen == [1]
    assert shared_site.app.attempts == [(USER, True), (USER, True)]
    # Of the seat the site had signed out, nothing else is said.
    assert notes(run)[-2:] == [NOT_OUT.format("접수"), OUT.format("승인자")]
    (notice,) = run.summary.notices
    assert notice.startswith("'접수' 창: 'app'에 로그인된 표시가 없어")
    assert shared_site.app.sessions == {}


def test_a_run_without_seats_knows_nothing_of_them(
    engine: Browser, tmp_path: Path, shared_site: Site
) -> None:
    said: list[str] = []
    layout = read_layout()
    steps = read_steps(write_book(tmp_path / "plan_r3.xlsx", {"TS-01": PLAN}), layout)
    chosen = [find("app")]
    book = Logbook(tmp_path / "기록", layout, datetime.now())
    book.open()
    # A browser with a profile of its own, as a run without seats has.
    context = engine.browser_type.launch_persistent_context(
        tmp_path / "profile", channel="msedge", headless=True
    )

    try:
        record(
            context.pages[0],
            chosen,
            steps,
            layout,
            {},
            book,
            Person().types("w 승인자", "1", "q"),
            said.append,
            tick=20,
        )
    finally:
        context.close()

    told = "\n".join(said)
    assert f"모르는 명령입니다. {LEGEND}" in told
    assert "창: " not in told
    assert "w 창" not in told
    assert not moves(said)
    # The steps of every actor in the one browser, and nobody signed in by Runbot.
    assert shared_site.app.attempts == []
    assert [row["판정"] for row in rows(book.folder, STEPS)] == ["통과"]
    assert {row["창"] for row in rows(book.folder, REQUESTS)} == {"1"}


def test_a_seat_whose_site_did_not_answer_is_opened_when_asked_for_again(
    engine: Browser, tmp_path: Path, shared_site: Site, at: At
) -> None:
    said: list[str] = []

    def cut_off(cut: bool) -> Callable[[], None]:
        def act() -> None:
            make_window = Browser.new_context
            if cut:
                # The next set of windows finds the site gone.
                def without(self: Browser) -> object:
                    context = make_window(self)
                    context.set_offline(True)
                    return context

                patch.setattr(Browser, "new_context", without)
            else:
                patch.undo()
                engine.contexts[2].set_offline(False)

        return act

    with pytest.MonkeyPatch.context() as patch:
        person = (
            Person()
            .does(cut_off(True))
            .types("1")
            .waits(heard(said, "창을 열지 못했습니다"))
            .does(cut_off(False))
            .types("w")
            .waits(at.sees(2, ".desk"))
            .types("1", "q")
        )
        run = make(engine, tmp_path, person, said)

    failed = next(line for line in said if "열지 못했습니다" in line)
    assert failed.startswith("'승인자' 창을 열지 못했습니다: ")
    assert failed.endswith("다시 열려면 'w 승인자'라고 입력하세요.")
    # Only the one attempt that reached the site was made.
    assert shared_site.app.attempts == [(USER, True), (SECOND_USER, True)]
    assert find_account("boss").blocked is None
    assert [row["No"] for row in run.rows(STEPS) if row["판정"] == "통과"] == ["1", "2"]
    assert shared_site.app.sessions == {}


def test_ends_when_the_first_site_cannot_be_opened(
    engine: Browser, tmp_path: Path, sites_file: Path
) -> None:
    # Nothing listens where the settings say the site is.
    sites_file.write_text(describe_app("http://127.0.0.1:9"), encoding="utf-8")

    with pytest.raises(BrowserError):
        make(engine, tmp_path, Person().types("1", "q"))

    assert find_account("clerk").blocked is None


def test_signs_out_of_a_site_that_starts_at_its_sign_in_screen(
    engine: Browser, tmp_path: Path, shared_site: Site, sites_file: Path, at: At
) -> None:
    # Its start asks to sign in, whether or not someone is signed in.
    sites_file.write_text(describe_app(shared_site.url, start="door"), encoding="utf-8")
    person = (
        Person()
        .types("1")
        .waits(at.sees(2, ".desk"))
        # The second person leaves their only window on a screen that does
        # not say that they are signed in.
        .does(at.goes(2, "/app/screens/clean"))
        .types("q")
    )

    run = make(engine, tmp_path, person)

    # The first is signed out from the window they worked in. That the second
    # is still signed in cannot be told, and is not passed off as signed out.
    assert notes(run)[-2:] == [OUT.format("접수"), NOT_OUT.format("승인자")]
    assert list(shared_site.app.sessions.values()) == [SECOND_USER]
    (notice,) = run.summary.notices
    assert notice.startswith("'승인자' 창: 'app'에 로그인된 표시가 없어")
