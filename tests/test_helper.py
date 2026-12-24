"""A helper working the app during a recording, against the local test app.

The recording runs here, on the one thread a browser may be driven from. The
helper asks from a thread of its own, through the same pipe another program
would come by, and the stand-in for the person ends the run when it is done.
"""

import threading
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from multiprocessing import AuthenticationError
from multiprocessing.connection import Client
from pathlib import Path

import pytest
from conftest import Site, describe_app, serve_site
from fake_app import LOGGED, PASSWORD, USER
from fake_book import BARE, Line, write_book
from fake_person import Person
from fake_words import write_words
from playwright.sync_api import Browser

from runbot import helper
from runbot.browser import open_unsigned
from runbot.cli import main
from runbot.csvfile import read_rows
from runbot.errors import RunbotError
from runbot.helper import Answer, Desk, ask, read_values, ready, veiled
from runbot.logbook import REQUESTS, STEPS, Logbook
from runbot.record import read_indexes, record_seated
from runbot.scenario import read_layout, read_steps
from runbot.seats import plan
from runbot.sites import find

PLAN = [
    Line(
        1,
        "출입 기록을 조회한다",
        "기록이 표시된다",
        case="TS-01-01",
        name="기록",
        role="관리자",
    ),
    Line(2, "들어온 기록만 조회한다", "들어온 기록만 표시된다", role="관리자"),
]
# Which way in and out is told. Who it was and from where is not.
SCREENS = """
helper = true

[app.screens."출입 기록"]
path = "screens/log"
press = { "조회" = "button.look", "물어보기" = "button.ask", "꺼짐" = "button.off", \
"쌍둥이" = "button.twin" }
fill = { "구분" = "select.kind", "사람" = "input.who", "비밀" = "input.secret" }
read = { "고른 구분" = ".picked-kind" }
filled = { "고른 사람" = ".picked-who" }

[app.screens."출입 기록".grid]
header = ".over .cell"
cells = ".body .cell"
values = ["번호", "구분", "결과"]
press_rows = true

[app.screens."처음"]
path = "main"
"""
WHO, WHERE = LOGGED[0][1], LOGGED[0][2]
OPEN = ("open", "출입 기록")
Script = Callable[["Helper"], object]


@dataclass
class Helper:
    """The other program: what it asked for, and what it was told."""

    answers: list[Answer] = field(default_factory=list)
    broke: list[BaseException] = field(default_factory=list)
    gone: threading.Event = field(default_factory=threading.Event)

    def ask(self, *words: str) -> Answer:
        self.answers.append(ask(words))
        return self.answers[-1]

    def does(self, *words: str) -> list[str]:
        """Ask for something that has to work."""
        answer = self.ask(*words)
        assert answer.done, answer.lines
        return list(answer.lines)

    def is_refused(self, *words: str) -> str:
        """Ask for something that must not be done."""
        answer = self.ask(*words)
        assert not answer.done, answer.lines
        return "\n".join(answer.lines)

    def heard(self) -> str:
        return "\n".join(line for answer in self.answers for line in answer.lines)

    def goes(self, script: Script) -> None:
        def run() -> None:
            try:
                script(self)
            except BaseException as error:
                self.broke.append(error)
            finally:
                self.gone.set()

        threading.Thread(target=run, daemon=True).start()


@dataclass
class Session:
    """A recording a helper took part in."""

    helper: Helper
    said: list[str]
    folder: Path

    def verdicts(self) -> list[list[str]]:
        return [
            [row["No"], row["판정"], row["사유·메모"]]
            for row in read_rows(self.folder / STEPS)
        ]

    def written(self) -> str:
        return "\n".join(
            path.read_text("utf-8-sig") for path in self.folder.glob("*.csv")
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
    values_file: Path,
    tmp_path: Path,
) -> Iterator[None]:
    shared_site.app.sessions.clear()
    shared_site.app.erased = 0
    described = describe_app(shared_site.url, labels=write_words(tmp_path / "i18n"))
    # The site's own keys come before its tables.
    top, rest = described.split("[app.sign_in]", 1)
    helper_on, screens = SCREENS.split("\n\n", 1)
    sites_file.write_text(
        f"{top}{helper_on}\n\n[app.sign_in]{rest}\n{screens}", encoding="utf-8"
    )
    scenario_file.write_text(BARE, encoding="utf-8")
    values_file.write_text(f'"누군가" = "{WHO}"\n', encoding="utf-8")
    yield
    for context in engine.contexts:
        context.close()


