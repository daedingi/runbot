"""Going through steps by their procedures, against the local test app."""

import signal
from collections.abc import Callable, Iterator, Sequence
from datetime import UTC, datetime
from pathlib import Path

import fake_app
import pytest
from conftest import Site, describe_app, serve_site
from fake_app import PASSWORD, REFUSAL, SECOND_PASSWORD, SECOND_USER, USER
from fake_book import BARE, Line, write_book
from fake_words import ENGLISH, KOREAN, write_words
from test_helper import SCREENS

from runbot import accounts, procedure
from runbot.cli import main
from runbot.csvfile import read_rows
from runbot.errors import RunbotError
from runbot.logbook import MESSAGES, REQUESTS, STEPS
from runbot.procedure import (
    Expected,
    Findings,
    hold_messages,
    hold_places,
    hold_rows,
    row_meant,
    wording_of,
)
from runbot.scenario import read_layout, read_steps

PLAN = [
    Line(
        1,
        "로그인하고 로그아웃한다",
        "로그인 화면으로 돌아온다",
        case="TS-01-01",
        name="출입",
        role="사용자",
    ),
    Line(2, "틀린 비밀번호를 넣는다", "거절 안내(M-301)가 표시된다", role="사용자"),
    Line(3, "사용자의 기록을 조회한다", "두 줄이 표시된다", role="관리자"),
    Line(4, "첫 줄을 고른다", "상세가 표시된다", role="관리자"),
    Line(
        1, "모든 기록을 조회한다", "표시된다", case="TS-01-02", name="둘", role="관리자"
    ),
]
STEPS_OF_ONE = """
case = "TS-01-01"

[[steps]]
step = "1"
wording = "{0}"
do = [["sign_in"], ["photo"], ["sign_out"]]
expect = {{ signed_in = false, allow = ["M-302"] }}

[[steps]]
step = "2"
wording = "{1}"
do = [["wrong_password"]]
expect = {{ signed_in = false }}

[[steps]]
step = "3"
wording = "{2}"
do = [["open", "출입 기록"], ["fill", "구분", "I"], ["fill", "사람", "@사용자"], \
["press", "조회"]]
[steps.expect]
rows = 2
first_rows = [{{ "번호" = "1" }}, {{ "번호" = "3", "사람" = "있음" }}]
all_rows = {{ "구분" = "들어옴", "결과" = "성공" }}

[[steps]]
step = "4"
wording = "{3}"
do = [["row", "번호=3"]]
[steps.expect]
read = {{ "고른 사람" = "있음" }}
same_as_row = {{ "고른 구분" = "구분" }}
"""
STEPS_OF_TWO = """
case = "TS-01-02"

[[steps]]
step = "1"
wording = "{4}"
do = [["open", "출입 기록"], ["press", "조회"]]
expect = {{ rows = [1] }}
"""
SEATS = """
[people."관리"]
actors = ["관리자"]
accounts = ["clerk"]

[people."사용자"]
accounts = ["boss"]
"""


@pytest.fixture(scope="module")
def shared_site() -> Iterator[Site]:
    with serve_site() as site:
        yield site


