"""Recording, with a real headless browser against the local test app.

The browser is opened once for the whole file. A stand-in for the person (see
fake_person.py) works the app and types the verdicts.
"""

import base64
import signal
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import pytest
from conftest import RECORDED, Site, describe_app, serve_site
from fake_app import (
    LISTED,
    NOTICE_COLOUR,
    ODD_NOTICE,
    PASSWORD,
    REFUSAL,
    TEMPORARY,
    TYPED,
    USER,
)
from fake_book import Line, write_book
from fake_person import Person
from fake_words import ENGLISH, KOREAN, write_words
from playwright.sync_api import Dialog, Page

from runbot import csvfile
from runbot.browser import open_browser
from runbot.errors import RunbotError
from runbot.logbook import MESSAGES, PHOTOS, REQUESTS, STEPS, Logbook
from runbot.record import (
    AMONG,
    NO_CODE,
    NONE_EXPECTED,
    OTHER,
    SAME,
    Summary,
    chosen_steps,
    held,
    read_indexes,
    ready,
    record,
)
from runbot.scenario import Layout, read_steps
from runbot.sites import find

# One case of four steps. The last expects another message than the app shows.
PLAN = [
    Line(
        1,
        "주문 목록을 조회한다",
        "주문이 표시된다",
        case="TS-01-01",
        name="주문 승인",
    ),
    Line(2, "주문을 선택하고 [승인]을 누른다", "「승인되었습니다.(M-201)」가 표시된다"),
    Line(
        3,
        "주문을 선택하고 [삭제]를 누른다",
        "확인 창 「2건을 삭제하시겠습니까?(M-202)」에서 확인하면 "
        f"「{KOREAN['M-204']}(M-204)」가 표시된다",
    ),
    Line(4, "주문을 반려한다", "「승인되었습니다.(M-201)」가 표시된다"),
]
# Where each step of PLAN is, as the cells at the start of a row say it.
WHERE = {
    number: ["3", "TS-01", "TS-01-01", str(number), "담당자"] for number in range(1, 5)
}
ORDERS = "/app/screens/orders"

# The colour of one point of a picture, read by a page: [red, green, blue].
POINT = """async ([data, fromRight, fromTop]) => {
    const image = new Image();
    image.src = "data:image/png;base64," + data;
    await image.decode();
    const canvas = document.createElement("canvas");
    canvas.width = image.width;
    canvas.height = image.height;
    const pen = canvas.getContext("2d");
    pen.drawImage(image, 0, 0);
    const point = pen.getImageData(image.width - fromRight, fromTop, 1, 1).data;
    return [point[0], point[1], point[2]];
}"""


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
def words(tmp_path: Path) -> tuple[Path, Path]:
    """The app's message files, a language each."""
    return write_words(tmp_path / "i18n")


@pytest.fixture(autouse=True)
def fresh_app(
    page: Page,
    shared_site: Site,
    sites_file: Path,
    words: tuple[Path, Path],
    layout: Layout,
) -> None:
    """Start signed out on an empty tab, with the app described for recording."""
    for other in page.context.pages:
        if other is not page:
            other.close()
    page.context.clear_cookies()
    page.goto("about:blank")
    shared_site.app.attempts.clear()
    shared_site.app.sessions.clear()
    described = describe_app(shared_site.url, labels=words, start="screens/orders")
    sites_file.write_text(described, encoding="utf-8")


@dataclass
class Run:
    """A recording that was made: what it told the person, and what it left."""

    summary: Summary
    said: list[str]
    folder: Path

    def rows(self, table: str) -> list[dict[str, str]]:
        return rows(self.folder, table)

    def cells(self, table: str, *columns: str) -> list[list[str]]:
        """The named columns of every row of a table."""
        return [[row[column] for column in columns] for row in self.rows(table)]

    def pictures(self) -> list[str]:
        return sorted(path.name for path in (self.folder / PHOTOS).iterdir())

    def kept(self) -> bytes:
        """Every table of the record, as the bytes on disk."""
        return b"".join(path.read_bytes() for path in self.folder.glob("*.csv"))


def rows(folder: Path, table: str) -> list[dict[str, str]]:
    path = folder / table
    return csvfile.read_rows(path) if path.exists() else []


def asked(folder: Path, path: str, times: int = 1) -> Callable[[], bool]:
    """Say whether a request to `path` has been filed."""
    return lambda: sum(row["경로"] == path for row in rows(folder, REQUESTS)) >= times


def heard(said: list[str], words: str, times: int = 1) -> Callable[[], bool]:
    """Say whether the recording has told the person something."""
    return lambda: sum(words in line for line in said) >= times


