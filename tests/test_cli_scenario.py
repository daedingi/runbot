"""The scenario commands, against made-up workbooks (see fake_book.py)."""

import csv
import io
import os
from datetime import datetime
from pathlib import Path

import pytest
from fake_book import LAYOUT, SECRET, Line, write_book
from fake_words import describe_shop, write_words

from runbot.cli import main
from runbot.scenario import Layout

FIRST_CASE = [
    Line(
        1,
        "관리자 계정으로 포털에 로그인한다",
        "첫 화면이 표시되고 사용자 이름이 보인다",
        case="TS-01-01",
        name="주문 승인",
    ),
    Line(2, "주문을 선택하고 [승인]을 누른다", "「승인되었습니다.(M-201)」가 표시된다"),
    Line(3, "정산 메뉴에서 이번 달 청구서를 인쇄한다", "청구서가 PDF로 내려받아진다"),
]
# The same case in a later edition: renumbered, one step reworded, one step
# dropped and one added.
LATER_CASE = [
    Line(
        1,
        "관리자 계정으로 포털에 로그인한다",
        "첫 화면이 표시되고 사용자 이름이 보인다",
        case="TS-05-02",
        name="주문 승인",
    ),
    Line(
        2,
        "주문을 선택하고 [승인]을 클릭한다",
        "「승인되었습니다.(M-201)」가 표시된다",
    ),
    Line(3, "회원에게 안내 메일을 보낸다", "메일 한 통이 발송된다"),
]


def first(step: str) -> list[str]:
    """Where a step of FIRST_CASE is, as a row of the table says it."""
    return ["1", "TS-01", "TS-01-01", step]


def later(step: str) -> list[str]:
    """Where a step of LATER_CASE is, as a row of the table says it."""
    return ["2", "TS-05", "TS-05-02", step]


@pytest.fixture
def books(tmp_path: Path, layout: Layout) -> tuple[Path, Path]:
    """Two editions of one workbook, with the layout they have in the settings."""
    old = write_book(tmp_path / "plan_r1.xlsx", {"TS-01": FIRST_CASE})
    new = write_book(tmp_path / "plan_r2.xlsx", {"TS-05": LATER_CASE})
    return old, new


