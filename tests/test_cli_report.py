"""`runbot scenario report`, against made-up workbooks and records."""

from pathlib import Path

import pytest
from fake_book import SECRET, Line, write_book
from fake_record import Run

from runbot.cli import main
from runbot.scenario import Layout


@pytest.fixture
def book(tmp_path: Path) -> Path:
    lines = [
        Line(1, "주문을 연다", case="TS-01-01", name="주문 승인"),
        Line(2, "[승인]을 누른다", "「승인되었습니다.(M-201)」가 표시된다"),
    ]
    return write_book(tmp_path / "plan_r3.xlsx", {"TS-01": lines})


@pytest.fixture
def folder(tmp_path: Path, layout: Layout) -> Path:
    """A record of the first step, with a row of another edition beside it."""
    folder = tmp_path / "기록"
    Run(folder, layout).go("1").request().verdict("통과")
    Run(folder, layout, edition="2").go("1").verdict("실패")
    return folder


def command(folder: Path, book: Path, target: Path) -> list[str]:
    given = ["--record", str(folder), "--scenario", str(book), "--md", str(target)]
    return ["scenario", "report", *given]


def test_scenario_report_saves_a_draft_and_says_what_is_not_in_it(
    folder: Path, book: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    target = tmp_path / "초안.md"

    assert main(command(folder, book, target)) == 0

    saved = target.read_bytes()
    assert saved.startswith("# 통합테스트 실측 결과 초안 (판 3, 2027-01-08)\n".encode())
    assert b"\r" not in saved
    assert SECRET.encode() not in saved
    # Where the record lies is nobody's business but the person's.
    assert str(tmp_path).encode() not in saved
    shown = capsys.readouterr()
    assert shown.out == (
        "판 '3'의 케이스 1개(단계 2개)를 담았습니다. "
        "통과 1건, 실패 0건, 막힘 0건, 미실시 0건, 기록 없음 1건. "
        f"초안을 {target}에 저장했습니다.\n"
    )
    assert shown.err == "다른 판의 기록은 담지 않음: 판 '2'(단계 1줄).\n"


def test_scenario_report_leaves_what_it_reads_as_it_was(
    folder: Path, book: Path, tmp_path: Path
) -> None:
    read = [book, *(path for path in folder.rglob("*") if path.is_file())]
    before = [path.read_bytes() for path in read]
    listed = sorted(folder.rglob("*"))

    assert main(command(folder, book, tmp_path / "초안.md")) == 0

    assert [path.read_bytes() for path in read] == before
    assert sorted(folder.rglob("*")) == listed


def test_scenario_report_never_writes_over_a_file(
    folder: Path, book: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    target = tmp_path / "초안.md"
    target.write_text("고쳐 쓴 초안", encoding="utf-8")
    before = book.read_bytes()

    assert main(command(folder, book, target)) == 1
    assert "이미 있습니다" in capsys.readouterr().err
    assert main(command(folder, book, book)) == 1

    assert target.read_text(encoding="utf-8") == "고쳐 쓴 초안"
    assert book.read_bytes() == before


def test_scenario_report_puts_nothing_into_the_record(
    folder: Path, book: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    target = folder / "초안.md"

    assert main(command(folder, book, target)) == 1

    assert "기록 폴더 안입니다" in capsys.readouterr().err
    assert not target.exists()


def test_scenario_report_checks_the_cheap_things_first(
    folder: Path, book: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    missing_book = tmp_path / "없는 판.xlsx"
    nowhere = tmp_path / "없는 폴더" / "초안.md"
    target = tmp_path / "초안.md"

    assert main(command(folder, missing_book, nowhere)) == 1
    unwritable = capsys.readouterr().err
    assert main(command(tmp_path / "없는 기록", missing_book, target)) == 1
    no_record = capsys.readouterr().err
    assert main(command(folder, missing_book, target)) == 1
    no_book = capsys.readouterr().err

    assert str(nowhere) in unwritable
    assert "없는 기록" in no_record
    assert "없는 판.xlsx" in no_book
    # Nothing is left behind where a draft could not be made.
    assert not target.exists()
    assert not (tmp_path / "없는 기록").exists()


@pytest.mark.parametrize("left_out", ["--record", "--scenario", "--md"])
def test_scenario_report_has_to_be_told_all_three(
    folder: Path,
    book: Path,
    tmp_path: Path,
    left_out: str,
    capsys: pytest.CaptureFixture[str],
) -> None:
    words = command(folder, book, tmp_path / "초안.md")
    at = words.index(left_out)

    with pytest.raises(SystemExit):
        main([*words[:at], *words[at + 2 :]])

    assert left_out in capsys.readouterr().err