def make(
    page: Page,
    tmp_path: Path,
    layout: Layout,
    person: Person,
    said: list[str] | None = None,
    *,
    plan: Sequence[Line] = PLAN,
    started: datetime | None = None,
    on: Sequence[str] = ("app",),
) -> Run:
    """Make a recording of `plan` in the folder 기록, with `person` at the app."""
    book_file = write_book(tmp_path / "plan_r3.xlsx", {"TS-01": plan})
    steps = read_steps(book_file, layout)
    chosen = [find(name) for name in on]
    book = Logbook(tmp_path / "기록", layout, started or datetime.now())
    book.open()
    told = [] if said is None else said
    summary = record(
        page,
        chosen,
        steps,
        layout,
        read_indexes(chosen, layout),
        book,
        person,
        told.append,
        tick=20,
    )
    return Run(summary, told, book.folder)


def where(row: dict[str, str]) -> list[str]:
    """The place a row is filed under."""
    return [row[name] for name in ("판", "시트", "Case No", "No", "담당")]


def test_files_a_request_under_its_step_by_its_shape_alone(
    page: Page, tmp_path: Path, layout: Layout
) -> None:
    out = tmp_path / "기록"
    person = (
        Person()
        .does(lambda: page.click(".search"))
        .waits(asked(out, "/app/orders/list.json"))
        .types("1", "q")
    )
    began = datetime.now()

    run = make(page, tmp_path, layout, person)

    filed = {row["경로"]: row for row in run.rows(REQUESTS)}
    search = filed["/app/orders/list.json"]
    assert where(search) == WHERE[1]
    assert [search[name] for name in ("창", "사이트", "방식", "상태", "종류")] == [
        "1",
        "app",
        "POST",
        "200",
        "fetch",
    ]
    # The names of what was asked and sent, and whether each was empty.
    assert search["주소의 칸"] == "page, size(빔)"
    assert search["본문의 칸"] == (
        "keyword, state(빔), period.from, period.to(빔), ids(2건)"
    )
    assert search["응답의 목록"] == "rows 3건; paging.sizes 2건"
    assert float(search["걸린 시간(ms)"]) >= 0
    asked_at = datetime.strptime(search["시각"], "%Y-%m-%d %H:%M:%S.%f")
    assert began <= asked_at <= datetime.now()
    assert search["실행"] == run.rows(STEPS)[0]["실행"]
    # The screen itself was asked for, and a picture on it was not there.
    assert (filed[ORDERS]["종류"], filed[ORDERS]["상태"]) == ("document", "200")
    missing = filed["/app/no-such-picture.png"]
    assert (missing["종류"], missing["상태"]) == ("image", "404")
    # Nothing that was typed or listed is anywhere in the record.
    for value in (TYPED, LISTED):
        assert value.encode() not in run.kept()
    assert "?" not in "".join(filed)


def test_a_verdict_closes_the_step_with_what_happened_in_it(
    page: Page, tmp_path: Path, layout: Layout
) -> None:
    out = tmp_path / "기록"
    said: list[str] = []
    person = (
        Person()
        .does(lambda: page.click(".search"))
        .waits(asked(out, "/app/orders/list.json"))
        .types("1")
        .does(lambda: page.click(".approve"))
        .waits(heard(said, "M-201"))
        .types("2 알림이 늦게 뜸", "q")
    )

    run = make(page, tmp_path, layout, person, said)

    first, second = run.rows(STEPS)
    assert (where(first), where(second)) == (WHERE[1], WHERE[2])
    assert [first[name] for name in ("포털", "판정", "사유·메모", "코드 대조")] == [
        "창구",
        "통과",
        "",
        "",
    ]
    # The screen, the picture it lacks, and the search.
    assert (first["요청"], first["실패한 요청"], first["메시지"]) == ("3", "1", "0")
    assert first["화면"] == ORDERS
    assert [
        second[name]
        for name in ("판정", "사유·메모", "코드 대조", "예상 코드", "화면의 코드")
    ] == ["실패", "알림이 늦게 뜸", "예상대로", "M-201", "M-201"]
    assert (second["응답의 코드"], second["안 뜬 예상 코드"]) == ("M-201", "")
    assert (second["요청"], second["실패한 요청"], second["메시지"]) == ("1", "0", "1")
    # A request belongs to the step it was made in.
    steps_of = {row["경로"]: row["No"] for row in run.rows(REQUESTS)}
    assert steps_of["/app/orders/list.json"] == "1"
    assert steps_of["/app/orders/approve.json"] == "2"
    # One picture when the message showed, and one of the screen at each verdict.
    assert len(first["사진"].split("; ")) == 1
    assert second["사진"].split("; ") == run.pictures()[1:]
    assert len(run.pictures()) == 3
    assert run.summary.line() == (
        "판정 2건(통과 1건, 실패 1건, 막힘 0건, 미실시 0건), "
        "메시지 1건(예상과 다름 0건), 요청 4건(실패 1건), 사진 3장"
    )