def recorded(
    engine: Browser,
    tmp_path: Path,
    script: Script,
    *,
    signed_in: bool = True,
    first: Callable[[Person], object] = lambda person: None,
) -> Session:
    """Record with the helper going through `script`, once the person signed in."""
    layout = read_layout()
    book_file = write_book(tmp_path / "plan_r3.xlsx", {"TS-01": PLAN})
    steps = read_steps(book_file, layout)
    chosen = [find("app")]
    book = Logbook(tmp_path / "기록", layout, datetime.now())
    book.open()
    other, said = Helper(), list[str]()

    def sign_in() -> None:
        page = engine.contexts[1].pages[0]
        page.fill(".sign-in input[name=user]", USER)
        page.fill(".sign-in input[name=password]", PASSWORD)
        page.click(".sign-in button.enter")
        page.locator("nav a.leave").wait_for()

    person = Person(patience=60)
    if signed_in:
        person.does(sign_in)
    first(person)
    person.does(lambda: other.goes(script)).waits(other.gone.is_set).types("q")
    desk = Desk(read_values())
    try:
        record_seated(
            engine,
            plan(layout, steps, chosen),
            chosen,
            steps,
            layout,
            read_indexes(chosen, layout),
            book,
            person,
            said.append,
            tick=20,
            desk=desk,
        )
    finally:
        desk.close()
    if other.broke:
        raise other.broke[0]
    return Session(other, said, book.folder)


def test_a_helper_goes_through_steps_and_is_told_no_more_than_the_settings_allow(
    engine: Browser, tmp_path: Path, shared_site: Site
) -> None:
    seen: dict[str, list[str]] = {}

    def script(other: Helper) -> None:
        seen["first look"] = other.does("look")
        seen["open"] = other.does(*OPEN)
        seen["press"] = other.does("press", "조회")
        seen["all"] = other.does("read")
        other.does("judge", "TS-01-01", "1", "통과", "3줄, 사람 칸 모두 있음")
        other.does("fill", "구분", "들어옴")
        seen["alias"] = other.does("fill", "사람", "@누군가")
        other.does("press", "조회")
        seen["row"] = other.does("row", "1")
        seen["one"] = other.does("read")
        ground = f"들어옴 1줄, {WHO} 확인"
        seen["last"] = other.does("judge", "TS-01-01", "2", "통과", ground)

    run = recorded(engine, tmp_path, script)

    assert seen["first look"][0] == "단계: TS-01-01 1 (1/2번째)"
    assert "할 일: 출입 기록을 조회한다" in seen["first look"]
    assert "쓸 수 있는 별명: 누군가" in seen["first look"]
    assert seen["open"][0] == "화면 '출입 기록'을 열었습니다."
    assert seen["press"] == [
        "단추 '조회'을 눌렀습니다. 요청 1건(실패 0건), 메시지 0건.",
        "응답의 목록: rows 3건",
    ]
    # In the order they are on the screen, whatever order they were drawn in.
    assert seen["all"] == [
        "고른 구분: 빔",
        "고른 사람: 빔",
        "목록: 화면에 그려진 줄 3개 (칸: 번호, 구분, 사람, 자리, 결과)",
        "1. 번호=1 | 구분=나감 | 사람=있음 | 자리=있음 | 결과=성공",
        "2. 번호=2 | 구분=들어옴 | 사람=있음 | 자리=있음 | 결과=성공",
        "3. 번호=3 | 구분=들어옴 | 사람=있음 | 자리=빔 | 결과=성공",
    ]
    assert seen["alias"][0].startswith("칸 '사람'을 채웠습니다.")
    assert seen["one"] == [
        "고른 구분: 들어옴",
        "고른 사람: 있음",
        "목록: 화면에 그려진 줄 1개 (칸: 번호, 구분, 사람, 자리, 결과)",
        "1. 번호=2 | 구분=들어옴 | 사람=있음 | 자리=있음 | 결과=성공",
    ]
    assert seen["last"][-1] == "마지막 단계까지 지났습니다."
    # The verdicts say whose they are, and what they rest on.
    assert run.verdicts() == [
        ["1", "통과", "세션 판정: 3줄, 사람 칸 모두 있음"],
        ["2", "통과", "세션 판정: 들어옴 1줄, @누군가 확인"],
    ]
    filed = [row["경로"] for row in read_rows(run.folder / REQUESTS)]
    assert filed.count("/app/log/list.json") == 2
    # The value behind the alias, and what the settings keep back, are nowhere.
    for value in (WHO, WHERE, LOGGED[2][1]):
        assert value not in run.helper.heard()
        assert value not in "\n".join(run.said)
        assert value not in run.written()
    # The person can follow what is done in their place.
    assert "세션: fill 사람 @누군가" in run.said
    assert any("세션이 허용 목록에 있는 것을" in line for line in run.said)