def test_scenario_diff_saves_how_the_steps_of_two_editions_pair_up(
    books: tuple[Path, Path], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    old, new = books
    target = tmp_path / "대조.csv"

    assert main(["scenario", "diff", str(old), str(new), "--csv", str(target)]) == 0

    saved = target.read_bytes()
    assert saved.startswith("\ufeff판정,닮은 정도,고른 쪽,바뀐 칸,새 판,".encode())
    rows = list(csv.reader(io.StringIO(saved.decode("utf-8-sig"), newline="")))
    # The verdict and who picked whom, then where the new and the old step are.
    assert [(row[0], row[2], row[3], row[4:8], row[8:12]) for row in rows[1:]] == [
        ("그대로", "서로", "", later("1"), first("1")),
        ("설명 바뀜", "서로", "할 일, Action", later("2"), first("2")),
        ("새로 생김", "", "", later("3"), [""] * 4),
        ("없어짐", "", "", [""] * 4, first("3")),
    ]
    alike = [int(row[1]) for row in rows[1:]]
    assert alike[0] == 100
    assert 60 <= alike[1] < 100
    assert max(alike[2:]) < 60
    assert capsys.readouterr().out == (
        "옛 판 '1'의 3단계와 새 판 '2'의 3단계를 견줬습니다. "
        "그대로 1건, 설명 바뀜 1건, 예상 결과 바뀜 0건, 설명·예상 결과 바뀜 0건, "
        "그 밖의 칸 바뀜 0건, 새로 생김 1건, 없어짐 1건. "
        f"결과를 {target}에 저장했습니다.\n"
    )


def test_scenario_diff_prints_the_table_when_not_told_where_to_save_it(
    books: tuple[Path, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    old, new = books

    assert main(["scenario", "diff", str(old), str(new)]) == 0

    shown = capsys.readouterr()
    rows = list(csv.reader(io.StringIO(shown.out, newline="")))
    assert [row[0] for row in rows] == [
        "판정",
        "그대로",
        "설명 바뀜",
        "새로 생김",
        "없어짐",
    ]
    assert "새 판 '2'의 3단계" in shown.err


def test_scenario_diff_takes_a_stricter_cutoff(
    books: tuple[Path, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    old, new = books

    assert main(["scenario", "diff", str(old), str(new), "--cutoff", "100"]) == 0

    rows = list(csv.reader(io.StringIO(capsys.readouterr().out, newline="")))
    assert [row[0] for row in rows[1:]] == [
        "그대로",
        *["새로 생김"] * 2,
        *["없어짐"] * 2,
    ]


def test_scenario_diff_never_shows_what_was_typed_in_at_a_step(
    books: tuple[Path, Path], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    old, new = books
    target = tmp_path / "result.csv"

    assert main(["scenario", "diff", str(old), str(new)]) == 0
    assert main(["scenario", "diff", str(old), str(new), "--csv", str(target)]) == 0

    assert SECRET not in "".join(capsys.readouterr())
    assert SECRET.encode() not in target.read_bytes()


def test_scenario_diff_leaves_the_workbooks_as_they_were(
    books: tuple[Path, Path], tmp_path: Path
) -> None:
    old, new = books
    before = old.read_bytes(), new.read_bytes()

    assert main(["scenario", "diff", str(old), str(new)]) == 0
    # Naming a workbook as the place to save to must not cost the workbook.
    assert main(["scenario", "diff", str(old), str(new), "--csv", str(new)]) == 1
    assert main(["scenario", "diff", str(old), str(new), "--csv", str(old)]) == 1

    assert (old.read_bytes(), new.read_bytes()) == before


def test_scenario_diff_checks_where_to_save_before_it_reads_anything(
    books: tuple[Path, Path], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    old, _new = books
    target = tmp_path / "no-such-folder" / "result.csv"
    missing = tmp_path / "없는 판.xlsx"

    assert main(["scenario", "diff", str(old), str(missing), "--csv", str(target)]) == 1

    # The place to save is what it complains about, not the workbook.
    shown = capsys.readouterr().err
    assert str(target) in shown
    assert "없는 판" not in shown


@pytest.mark.parametrize("cutoff", ["-1", "101"])
def test_scenario_diff_refuses_a_cutoff_that_is_not_a_share(
    books: tuple[Path, Path], cutoff: str, capsys: pytest.CaptureFixture[str]
) -> None:
    old, new = books

    assert main(["scenario", "diff", str(old), str(new), "--cutoff", cutoff]) == 1

    assert "--cutoff" in capsys.readouterr().err


def test_scenario_diff_fails_cleanly_without_a_workbook(
    books: tuple[Path, Path], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    old, _new = books

    assert main(["scenario", "diff", str(old), str(tmp_path / "없는 판.xlsx")]) == 1

    shown = capsys.readouterr()
    assert "없는 판.xlsx" in shown.err
    assert shown.out == ""


def test_scenario_diff_fails_cleanly_without_a_layout(
    tmp_path: Path, scenario_file: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    old = write_book(tmp_path / "plan_r1.xlsx", {"TS-01": FIRST_CASE})

    assert main(["scenario", "diff", str(old), str(old)]) == 1

    assert "scenario.example.toml" in capsys.readouterr().err


# A case that quotes the app's messages: as the files word them, nearly so,
# worded otherwise, and by a code the files do not have.
QUOTING_CASE = [
    Line(
        1,
        "주문을 선택하고 [승인]을 누른다",
        "「승인되었습니다.(M-201)」가 표시된다",
        case="TS-01-01",
        name="주문 승인",
        expected_en='The message "Approved. (M-201)" is displayed',
    ),
    Line(
        2,
        "주문을 선택하고 [삭제]를 누른다",
        "확인 창 「1건을 삭제하시겠습니까 ?(M-202)」에서 확인하면 "
        "「지웠습니다.(M-204)」가 표시된다",
        expected_en='After "Do you want to delete 1 item(s)? (M-202)" is confirmed, '
        '"Taken off the list. (M-240)" is displayed',
    ),
    Line(
        3, "목록을 다시 조회한다", "지운 주문이 목록에 없다", expected_en="It is gone"
    ),
]
FETCHED = datetime(2026, 11, 3, 9, 41)
COUNTS = (
    "판 '3'의 3단계 가운데 2단계에 메시지 코드가 적힌 6곳을 견줬습니다. "
    "같음 3건, 띄어쓰기·문장부호만 다름 1건, 다름 1건, 파일에 없음 1건, "
    "문구 못 찾음 0건. "
    "메시지 파일: ko.json(2026-11-03 09:41 수정), en.json(2026-11-03 09:41 수정)."
)


@pytest.fixture
def shop(tmp_path: Path, sites_file: Path) -> tuple[Path, Path]:
    """The message files of `shop`, a site the settings describe."""
    files = write_words(tmp_path / "i18n")
    for path in files:
        os.utime(path, (FETCHED.timestamp(), FETCHED.timestamp()))
    sites_file.write_text(describe_shop(files), encoding="utf-8")
    return files


@pytest.fixture
def quoting(tmp_path: Path, layout: Layout) -> Path:
    """A workbook that quotes messages, with the layout it has in the settings."""
    return write_book(tmp_path / "plan_r3.xlsx", {"TS-01": QUOTING_CASE})


def test_scenario_messages_saves_how_each_quoted_message_stands(
    quoting: Path,
    shop: tuple[Path, Path],
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    target = tmp_path / "메시지.csv"
    command = ["scenario", "messages", str(quoting), "--site", "shop"]

    assert main([*command, "--csv", str(target)]) == 0

    saved = target.read_bytes()
    assert saved.startswith("\ufeff판정,코드,칸,적힌 문구,지금 문구,판,".encode())
    rows = list(csv.reader(io.StringIO(saved.decode("utf-8-sig"), newline="")))
    assert rows[0][5:] == [
        "판",
        "시트",
        "Case No",
        "No",
        "포털",
        "메시지 파일",
        "파일 수정 시각",
    ]
    korean, english = (str(path) for path in shop)
    first = ["3", "TS-01", "TS-01-01", "1", "창구"]
    second = ["3", "TS-01", "TS-01-01", "2", "창구"]
    when = "2026-11-03 09:41"
    assert rows[1:] == [
        [
            "같음",
            "M-201",
            "기대 결과",
            "승인되었습니다.",
            "승인되었습니다.",
            *first,
            korean,
            when,
        ],
        ["같음", "M-201", "Expected", "Approved.", "Approved.", *first, english, when],
        [
            "띄어쓰기·문장부호만 다름",
            "M-202",
            "기대 결과",
            "1건을 삭제하시겠습니까 ?",
            "{0}건을 삭제하시겠습니까?",
            *second,
            korean,
            when,
        ],
        [
            "다름",
            "M-204",
            "기대 결과",
            "지웠습니다.",
            "목록에서 뺐습니다.",
            *second,
            korean,
            when,
        ],
        [
            "같음",
            "M-202",
            "Expected",
            "Do you want to delete 1 item(s)?",
            "Do you want to delete {0} item(s)?",
            *second,
            english,
            when,
        ],
        [
            "파일에 없음",
            "M-240",
            "Expected",
            "Taken off the list.",
            "",
            *second,
            english,
            when,
        ],
    ]
    assert capsys.readouterr().out == f"{COUNTS} 결과를 {target}에 저장했습니다.\n"


def test_scenario_messages_prints_the_table_when_not_told_where_to_save_it(
    quoting: Path, shop: tuple[Path, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["scenario", "messages", str(quoting), "--site", "shop"]) == 0

    shown = capsys.readouterr()
    rows = list(csv.reader(io.StringIO(shown.out, newline="")))
    assert [row[0] for row in rows] == [
        "판정",
        "같음",
        "같음",
        "띄어쓰기·문장부호만 다름",
        "다름",
        "같음",
        "파일에 없음",
    ]
    # When the files were last changed is part of what the verdicts mean.
    assert shown.err == f"{COUNTS}\n"


def test_scenario_messages_never_shows_what_was_typed_in_at_a_step(
    quoting: Path,
    shop: tuple[Path, Path],
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    target = tmp_path / "result.csv"
    command = ["scenario", "messages", str(quoting), "--site", "shop"]

    assert main(command) == 0
    assert main([*command, "--csv", str(target)]) == 0

    assert SECRET not in "".join(capsys.readouterr())
    assert SECRET.encode() not in target.read_bytes()


def test_scenario_messages_leaves_what_it_reads_as_it_was(
    quoting: Path, shop: tuple[Path, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    read = [quoting, *shop]
    before = [path.read_bytes() for path in read]
    command = ["scenario", "messages", str(quoting), "--site", "shop"]

    assert main(command) == 0
    # Naming a file it reads as the place to save to must not cost that file.
    for path in read:
        assert main([*command, "--csv", str(path)]) == 1
        assert str(path) in capsys.readouterr().err

    assert [path.read_bytes() for path in read] == before


def test_scenario_messages_checks_the_settings_before_it_reads_the_workbook(
    shop: tuple[Path, Path],
    layout: Layout,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    missing = tmp_path / "없는 판.xlsx"
    target = tmp_path / "no-such-folder" / "result.csv"
    command = ["scenario", "messages", str(missing)]

    assert main([*command, "--site", "nowhere"]) == 1
    unknown_site = capsys.readouterr().err
    assert main([*command, "--site", "shop", "--csv", str(target)]) == 1
    unwritable = capsys.readouterr().err
    assert main([*command, "--site", "shop"]) == 1
    no_workbook = capsys.readouterr()

    # Each complains about its own trouble, and only the last got to the workbook.
    assert "nowhere" in unknown_site
    assert "없는 판" not in unknown_site
    assert str(target) in unwritable
    assert "없는 판" not in unwritable
    assert "없는 판.xlsx" in no_workbook.err
    assert no_workbook.out == ""


def test_scenario_messages_needs_a_site_that_lists_its_message_files(
    quoting: Path,
    shop: tuple[Path, Path],
    sites_file: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    command = ["scenario", "messages", str(quoting), "--site", "shop"]

    sites_file.write_text(describe_shop([]), encoding="utf-8")
    assert main(command) == 1
    no_files = capsys.readouterr().err
    sites_file.write_text(describe_shop(shop[:1]), encoding="utf-8")
    assert main(command) == 1
    one_language = capsys.readouterr().err

    assert "label_files" in no_files
    assert r"^en\.json$" in one_language


def test_scenario_messages_needs_the_layout_to_name_the_message_files(
    quoting: Path,
    shop: tuple[Path, Path],
    scenario_file: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    written = "message_files = ['^ko\\.json$', '^en\\.json$']"
    assert written in LAYOUT
    scenario_file.write_text(LAYOUT.replace(written, ""), encoding="utf-8")

    assert main(["scenario", "messages", str(quoting), "--site", "shop"]) == 1

    assert "message_files" in capsys.readouterr().err


def test_scenario_messages_will_not_guess_which_site_to_hold_against(
    quoting: Path, shop: tuple[Path, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit):
        main(["scenario", "messages", str(quoting)])

    assert "--site" in capsys.readouterr().err