def test_a_message_is_caught_while_it_shows_and_filed_by_its_code(
    page: Page, tmp_path: Path, layout: Layout
) -> None:
    said: list[str] = []
    person = (
        Person()
        .types("g 2")
        .does(lambda: page.click(".approve"))
        .waits(heard(said, "M-201"))
        .types("1", "q")
    )

    run = make(page, tmp_path, layout, person, said)

    (message,) = run.rows(MESSAGES)
    assert where(message) == WHERE[2]
    assert [
        message[name]
        for name in (
            "창",
            "사이트",
            "화면",
            "종류",
            "대조",
            "코드",
            "문구",
            "예상 코드",
        )
    ] == ["1", "app", ORDERS, "화면 메시지", SAME, "M-201", KOREAN["M-201"], "M-201"]
    # The picture was taken while the notice was up: it is gone a moment later.
    taken = (run.folder / PHOTOS / message["사진"]).read_bytes()
    point = page.evaluate(POINT, [base64.b64encode(taken).decode(), 150, 40])
    assert tuple(point) == NOTICE_COLOUR
    assert "TS-01-01" in message["사진"]
    assert any(f"「{KOREAN['M-201']}」 M-201 - {SAME}" in line for line in said)


def test_a_wording_is_kept_without_the_values_the_screen_put_in_it(
    page: Page, tmp_path: Path, layout: Layout
) -> None:
    out = tmp_path / "기록"
    said: list[str] = []
    person = (
        Person()
        .types("g 3")
        .does(lambda: page.click(".remove"))
        .waits(heard(said, "M-202"))
        .does(lambda: page.click(".notice .yes"))
        .waits(heard(said, "M-204"))
        .does(lambda: page.click(".odd"))
        .waits(heard(said, "코드를 찾지 못한"))
        .types("1", "q")
    )

    run = make(page, tmp_path, layout, person, said)

    assert run.cells(MESSAGES, "대조", "코드", "문구") == [
        # Shown as "2건을 …": the 2 is a value, and stays on the screen.
        [SAME, "M-202", "{0}건을 삭제하시겠습니까?"],
        [SAME, "M-204", KOREAN["M-204"]],
        # No code stands for it, so its own words are all there is to keep.
        [NO_CODE, "", ODD_NOTICE],
    ]
    assert "2건을".encode() not in run.kept()
    # The server named its message by wording, which says the code as well.
    removal = next(
        row for row in rows(out, REQUESTS) if row["경로"] == "/app/orders/remove.json"
    )
    assert (removal["응답의 메시지 코드"], removal["본문의 칸"]) == (
        "M-204",
        "ids(2건)",
    )
    (step,) = run.rows(STEPS)
    assert [step[name] for name in ("코드 대조", "화면의 코드", "응답의 코드")] == [
        "예상대로",
        "M-202 M-204",
        "M-204",
    ]


def test_marks_a_step_that_showed_another_message_than_expected(
    page: Page, tmp_path: Path, layout: Layout
) -> None:
    said: list[str] = []
    person = (
        Person()
        .types("g TS-01-01 4")
        .does(lambda: page.click(".refuse"))
        .waits(heard(said, "M-207"))
        .types("2", "q")
    )

    run = make(page, tmp_path, layout, person, said)

    (message,) = run.rows(MESSAGES)
    # Worded with a line break in the file, and shown on two lines.
    assert [message[name] for name in ("대조", "코드", "문구", "예상 코드")] == [
        OTHER,
        "M-207",
        "권한이 없습니다. 관리자에게 문의하세요.",
        "M-201",
    ]
    refused = next(
        row for row in run.rows(REQUESTS) if row["경로"] == "/app/orders/refuse.json"
    )
    assert (refused["상태"], refused["응답의 메시지 코드"]) == ("500", "M-207")
    (step,) = run.rows(STEPS)
    assert [step[name] for name in ("코드 대조", "안 뜬 예상 코드", "실패한 요청")] == [
        OTHER,
        "M-201",
        "1",
    ]
    assert run.summary.differing == 1
    assert any(f"코드 대조: {OTHER}" in line for line in said)


def test_says_so_when_the_expected_code_is_only_one_a_wording_could_be(
    page: Page, tmp_path: Path, layout: Layout, words: tuple[Path, Path]
) -> None:
    # A second code that says the same as M-204, in both languages.
    write_words(
        words[0].parent,
        korean={**KOREAN, "M-208": KOREAN["M-204"]},
        english={**ENGLISH, "M-208": ENGLISH["M-204"]},
    )
    said: list[str] = []
    person = (
        Person()
        .types("g 3")
        .does(lambda: page.click(".remove"))
        .does(lambda: page.click(".notice .yes"))
        .waits(heard(said, "M-204"))
        .types("1", "q")
    )

    run = make(page, tmp_path, layout, person, said)

    assert run.cells(MESSAGES, "대조", "코드") == [
        [SAME, "M-202"],
        [AMONG, "M-204 M-208"],
    ]
    # The answer named its message by the same wording, which says no more.
    (step,) = run.rows(STEPS)
    assert [step[name] for name in ("코드 대조", "화면의 코드", "응답의 코드")] == [
        AMONG,
        "M-202 M-204 M-208",
        "M-204 M-208",
    ]