def test_a_helper_cannot_do_what_is_not_written_down(
    engine: Browser, tmp_path: Path, shared_site: Site
) -> None:
    def script(other: Helper) -> None:
        assert "허용 목록에 없습니다" in other.is_refused("press", "조회")
        assert "열 수 있는 화면: 출입 기록, 처음" in other.does("look")
        assert "있는 화면: 출입 기록, 처음" in other.is_refused("open", "주문")
        other.does(*OPEN)
        # Neither by the words on it nor by a selector.
        for name in ("기록 지우기", "button.erase", ".erase"):
            assert "허용 목록에 없습니다" in other.is_refused("press", name)
        assert "글자를 넣는 칸이 아닙니다" in other.is_refused("fill", "비밀", "abc")
        assert "2개 보입니다" in other.is_refused("press", "쌍둥이")
        assert "누르지 못했습니다" in other.is_refused("press", "꺼짐")
        options = other.is_refused("fill", "구분", "어디론가")
        assert options.endswith("있는 항목: 전체, 들어옴, 나감")
        assert "별명 '없는이'이" in other.is_refused("fill", "사람", "@없는이")
        assert "보이는 줄은 0개" in other.is_refused("row", "1")
        for words in (("quit",), ("press",), ("look", "more"), ()):
            assert "모르는 요청" in other.is_refused(*words)

    run = recorded(engine, tmp_path, script)

    assert shared_site.app.erased == 0
    assert not (run.folder / STEPS).exists()


def test_a_helper_gives_no_verdict_on_another_step_or_without_a_look(
    engine: Browser, tmp_path: Path
) -> None:
    def script(other: Helper) -> None:
        other.does(*OPEN)
        judge = ("judge", "TS-01-01")
        assert "read로 먼저" in other.is_refused(*judge, "1", "통과", "그냥")
        other.does("read")
        # What was read before the press is not what is on the screen now.
        other.does("press", "조회")
        assert "read로 먼저" in other.is_refused(*judge, "1", "통과", "그냥")
        other.does("read")
        assert "지금 단계가 아닙니다" in other.is_refused(*judge, "2", "통과", "맞음")
        assert "가운데 하나" in other.is_refused(*judge, "1", "아마도", "맞음")
        assert "근거를 함께" in other.is_refused(*judge, "1", "통과", " ")
        other.does(*judge, "1", "막힘", "조회할 수 없음")

    run = recorded(engine, tmp_path, script)

    assert run.verdicts() == [["1", "막힘", "세션 판정: 조회할 수 없음"]]


def test_a_helper_can_do_nothing_while_the_sign_in_form_shows(
    engine: Browser, tmp_path: Path, shared_site: Site
) -> None:
    def script(other: Helper) -> None:
        for words in (OPEN, ("press", "조회"), ("fill", "사람", "x"), ("read",)):
            assert "로그인은 사용자가" in other.is_refused(*words)
        assert any("조작할 수 없음: 로그인 화면" in line for line in other.does("look"))

    attempts = len(shared_site.app.attempts)

    def shows() -> bool:
        return engine.contexts[1].pages[0].locator(".sign-in").is_visible()

    recorded(
        engine,
        tmp_path,
        script,
        signed_in=False,
        first=lambda person: person.waits(shows),
    )

    assert len(shared_site.app.attempts) == attempts