@pytest.fixture(autouse=True)
def app(
    shared_site: Site,
    sites_file: Path,
    scenario_file: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> fake_app.App:
    """The app, with two accounts, and entries of the second in its log."""
    shared_site.app.sessions.clear()
    shared_site.app.attempts.clear()
    logged = [
        ("들어옴", SECOND_USER, "10.9.8.7"),
        ("나감", SECOND_USER, "10.9.8.7"),
        ("들어옴", SECOND_USER, "10.9.8.7"),
        ("들어옴", USER, "10.9.8.7"),
    ]
    monkeypatch.setattr("fake_app.LOGGED", logged)
    asked = {"M-301": REFUSAL, "M-302": "로그아웃할까요?"}
    words = write_words(
        tmp_path / "i18n",
        {**KOREAN, **asked},
        {**ENGLISH, "M-301": "Refused, I am afraid.", "M-302": "Leaving already?"},
    )
    top, rest = describe_app(shared_site.url, labels=words).split("[app.sign_in]", 1)
    on, screens = SCREENS.split("\n\n", 1)
    sites_file.write_text(
        f'{top}portal = "창구"\n{on}\n\n[app.sign_in]{rest}\n{screens}',
        encoding="utf-8",
    )
    scenario_file.write_text(BARE + SEATS, encoding="utf-8")
    accounts.register("clerk", "app", USER, PASSWORD)
    accounts.register("boss", "app", SECOND_USER, SECOND_PASSWORD)
    return shared_site.app


@pytest.fixture
def plan(tmp_path: Path, app: fake_app.App) -> Path:
    return write_book(tmp_path / "plan_r3.xlsx", {"TS-01": PLAN})


@pytest.fixture
def folder(tmp_path: Path, plan: Path) -> Path:
    """Procedures for both cases, written for the words the steps have."""
    marks = [wording_of(step) for step in read_steps(plan, read_layout())]
    place = tmp_path / "procedures"
    place.mkdir()
    for name, text in (("one", STEPS_OF_ONE), ("two", STEPS_OF_TWO)):
        (place / f"{name}.toml").write_text(text.format(*marks), encoding="utf-8")
    return place


def change(folder: Path, old: str, new: str, name: str = "one") -> None:
    path = folder / f"{name}.toml"
    text = path.read_text("utf-8")
    assert old in text
    path.write_text(text.replace(old, new), encoding="utf-8")


def command(plan: Path, folder: Path, *more: str) -> list[str]:
    return [
        *("browser", "run", "--site", "app", "--scenario", str(plan)),
        *("--procedures", str(folder), *more),
    ]


def verdicts(out: Path) -> list[tuple[str, str]]:
    return [
        (row["No"], row["판정"])
        for row in read_rows(out / STEPS)
        if row["판정"] != "메모"
    ]


def reasons(out: Path) -> list[str]:
    return [row["사유·메모"] for row in read_rows(out / STEPS) if row["판정"] != "메모"]


def test_goes_through_every_step_and_leaves_nobody_signed_in(
    app: fake_app.App,
    plan: Path,
    folder: Path,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    out = tmp_path / "기록"

    code = main(command(plan, folder, "--out", str(out)))

    shown = capsys.readouterr()
    assert code == 0, shown.err
    assert "판정 5건(통과 5건" in shown.out
    assert verdicts(out) == [(n, "통과") for n in ("1", "2", "3", "4", "1")]
    assert reasons(out) == [
        "자동 판정: 로그인됨; 로그아웃됨; 로그인되지 않은 상태",
        "자동 판정: 틀린 비밀번호가 거절됨; 메시지 M-301; 로그인되지 않은 상태",
        "자동 판정: 목록 2줄; 모든 줄이 구분=들어옴·결과=성공; 맨 위부터 1 / 3·있음",
        "자동 판정: 고른 사람=있음; 고른 줄과 같음(구분)",
        "자동 판정: 목록 4줄",
    ]
    # Signed in rightly after the refusal, so that no refusal is left to count.
    assert app.attempts == [
        (SECOND_USER, True),
        (SECOND_USER, False),
        (USER, True),
        (SECOND_USER, True),
    ]
    assert not accounts.find("boss").refused
    assert accounts.find("boss").blocked is None
    assert app.sessions == {}
    # The sign-ins that were tested left their messages, and no request.
    assert [row["코드"] for row in read_rows(out / MESSAGES)] == ["M-302", "M-301"]
    paths = [row["경로"] for row in read_rows(out / REQUESTS)]
    assert "/app/sign-in" not in paths
    # Not even the user ID that was searched for.
    written = "\n".join(path.read_text("utf-8-sig") for path in out.glob("*.csv"))
    for value in (USER, SECOND_USER, PASSWORD, SECOND_PASSWORD):
        assert value not in written + shown.out + shown.err


def test_breaks_a_case_off_at_what_is_not_as_expected_and_goes_on_with_the_next(
    app: fake_app.App,
    plan: Path,
    folder: Path,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    out = tmp_path / "기록"
    change(folder, "rows = 2", "rows = 3")

    assert main(command(plan, folder, "--out", str(out))) == 1

    assert verdicts(out) == [
        ("1", "통과"),
        ("2", "통과"),
        ("3", "실패"),
        ("4", "미실시"),
        ("1", "통과"),
    ]
    assert reasons(out)[2].startswith("자동 판정: 다름 - 목록 2줄(예상 3줄); ")
    assert reasons(out)[3] == "자동 판정: 3단계가 '실패'이라 하지 않음"
    assert app.sessions == {}


def test_what_could_not_be_done_is_no_failure_of_the_app(
    plan: Path, folder: Path, tmp_path: Path
) -> None:
    out = tmp_path / "기록"
    change(folder, '["press", "조회"]', '["press", "꺼짐"]', "two")

    assert main(command(plan, folder, "--case", "TS-01-02", "--out", str(out))) == 1

    assert verdicts(out) == [("1", "막힘")]
    assert "누르지 못했습니다" in reasons(out)[0]


def test_types_no_second_wrong_password_until_the_first_is_made_good(
    app: fake_app.App, plan: Path, folder: Path, tmp_path: Path
) -> None:
    out = tmp_path / "기록"
    change(folder, '[["sign_in"], ["photo"], ["sign_out"]]', '[["photo"]]')
    change(folder, 'signed_in = false, allow = ["M-302"]', "signed_in = true")
    accounts.note_refusal("boss", open_still=True)
    # Not made good by the sign-in of the first step: that one does not count.
    change(folder, '[["photo"]]', '[["wrong_password"]]')

    assert main(command(plan, folder, "--case", "TS-01-01", "--out", str(out))) == 1

    assert [verdict for _, verdict in verdicts(out)] == ["미실시"] * 4
    assert "계정이 잠기지 않도록" in reasons(out)[0]
    assert app.attempts == []


def test_signs_out_and_makes_good_also_when_broken_off(
    app: fake_app.App,
    plan: Path,
    folder: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    out = tmp_path / "기록"
    monkeypatch.setattr("builtins.print", _breaks_off_at("조작: open"))

    assert main(command(plan, folder, "--out", str(out))) == 130

    # Nothing is said of the step it was broken off in.
    assert verdicts(out) == [("1", "통과"), ("2", "통과")]
    assert not accounts.find("boss").refused
    assert app.sessions == {}


def _breaks_off_at(words: str) -> Callable[..., None]:
    def told(*said: object, **_: object) -> None:
        if words in " ".join(map(str, said)):
            signal.raise_signal(signal.SIGINT)

    return told


def test_shows_beforehand_what_it_would_do_and_opens_nothing(
    app: fake_app.App, plan: Path, folder: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(command(plan, folder, "--preview", "--case", "TS-01-01")) == 0

    told = capsys.readouterr().out
    assert "TS-01-01 1단계: 로그인하고 로그아웃한다" in told
    assert "조작: sign_in → photo → sign_out" in told
    assert "확인: 로그인되지 않은 상태, M-301" in told
    assert "확인: 줄 수 2~2, 1번 줄 번호=1, 2번 줄 번호=3·사람=있음" in told
    assert app.attempts == []


@pytest.mark.parametrize(
    ("old", "new", "told"),
    [
        ('["press", "조회"]', '["press", "기록 지우기"]', "허용 목록에 없습니다"),
        ('["open", "출입 기록"]', '["open", "주문"]', "허용 목록에 없습니다"),
        ('["open", "출입 기록"], ', "", "화면을 열기"),
        ('"@사용자"', '"@모르는 사람"', "계정이 있는 사람의 이름이 아닙니다"),
        ('step = "3"\nwording = "', 'step = "3"\nwording = "0', "엑셀의 문구가"),
    ],
)
def test_does_not_start_with_a_procedure_that_cannot_be_right(
    app: fake_app.App,
    plan: Path,
    folder: Path,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    old: str,
    new: str,
    told: str,
) -> None:
    out = tmp_path / "기록"
    change(folder, old, new)

    assert main(command(plan, folder, "--out", str(out))) == 1

    assert told in capsys.readouterr().err
    assert not out.exists()
    assert app.attempts == []


@pytest.mark.parametrize("key", ["auto_login = true", "helper = true"])
def test_does_not_start_on_a_site_that_does_not_allow_it(
    plan: Path,
    folder: Path,
    sites_file: Path,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    key: str,
) -> None:
    text = sites_file.read_text("utf-8")
    sites_file.write_text(text.replace(key, key.replace("true", "false")), "utf-8")

    assert main(command(plan, folder, "--out", str(tmp_path / "기록"))) == 1

    assert "이대로는 실행할 수 없습니다" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("text", "told"),
    [
        ('case = "a"', "단계"),
        ('[[steps]]\nstep = "1"', "case이 없거나"),
        ('do = [["press"]]\nexpect = { rows = 1 }', "낱말의 수"),
        ('do = [["erase"]]\nexpect = { rows = 1 }', "할 수 없는 일"),
        ('do = [["photo"]]', "확인할 것"),
        ('do = [["photo"]]\nexpect = { rows = "3" }', "rows는"),
        ('do = [["photo"]]\nexpect = { row = 3 }', "모르는 항목 row"),
        ('skip = "못 함"\ndo = [["photo"]]', "함께 적을 수 없습니다"),
    ],
)
def test_says_what_is_wrong_with_a_file(tmp_path: Path, text: str, told: str) -> None:
    head = 'case = "a"\n[[steps]]\nstep = "1"\nwording = "x"\n'
    whole = text if text.startswith(("case", "[[")) else head + text
    (tmp_path / "one.toml").write_text(whole, encoding="utf-8")

    with pytest.raises(RunbotError, match=told):
        procedure.read(tmp_path)


ROWS = [
    {"구분": "실패", "때": "24/12/2026 05:10:00"},
    {"구분": "성공", "때": "24/12/2026 05:00:00"},
]
NOON = datetime(2026, 12, 24, 5, 1, 30, tzinfo=UTC)


def held(expected: Expected, rows: Sequence[dict[str, str]] = ROWS) -> Findings:
    times = {"때": "%d/%m/%Y %H:%M:%S"}
    return hold_rows(rows, expected, started=NOON, times=times)


def test_holds_rows_against_what_is_expected_of_them() -> None:
    assert held(Expected(rows=(1, None))).missed == ()
    assert held(Expected(rows=(3, 3))).missed == ("목록 2줄(예상 3줄)",)
    assert held(Expected(all_rows={"구분": "실패"})).missed == (
        "2번 줄의 구분=성공(예상 실패)",
    )
    # Every row of none is no evidence of anything.
    assert held(Expected(all_rows={"구분": "실패"}), []).missed == ("줄이 없음",)
    ends = Expected(first_rows=({"구분": "실패"}, {"구분": "성공"}, {"구분": "성공"}))
    assert held(ends).missed == ("3번 줄이 없음(예상 구분=성공)",)


def test_tells_rows_of_this_run_from_older_ones() -> None:
    # The second is a minute and a half too early, which clocks may differ by.
    assert held(Expected(newer_than_start="때")).missed == ()
    old = [{"구분": "실패", "때": "24/12/2026 04:50:00"}]
    assert held(Expected(newer_than_start="때"), old).missed == (
        "1번 줄이 이번 실행 전의 기록임",
    )
    with pytest.raises(RunbotError, match="시각으로 읽을 수 없습니다"):
        held(Expected(newer_than_start="때"), [{"때": "있음"}])
    with pytest.raises(RunbotError, match="times"):
        held(Expected(newer_than_start="구분"))


def test_holds_messages_against_those_that_had_to_come_up() -> None:
    fine = Expected(messages=("M-2",), allow=("M-3",))
    # The second can be either of two codes: that it can be the right one is
    # all a screen can say.
    assert hold_messages([("M-1",), ("M-2", "M-9"), ("M-3",)], ["M-1"], fine) == (
        Findings(("메시지 M-1 M-2",))
    )
    assert hold_messages([("M-8",), ()], ["M-1"], Expected()).missed == (
        "메시지 M-1이 안 뜸",
        "예상에 없는 메시지 M-8",
        "코드를 못 찾은 메시지 1건",
    )


def test_finds_the_row_that_is_meant() -> None:
    assert row_meant(ROWS, "2") == 2
    assert row_meant(ROWS, "구분=성공") == 2
    with pytest.raises(RunbotError, match="줄이 화면에 없습니다"):
        row_meant(ROWS, "구분=모름")
    with pytest.raises(RunbotError, match="줄\\(row\\)을 누른"):
        hold_places({}, Expected(same_as_row={"가": "나"}))