def test_signing_in_by_hand_leaves_no_trace(
    page: Page, tmp_path: Path, layout: Layout, shared_site: Site, sites_file: Path
) -> None:
    words = write_words(tmp_path / "i18n")
    sites_file.write_text(
        describe_app(shared_site.url, labels=words, start="main"), encoding="utf-8"
    )
    out = tmp_path / "기록"
    said: list[str] = []

    def sign_in(password: str) -> Callable[[], None]:
        def act() -> None:
            page.fill(".sign-in input[name=user]", USER)
            page.fill(".sign-in input[name=password]", password)
            page.click(".sign-in button.enter")

        return act

    person = (
        Person()
        .does(sign_in("wrong-guess"))
        .waits(heard(said, "코드를 찾지 못한"))
        # A verdict while the form still shows what was typed into it.
        .types("4")
        .does(lambda: page.click(".notice .no"))
        .does(sign_in(PASSWORD))
        .waits(lambda: page.locator(".desk").is_visible())
        .types("1")
        .does(lambda: page.click("nav a.leave"))
        .does(lambda: page.click(".notice .yes"))
        .waits(lambda: page.locator(".sign-in").is_visible())
        .waits(asked(out, "/app/sign-out"))
        .types("1", "q")
    )

    run = make(page, tmp_path, layout, person, said)

    assert shared_site.app.attempts == [(USER, False), (USER, True)]
    # Neither what was typed nor the request that carried it.
    for secret in (USER, PASSWORD, "wrong-guess", "sign-in"):
        assert secret.encode() not in run.kept()
    paths = [row["경로"] for row in run.rows(REQUESTS)]
    assert "/app/whoami" in paths
    assert "/app/sign-out" in paths
    refused, skipped, signed_in, signed_out = (
        run.rows(MESSAGES)[0],
        *run.rows(STEPS),
    )
    assert (refused["문구"], refused["사진"]) == (REFUSAL, "(로그인 화면)")
    # No picture while the sign-in form is up, and one once it is gone.
    assert skipped["사진"] == "(로그인 화면); (로그인 화면)"
    assert signed_in["사진"] == run.pictures()[0]
    assert signed_out["사진"].endswith("(로그인 화면)")
    assert len(run.pictures()) == 2


def test_leaves_a_window_of_the_sites_own_for_the_person_to_answer(
    page: Page, tmp_path: Path, layout: Layout
) -> None:
    out = tmp_path / "기록"
    said: list[str] = []
    windows: list[Dialog] = []
    # The hand on the window's button: headless, nobody else could answer it.
    # The button that opens the window is pressed without waiting for what
    # comes of it: a click can fail to come back from a page that is held up.
    page.on("dialog", windows.append)
    person = (
        Person()
        .does(lambda: page.dispatch_event(".cancel", "click"))
        .waits(heard(said, "확인 창이 떴습니다"))
        # It stays up until it is answered, and the page with it.
        .waits(lambda: not asked(out, "/app/orders/cancel.json")())
        .types("s")
        .does(lambda: windows[0].accept())
        .waits(asked(out, "/app/orders/cancel.json"))
        .does(lambda: page.dispatch_event(".cancel", "click"))
        .waits(heard(said, "확인 창이 떴습니다", times=2))
        .does(lambda: windows[1].dismiss())
        .waits(asked(out, "/app/orders/cancel.json", times=2))
        .types("1", "q")
    )

    try:
        run = make(page, tmp_path, layout, person, said)
    finally:
        page.remove_listener("dialog", windows.append)

    assert run.cells(MESSAGES, "종류", "코드", "문구", "누른 답", "사진") == [
        ["확인 창", "M-205", "{0} 주문을 취소할까요?", "확인", ""],
        ["확인 창", "M-205", "{0} 주문을 취소할까요?", "취소", ""],
    ]
    assert any("사진: 찍은 것이 없습니다." in line for line in said)
    (step,) = run.rows(STEPS)
    assert step["사진"].startswith("(창이 떠 있어 못 찍음); ")
    assert step["사진"].endswith(".png")
    # Once the recording is over, such a window is closed for the page again.
    assert page.evaluate("confirm('끝난 뒤')") is False


def test_hears_a_window_the_app_opens_like_the_first(
    page: Page, tmp_path: Path, layout: Layout
) -> None:
    out = tmp_path / "기록"
    said: list[str] = []
    person = (
        Person()
        .does(lambda: page.click(".detail"))
        .waits(heard(said, "M-203"))
        .types("1", "q")
    )

    run = make(page, tmp_path, layout, person, said)

    opened = [
        [row["종류"], row["경로"], row["주소의 칸"], row["응답의 목록"]]
        for row in rows(out, REQUESTS)
        if row["창"] == "2"
    ]
    assert opened == [
        ["document", "/app/screens/detail", "", ""],
        ["fetch", "/app/orders/detail.json", "id", "lines 2건"],
    ]
    (message,) = run.rows(MESSAGES)
    assert [message[name] for name in ("창", "화면", "코드", "문구")] == [
        "2",
        "/app/screens/detail",
        "M-203",
        "주문 {0}의 상태가 {1}(으)로 바뀌었습니다.",
    ]
    (step,) = run.rows(STEPS)
    assert step["화면"] == f"{ORDERS}; /app/screens/detail"
    # A picture of each window at the verdict, after the one of the message.
    assert ["창2" in name for name in run.pictures()] == [True, False, True]