def test_a_window_of_the_sites_own_is_left_for_the_person_to_answer(
    engine: Browser, tmp_path: Path
) -> None:
    def script(other: Helper) -> None:
        other.does(*OPEN)
        # Whether the press itself is told as done depends on how fast the
        # window comes up. Nothing more is done until it is answered.
        other.ask("press", "물어보기")
        assert "확인 창이 떠 있습니다" in other.is_refused("press", "조회")
        assert "확인 창이 떠 있습니다" in other.is_refused("read")

    recorded(engine, tmp_path, script)


def test_a_helper_stays_off_a_site_that_does_not_allow_it(
    engine: Browser, tmp_path: Path, sites_file: Path
) -> None:
    described = sites_file.read_text("utf-8")
    sites_file.write_text(
        described.replace("helper = true", "helper = false"), encoding="utf-8"
    )

    def script(other: Helper) -> None:
        assert "조작해도 되는 사이트가 아닙니다" in other.is_refused(*OPEN)

    recorded(engine, tmp_path, script)
    with pytest.raises(RunbotError, match="조작해도 되는 사이트가 없습니다"):
        ready([find("app")])


def test_one_desk_at_a_time_and_only_with_its_key(runbot_home: Path) -> None:
    with pytest.raises(RunbotError, match="떠 있지 않습니다"):
        ask(["look"])

    desk = Desk()
    try:
        with pytest.raises(RunbotError, match="이미 하나 떠 있습니다"):
            Desk()
        # The one that did not come up leaves the key of the other alone.
        with pytest.raises((AuthenticationError, EOFError, OSError)):
            Client(helper._address(), family="AF_PIPE", authkey=b"guess")
        waiting = Helper()
        waiting.goes(lambda other: other.ask("look"))
        while (asked := desk.asked()) is None:
            pass
        assert asked.words == ("look",)
        asked.answer(True, ["답"])
        assert waiting.gone.wait(10)
        assert waiting.answers == [Answer(True, ("답",))]
    finally:
        desk.close()

    assert not (runbot_home / "helper.key").exists()
    # A new run can open one again.
    Desk().close()


@pytest.mark.parametrize("written", ["a = ''", "a = 3", "[a]\nb = 'x-9'", "a = x-9"])
def test_says_what_is_wrong_with_the_aliases_without_quoting_them(
    values_file: Path, written: str
) -> None:
    values_file.write_text(written, encoding="utf-8")

    with pytest.raises(RunbotError) as caught:
        read_values()

    assert "x-9" not in str(caught.value)


def test_says_so_when_the_recording_runs_with_more_rights(
    runbot_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def kept_out(*_: object, **__: object) -> None:
        raise PermissionError(13, "Access is denied")

    runbot_home.mkdir(parents=True, exist_ok=True)
    (runbot_home / "helper.key").write_text("key", encoding="ascii")
    monkeypatch.setattr("runbot.helper.Client", kept_out)

    with pytest.raises(RunbotError, match="일반 권한 터미널"):
        ask(["look"])


def test_there_need_not_be_any_aliases(values_file: Path) -> None:
    values_file.unlink()

    assert read_values() == {}


def test_puts_the_alias_where_a_value_turns_up() -> None:
    values = {"짧은": "kim", "긴": "kim-4410", "한 글자": "k"}

    assert veiled("kim-4410 · kim · k", values) == "@긴 · @짧은 · k"


@pytest.mark.parametrize("done", [True, False])
def test_the_command_tells_what_the_recording_answered(
    done: bool,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    asked: list[Sequence[str]] = []

    def answer(words: Sequence[str]) -> Answer:
        asked.append(words)
        return Answer(done, ("첫 줄", "둘째 줄"))

    monkeypatch.setattr("runbot.helper.ask", answer)
    code = main(["browser", "hand", "judge", "TS-01-01", "1", "통과", "3줄 있음"])

    shown = capsys.readouterr()
    assert asked == [["judge", "TS-01-01", "1", "통과", "3줄 있음"]]
    if done:
        assert (code, shown.out, shown.err) == (0, "첫 줄\n둘째 줄\n", "")
    else:
        assert (code, shown.out, shown.err) == (1, "", "오류: 첫 줄\n둘째 줄\n")
