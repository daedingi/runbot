"""The command line, exercised against a local site and a small real program."""

import re
import subprocess
import sys
import uuid
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from runbot.browser import open_browser
from runbot.cli import build_parser, main
from runbot.errors import RunbotError

if TYPE_CHECKING:
    from conftest import Program, Site


def test_no_command_lists_what_runbot_can_do(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert main([]) == 0

    assert "browser" in capsys.readouterr().out


def test_a_command_loads_only_the_library_it_uses() -> None:
    # A fresh process, because other tests have already loaded the libraries here.
    libraries = ("playwright", "pywinauto", "openpyxl")
    code = (
        "import sys; from runbot.cli import main; main([]); "
        f"print([lib for lib in {libraries} if lib in sys.modules])"
    )

    result = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True
    )

    assert result.stdout.splitlines()[-1] == "[]"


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


def test_desktop_inspect_lists_the_controls_of_a_window(
    program: Program, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["desktop", "inspect", program.title]) == 0

    assert "추가" in capsys.readouterr().out


def test_desktop_read_prints_the_table_as_csv(
    program: Program, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["desktop", "read", program.title]) == 0

    assert capsys.readouterr().out == "이름,금액\n김철수,1500\n이영희,2300\n"


def test_desktop_read_saves_the_table_where_asked(
    program: Program, tmp_path: Path
) -> None:
    target = tmp_path / "장부.csv"

    assert main(["desktop", "read", program.title, "--csv", str(target)]) == 0

    saved = "\ufeff이름,금액\r\n김철수,1500\r\n이영희,2300\r\n"
    assert target.read_bytes() == saved.encode()


def test_desktop_fill_only_previews_unless_told_to_write(
    program: Program, tmp_path: Path
) -> None:
    rows = tmp_path / "rows.csv"
    rows.write_text("이름,금액\n홍길동,9900\n", encoding="utf-8")

    assert main(["desktop", "fill", program.title, str(rows), "--press", "추가"]) == 0

    assert program.rows() == [["김철수", "1500"], ["이영희", "2300"]]
    assert program.fields() == {"이름": "", "금액": ""}


def test_desktop_fill_enters_the_rows_when_told_to_write(
    program: Program, tmp_path: Path
) -> None:
    rows = tmp_path / "rows.csv"
    rows.write_text("이름,금액\n홍길동,9900\n", encoding="utf-8")
    command = ["desktop", "fill", program.title, str(rows), "--press", "추가"]

    assert main([*command, "--write"]) == 0

    assert program.rows() == [
        ["김철수", "1500"],
        ["이영희", "2300"],
        ["홍길동", "9900"],
    ]


def test_desktop_fill_refuses_a_file_with_no_rows(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    rows = tmp_path / "rows.csv"
    rows.write_text("이름,금액\n", encoding="utf-8")

    assert main(["desktop", "fill", "아무 창", str(rows), "--press", "추가"]) == 1

    assert capsys.readouterr().err


def test_desktop_command_fails_cleanly_when_the_window_is_not_open(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert main(["desktop", "inspect", f"없는 창 {uuid.uuid4().hex}"]) == 1

    assert capsys.readouterr().err


def test_browser_read_prints_a_table_as_csv(
    site: Site, capsys: pytest.CaptureFixture[str]
) -> None:
    command = ["browser", "read", site.url + "/tables", "--table", "월별 매출"]

    assert main(command) == 0

    assert capsys.readouterr().out == '월,매출\n1월,"1,200"\n2월,980\n'


def test_browser_read_saves_a_table_where_asked(site: Site, tmp_path: Path) -> None:
    target = tmp_path / "표.csv"

    assert main(["browser", "read", site.url + "/one-table", "--csv", str(target)]) == 0

    assert target.read_bytes() == "\ufeff이름\r\n가\r\n".encode()


def test_browser_read_reads_only_after_the_person_is_ready(
    site: Site, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def get_ready_then_press_enter(prompt: str = "") -> str:
        site.gate.set()
        return ""

    monkeypatch.setattr("builtins.input", get_ready_then_press_enter)

    assert main(["browser", "read", site.url + "/gated", "--wait", "--headless"]) == 0

    assert capsys.readouterr().out == "요청,상태\n가-1,대기\n"


def test_browser_read_fails_cleanly_on_a_page_without_a_table(
    site: Site, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["browser", "read", site.url + "/files"]) == 1

    assert capsys.readouterr().err


@pytest.mark.parametrize(
    ("options", "hidden"),
    [([], True), (["--wait"], False), (["--wait", "--headless"], True)],
    ids=["plain", "wait", "wait but hidden"],
)
def test_browser_read_shows_the_window_only_to_wait_for_the_person(
    monkeypatch: pytest.MonkeyPatch, options: list[str], hidden: bool
) -> None:
    asked_for: dict[str, object] = {}

    def refuse_to_open(**settings: object) -> None:
        # Stands in for opening a browser, which would put a window on the screen.
        asked_for.update(settings)
        raise RunbotError("not opening a browser in this test")

    monkeypatch.setattr("runbot.browser.open_browser", refuse_to_open)

    main(["browser", "read", "https://example.com", *options])

    assert asked_for["headless"] is hidden