def test_a_request_that_leaves_the_sites_is_filed_by_its_host_alone(
    page: Page, tmp_path: Path, layout: Layout, shared_site: Site
) -> None:
    out = tmp_path / "기록"
    port = shared_site.url.rsplit(":", 1)[1]
    person = (
        Person()
        .does(lambda: page.click(".away"))
        .waits(lambda: "/elsewhere/ping" in shared_site.visits)
        .does(lambda: page.wait_for_timeout(300))
        .types("1", "q")
    )

    run = make(page, tmp_path, layout, person)

    outside = [row for row in rows(out, REQUESTS) if not row["사이트"]]
    assert [
        [row["경로"], row["상태"], row["비고"], row["방식"], row["본문의 칸"]]
        for row in outside
    ] == [[f"localhost:{port}", "404", "사이트 밖 1건", "", ""]]
    assert where(outside[0]) == WHERE[1]
    assert b"elsewhere" not in run.kept()


def test_reads_every_answer_when_requests_come_all_at_once(
    page: Page, tmp_path: Path, layout: Layout
) -> None:
    out = tmp_path / "기록"
    # A screen that asks for a hundred things at once, as a real one does when
    # it opens. Each answer is read while others are still coming in.
    burst = """() => {
        for (let number = 0; number < 100; number++) {
            fetch("/app/orders/list.json?number=" + number,
                  {method: "POST", body: JSON.stringify({keyword: "x"})});
        }
    }"""
    person = (
        Person()
        .does(lambda: page.evaluate(burst))
        # A verdict in the middle of it all.
        .types("1")
        .waits(asked(out, "/app/orders/list.json", times=100))
        .types("1", "q")
    )

    run = make(page, tmp_path, layout, person)

    listed = [
        row for row in run.rows(REQUESTS) if row["경로"] == "/app/orders/list.json"
    ]
    assert len(listed) == 100
    assert {row["응답의 목록"] for row in listed} == {"rows 3건; paging.sizes 2건"}
    assert {(row["상태"], row["비고"], row["본문의 칸"]) for row in listed} == {
        ("200", "", "keyword")
    }
    # Every one of them was begun before the first verdict, and is filed so.
    assert {row["No"] for row in listed} == {"1"}
    assert run.summary.requests == 102
    assert LISTED.encode() not in run.kept()


def test_files_what_happens_on_each_site_under_that_site(
    page: Page,
    tmp_path: Path,
    layout: Layout,
    shared_site: Site,
    sites_file: Path,
    words: tuple[Path, Path],
) -> None:
    # The same app under the server's other name: to a browser, another site.
    # It is described like the first, but lists no message files of its own.
    twin_url = shared_site.url.replace("127.0.0.1", "localhost")
    described = describe_app(shared_site.url, labels=words, start="screens/orders")
    sites_file.write_text(
        f'{described}\n[twin]\nlike = "app"\nurl = "{twin_url}/app"\n'
        "[twin.sweep]\nlabel_files = []\n",
        encoding="utf-8",
    )
    out = tmp_path / "기록"
    said: list[str] = []
    person = (
        Person()
        .does(lambda: page.click(".approve"))
        .waits(heard(said, "M-201"))
        .types("1")
        .does(lambda: page.goto(f"{twin_url}{ORDERS}"))
        .does(lambda: page.click(".approve"))
        .waits(heard(said, "코드를 찾지 못한"))
        .waits(asked(out, "/app/orders/approve.json", times=2))
        .types("1", "q")
    )

    run = make(page, tmp_path, layout, person, said, on=["app", "twin"])

    approvals = [
        [row["사이트"], row["No"], row["응답의 메시지 코드"]]
        for row in run.rows(REQUESTS)
        if row["경로"] == "/app/orders/approve.json"
    ]
    # An answer that spells its code out is told on any site. A wording on a
    # screen is told only where the site's message files were read.
    assert approvals == [["app", "1", "M-201"], ["twin", "2", "M-201"]]
    assert run.cells(MESSAGES, "사이트", "코드", "문구") == [
        ["app", "M-201", KOREAN["M-201"]],
        ["twin", "", KOREAN["M-201"]],
    ]
    assert any("사이트 'twin': 메시지 파일을 읽지 않아" in line for line in said)
    assert not any("사이트 'app': 메시지 파일을 읽지 않아" in line for line in said)
    # Nothing went outside the two sites, so nothing is filed by its host.
    assert all(row["사이트"] for row in run.rows(REQUESTS))


def test_keeps_the_screens_it_was_told_to_keep_out(
    page: Page, tmp_path: Path, layout: Layout, shared_site: Site, sites_file: Path
) -> None:
    words = write_words(tmp_path / "i18n")
    sites_file.write_text(
        describe_app(shared_site.url, labels=words, start="screens/secret"),
        encoding="utf-8",
    )
    said: list[str] = []
    person = (
        Person()
        .does(lambda: page.click(".odd"))
        .waits(heard(said, "코드를 찾지 못한"))
        .does(lambda: page.click(".approve"))
        .waits(heard(said, "M-201"))
        .types("1")
        # On a screen that may be kept, with the pictures switched off by hand.
        .does(lambda: page.goto(f"{shared_site.url}{ORDERS}"))
        .types("x")
        .does(lambda: page.click(".odd"))
        .waits(heard(said, "코드를 찾지 못한", times=2))
        .types("1")
        # The same notice again, once the one before it has gone.
        .waits(lambda: page.locator(".toast").is_hidden())
        .does(lambda: page.click(".odd"))
        .waits(heard(said, "코드를 찾지 못한", times=3))
        .types("1", "q")
    )

    run = make(page, tmp_path, layout, person, said)

    assert run.cells(MESSAGES, "문구", "사진") == [
        ["(남기지 않음)", "(찍지 않는 화면)"],
        # A wording the files have gives nothing away, so it is kept.
        [KOREAN["M-201"], "(찍지 않는 화면)"],
        ["(남기지 않음)", "(사진 끔)"],
        # Switched off for one step only.
        [ODD_NOTICE, run.pictures()[0]],
    ]
    assert [row["사진"] for row in run.rows(STEPS)] == [
        "(찍지 않는 화면); (찍지 않는 화면); (찍지 않는 화면)",
        "(사진 끔); (사진 끔)",
        "; ".join(run.pictures()),
    ]
    assert len(run.pictures()) == 2


def test_keeps_a_screen_out_for_as_long_as_something_on_it_shows(
    page: Page, tmp_path: Path, layout: Layout
) -> None:
    said: list[str] = []
    person = (
        Person()
        # A panel comes up at the same address, with what must not be kept.
        .does(lambda: page.click(".reveal"))
        .does(lambda: page.click(".odd"))
        .waits(heard(said, "코드를 찾지 못한"))
        .types("1")
        .does(lambda: page.click(".reveal"))
        .waits(lambda: page.locator(".toast").is_hidden())
        .does(lambda: page.click(".odd"))
        .waits(heard(said, "코드를 찾지 못한", times=2))
        .types("1", "q")
    )

    run = make(page, tmp_path, layout, person, said)

    assert run.cells(MESSAGES, "문구", "사진") == [
        ["(남기지 않음)", "(찍지 않는 화면)"],
        [ODD_NOTICE, run.pictures()[0]],
    ]
    assert [row["사진"] for row in run.rows(STEPS)] == [
        "(찍지 않는 화면); (찍지 않는 화면)",
        "; ".join(run.pictures()),
    ]
    assert len(run.pictures()) == 2
    assert TEMPORARY.encode() not in run.kept()


def test_refuses_a_mark_of_such_a_screen_that_it_cannot_look_for(
    page: Page,
    tmp_path: Path,
    layout: Layout,
    shared_site: Site,
    sites_file: Path,
) -> None:
    unreadable = RECORDED.replace('[".temporary"]', "['xpath=//[']")
    assert unreadable != RECORDED
    sites_file.write_text(
        describe_app(shared_site.url, record=unreadable), encoding="utf-8"
    )
    visits = len(shared_site.visits)

    with pytest.raises(RunbotError) as failure:
        make(page, tmp_path, layout, Person().types("q"))

    assert "no_photo_showing" in str(failure.value)
    assert "xpath=//[" in str(failure.value)
    # Found out before the site was opened.
    assert len(shared_site.visits) == visits


def test_an_answer_the_page_took_along_is_said_to_be_unread(
    page: Page, tmp_path: Path, layout: Layout, shared_site: Site
) -> None:
    out = tmp_path / "기록"
    person = (
        Person()
        .does(lambda: page.click(".leave"))
        .waits(lambda: page.url.endswith("/app/screens/clean"))
        .waits(asked(out, "/app/orders/save.json"))
        .types("1", "q")
    )

    run = make(page, tmp_path, layout, person)

    saved = next(
        row for row in run.rows(REQUESTS) if row["경로"] == "/app/orders/save.json"
    )
    # The page moved on at once. Whether the answer could still be read is a
    # matter of a moment, and the row says which it was.
    assert (saved["응답의 목록"], saved["비고"]) in (
        ("rows 1건", ""),
        ("", "본문 못 읽음"),
    )
    # That the server took the request and answered is kept either way.
    assert (saved["상태"], saved["본문의 칸"]) == ("200", "memo")
    assert TYPED.encode() not in run.kept()
    assert run.rows(STEPS)[0]["화면"] == "/app/screens/clean"


def test_notes_moves_and_takes_a_verdict_back(
    page: Page, tmp_path: Path, layout: Layout
) -> None:
    said: list[str] = []
    person = Person().types(
        "m 화면이 느림",
        "ㅔ",
        "3 권한 없는 계정",
        "u",
        "통과",
        "g ts-01-01 4",
        "",
        "?",
        "zzz",
        "g 99",
        "g",
        "4",
        "1",
        "u",
        "q",
    )

    run = make(page, tmp_path, layout, person, said)

    assert [[row["No"], row["판정"], row["사유·메모"]] for row in run.rows(STEPS)] == [
        ["1", "메모", "화면이 느림"],
        ["1", "통과", ""],
        ["2", "막힘", "권한 없는 계정"],
        ["2", "되돌림", ""],
        ["2", "통과", ""],
        ["4", "미실시", ""],
        ["4", "되돌림", ""],
    ]
    told = "\n".join(said)
    assert (
        "[2/4] TS-01 · TS-01-01 주문 승인 · No 2 · 담당자 · [창구] 접수 > 목록" in told
    )
    assert "할 일: 주문을 선택하고 [승인]을 누른다" in told
    assert "기대 결과: 「승인되었습니다.(M-201)」가 표시된다" in told
    assert "예상 코드: M-201" in told
    assert "모르는 명령입니다" in told
    assert "'99': 그런 자리가 없습니다" in told
    assert "   1  TS-01 · TS-01-01 주문 승인" in told
    assert "한글 자판 그대로" in told
    assert "판정할 단계가 없습니다" in told
    assert "마지막 단계까지 지났습니다" in told
    # A step that was not done shows no message, which is not held against it.
    assert run.rows(STEPS)[5]["코드 대조"] == ""
    assert run.summary.verdicts == {"통과": 2, "막힘": 1, "미실시": 1}


@pytest.mark.parametrize("slip", ["q 3", "ㅂ 3", "끝 3"])
def test_does_not_end_when_something_follows_the_word_to_end(
    page: Page, tmp_path: Path, layout: Layout, slip: str
) -> None:
    said: list[str] = []

    run = make(page, tmp_path, layout, Person().types(slip, "1", " q "), said)

    assert (
        f"'{slip}': 끝내지 않았습니다. 끝내려면 q만 치고, "
        "다른 단계로 가려면 g를 쓰세요(예: g 3)."
    ) in said
    # It went on at the step it was at, and a bare q still ends it.
    assert [[row["No"], row["판정"]] for row in run.rows(STEPS)] == [["1", "통과"]]


def test_a_run_adds_to_the_record_an_earlier_run_left(
    page: Page, tmp_path: Path, layout: Layout
) -> None:
    earlier = make(
        page,
        tmp_path,
        layout,
        Person().types("1", "q"),
        started=datetime(2027, 1, 8, 9, 30),
    )
    kept = earlier.kept()
    said: list[str] = []

    later = make(
        page,
        tmp_path,
        layout,
        Person().types("2", "q"),
        said,
        started=datetime(2027, 1, 9, 14, 0, 5),
    )

    assert later.cells(STEPS, "실행", "판정") == [
        ["2027-01-08 09:30:00", "통과"],
        ["2027-01-09 14:00:05", "실패"],
    ]
    assert any("이미 단계 1줄이 있어 이어서 적습니다" in line for line in said)
    # What the earlier run wrote is still there, as it wrote it.
    assert all(part in later.kept() for part in kept.split(b"\r\n") if part)
    assert [name[:15] for name in later.pictures()] == [
        "20270108-093000",
        "20270109-140005",
    ]


def test_ctrl_c_ends_a_run_with_its_record_kept(
    page: Page, tmp_path: Path, layout: Layout
) -> None:
    out = tmp_path / "기록"
    person = (
        Person()
        .does(lambda: page.click(".search"))
        .waits(asked(out, "/app/orders/list.json"))
        .types("1")
        .does(lambda: page.click(".away"))
        .does(lambda: page.wait_for_timeout(300))
        .presses_ctrl_c()
    )

    run = make(page, tmp_path, layout, person)

    assert run.summary.interrupted
    assert run.cells(STEPS, "No", "판정") == [["1", "통과"]]
    assert asked(out, "/app/orders/list.json")()
    # What was still being counted when it ended is written out as well.
    assert ["사이트 밖 1건", "2"] in run.cells(REQUESTS, "비고", "No")


def test_ctrl_c_at_a_terminal_is_noted_and_the_run_ends_in_order(
    page: Page, tmp_path: Path, layout: Layout
) -> None:
    usual = signal.getsignal(signal.SIGINT)
    # The signal itself, as a terminal sends it: nothing is raised where it
    # falls, and the run ends at its next look.
    person = (
        Person()
        .types("m 끊기 전의 메모")
        .does(lambda: signal.raise_signal(signal.SIGINT))
        .types("1")
    )

    run = make(page, tmp_path, layout, person)

    assert run.summary.interrupted
    assert run.cells(STEPS, "판정", "사유·메모") == [["메모", "끊기 전의 메모"]]
    # Ctrl+C means what it always means again, once the run is over.
    assert signal.getsignal(signal.SIGINT) is usual


def test_goes_on_in_another_window_and_ends_when_the_last_one_closes(
    page: Page, tmp_path: Path, layout: Layout
) -> None:
    out = tmp_path / "기록"
    said: list[str] = []
    # A browser of its own: this run ends by closing every window it has.
    engine = page.context.browser
    assert engine is not None
    context = engine.browser_type.launch_persistent_context(
        tmp_path / "profile", channel="msedge", headless=True
    )
    own = context.pages[0]

    def later_window() -> Page:
        return context.pages[-1]

    person = (
        Person()
        .does(lambda: own.click(".detail"))
        .waits(heard(said, "M-203"))
        .does(own.close)
        .does(lambda: later_window().evaluate("fetch('/app/orders/detail.json')"))
        .waits(asked(out, "/app/orders/detail.json", times=2))
        .types("1")
        .does(lambda: later_window().close())
        .types("never read")
    )

    try:
        run = make(own, tmp_path, layout, person, said)
    finally:
        context.close()

    assert not run.summary.interrupted
    assert run.cells(STEPS, "판정", "화면") == [["통과", "/app/screens/detail"]]
    assert [name.count("창2") for name in run.pictures()] == [1, 1]


def test_a_run_ends_when_the_keyboard_is_gone(
    page: Page, tmp_path: Path, layout: Layout
) -> None:
    run = make(page, tmp_path, layout, Person().types("1"))

    assert run.cells(STEPS, "판정") == [["통과"]]
    assert not run.summary.interrupted


def test_will_not_record_a_site_it_knows_too_little_about(
    shared_site: Site, sites_file: Path
) -> None:
    sites_file.write_text(describe_app(shared_site.url, record=None), encoding="utf-8")
    with pytest.raises(RunbotError) as untold:
        ready([find("app")])
    without = RECORDED.replace("leave_out = '/sign-in$'", "")
    assert without != RECORDED
    sites_file.write_text(
        describe_app(shared_site.url, record=without), encoding="utf-8"
    )
    with pytest.raises(RunbotError) as unsafe:
        ready([find("app")])
    with pytest.raises(RunbotError):
        ready([])

    assert "[app.record]" in str(untold.value)
    assert "leave_out" in str(unsafe.value)


def test_refuses_a_place_for_messages_the_page_could_not_watch(
    page: Page,
    tmp_path: Path,
    layout: Layout,
    shared_site: Site,
    sites_file: Path,
) -> None:
    spelled = RECORDED.replace('".notice .words"', "'.notice >> text=확인'")
    assert spelled != RECORDED
    sites_file.write_text(
        describe_app(shared_site.url, record=spelled), encoding="utf-8"
    )

    with pytest.raises(RunbotError) as failure:
        make(page, tmp_path, layout, Person().types("q"))

    assert ".notice >> text=확인" in str(failure.value)
    assert shared_site.visits == [] or ORDERS not in shared_site.visits[-1:]


@pytest.mark.parametrize(
    ("candidates", "expected", "verdict"),
    [
        (["M-201"], ["M-201"], SAME),
        (["M-201"], ["M-201", "M-204"], SAME),
        (["M-204", "M-208"], ["M-204", "M-208"], SAME),
        # It could be the expected one, and it could as well be the other.
        (["M-204", "M-208"], ["M-204"], AMONG),
        (["M-207"], ["M-201"], OTHER),
        (["M-207"], [], NONE_EXPECTED),
        ([], ["M-201"], NO_CODE),
        ([], [], NO_CODE),
    ],
)
def test_a_message_is_the_expected_one_only_if_it_can_be_no_other(
    candidates: list[str], expected: list[str], verdict: str
) -> None:
    assert held(candidates, expected) == verdict


def test_narrows_a_run_to_the_sheets_and_cases_asked_for(
    tmp_path: Path, layout: Layout
) -> None:
    second = [Line(1, "회원을 찾는다", "회원이 표시된다", case="TS-02-01", name="회원")]
    third = [
        Line(1, "청구서를 연다", "청구서가 표시된다", case="TS-03-01", name="청구"),
        Line(1, "청구서를 보낸다", "메일이 간다", case="TS-03-02", name="발송"),
    ]
    book = write_book(
        tmp_path / "plan_r3.xlsx", {"TS-01": PLAN, "TS-02": second, "TS-03": third}
    )
    steps = read_steps(book, layout)

    def picked(sheets: list[str], cases: list[str]) -> list[tuple[str, str]]:
        return [
            (step.case_id, step.step) for step in chosen_steps(steps, sheets, cases)
        ]

    assert len(picked([], [])) == 7
    assert picked(["TS-02"], []) == [("TS-02-01", "1")]
    # In the workbook's order, whichever way they were asked for.
    assert picked(["TS-02"], ["TS-03-02", "TS-01-01"])[4:] == [
        ("TS-02-01", "1"),
        ("TS-03-02", "1"),
    ]
    with pytest.raises(RunbotError) as failure:
        chosen_steps(steps, ["TS-09"], [])
    assert "TS-09" in str(failure.value)
    with pytest.raises(RunbotError):
        chosen_steps(steps, [], ["TS-01-99"])
