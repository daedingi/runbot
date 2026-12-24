"""The tables and pictures a run adds to its record."""

import contextlib
from collections.abc import Iterator
from datetime import datetime, timedelta
from pathlib import Path

import pytest
import pywintypes
import win32con
import win32file

from runbot import csvfile
from runbot.errors import RunbotError
from runbot.history import read_record
from runbot.logbook import MESSAGES, PHOTOS, REQUESTS, STEPS, Logbook, Place, Table
from runbot.scenario import Layout

HEADER = ["실행", "판정", "사유·메모"]
STARTED = datetime(2027, 1, 8, 9, 30, 7)


@contextlib.contextmanager
def held_by_another_program(path: Path) -> Iterator[None]:
    """Hold a file the way a spreadsheet program does while it has it open."""
    handle = win32file.CreateFile(
        str(path),
        win32con.GENERIC_READ | win32con.GENERIC_WRITE,
        0,  # shared with nobody
        None,
        win32con.OPEN_EXISTING,
        0,
        None,
    )
    try:
        yield
    finally:
        handle.Close()


def test_a_table_starts_with_its_header_and_grows_a_row_at_a_time(
    tmp_path: Path,
) -> None:
    table = Table(tmp_path / "단계.csv", HEADER)

    table.add(["1", "통과", ""])
    table.add(["1", "실패", '쉼표, 따옴표 "와" 줄\n바꿈'])

    # As a spreadsheet program on Korean Windows opens without being told how.
    assert table.path.read_bytes().startswith("\ufeff실행,판정,사유·메모\r\n".encode())
    assert csvfile.read_rows(table.path) == [
        {"실행": "1", "판정": "통과", "사유·메모": ""},
        {"실행": "1", "판정": "실패", "사유·메모": '쉼표, 따옴표 "와" 줄\n바꿈'},
    ]
    assert table.width == 3


def test_a_later_run_adds_to_what_an_earlier_one_wrote(tmp_path: Path) -> None:
    earlier = Table(tmp_path / "단계.csv", HEADER)
    earlier.add(["1", "통과", ""])
    written = earlier.path.read_bytes()

    later = Table(tmp_path / "단계.csv", HEADER)
    later.check()
    later.add(["2", "실패", ""])

    assert later.before == 1
    assert later.path.read_bytes().startswith(written)
    assert [row["실행"] for row in csvfile.read_rows(later.path)] == ["1", "2"]
    # One header, and one mark at the very start that says the file is UTF-8.
    assert later.path.read_bytes().count("실행".encode()) == 1
    assert later.path.read_bytes().count(b"\xef\xbb\xbf") == 1


def test_a_row_cut_off_by_an_earlier_run_does_not_swallow_the_next(
    tmp_path: Path,
) -> None:
    table = Table(tmp_path / "단계.csv", HEADER)
    table.add(["1", "통과", ""])
    with table.path.open("ab") as file:
        file.write("1,실패,끝까지 못 적".encode())

    later = Table(tmp_path / "단계.csv", HEADER)
    later.check()
    later.add(["2", "통과", ""])
    later.add(["2", "막힘", ""])

    lines = later.path.read_text(encoding="utf-8-sig").splitlines()
    assert lines[2:] == ["1,실패,끝까지 못 적", "2,통과,", "2,막힘,"]


def test_a_table_cut_off_inside_a_letter_can_still_be_added_to(
    tmp_path: Path, layout: Layout
) -> None:
    folder = tmp_path / "기록"
    place = Place("3", "TS-01", "TS-01-01", "1", "담당자")
    earlier = Logbook(folder, layout, STARTED)
    earlier.open()
    earlier.steps.add([*earlier.row(STARTED.timestamp(), place), "창구", "통과"])
    with earlier.steps.path.open("ab") as file:
        file.write("2027-01-08 09:30:07,2027-01-08 09:31:00.000,3,담".encode()[:-1])
    written = earlier.steps.path.read_bytes()

    later = Logbook(folder, layout, STARTED + timedelta(hours=1))
    later.open()
    later.steps.add([*later.row(STARTED.timestamp(), place), "창구", "실패"])

    # What was cut off stays as it is, and the new row has a line of its own.
    assert later.steps.path.read_bytes().startswith(written + b"\r\n2027-01-08 10:30")
    kept = read_record(folder, layout)
    assert [row.cells["판정"] for row in kept.steps] == ["통과", "실패"]
    assert kept.damaged == {STEPS: 1}


def test_will_not_add_to_a_table_with_other_columns(tmp_path: Path) -> None:
    Table(tmp_path / "단계.csv", HEADER).add(["1", "통과", ""])
    other = Table(tmp_path / "단계.csv", [*HEADER, "사진"])
    before = other.path.read_bytes()

    with pytest.raises(RunbotError) as failure:
        other.check()

    assert "단계.csv" in str(failure.value)
    assert other.path.read_bytes() == before


def test_rows_wait_while_another_program_holds_the_table(tmp_path: Path) -> None:
    table = Table(tmp_path / "단계.csv", HEADER)
    table.add(["1", "통과", ""])

    with held_by_another_program(table.path):
        table.add(["1", "실패", "잠긴 동안"])
        table.add(["1", "막힘", "잠긴 동안"])
        assert table.held
        assert not table.flush()
    # Let go of, the table takes what waited, in the order it came.
    table.add(["1", "미실시", ""])

    assert not table.held
    assert [row["판정"] for row in csvfile.read_rows(table.path)] == [
        "통과",
        "실패",
        "막힘",
        "미실시",
    ]


def test_will_not_start_on_a_table_another_program_holds(tmp_path: Path) -> None:
    table = Table(tmp_path / "단계.csv", HEADER)
    table.add(["1", "통과", ""])

    with held_by_another_program(table.path), pytest.raises(RunbotError):
        Table(tmp_path / "단계.csv", HEADER).check()


def test_rows_that_never_got_in_are_set_aside_at_the_end(
    tmp_path: Path, layout: Layout
) -> None:
    book = Logbook(tmp_path / "기록", layout, STARTED)
    book.open()
    book.steps.add([*book.row(STARTED.timestamp(), Place("3")), "창구", "통과"])

    with held_by_another_program(book.steps.path):
        row = [*book.row(STARTED.timestamp(), Place("3")), "창구", "실패"]
        book.steps.add(row)
        told = book.close()

    aside = book.folder / "단계 밀린 줄 20270108-093007.csv"
    assert len(told) == 1
    assert "단계.csv" in told[0]
    assert aside.name in told[0]
    assert [row["판정"] for row in csvfile.read_rows(aside)] == ["실패"]
    assert [row["판정"] for row in csvfile.read_rows(book.steps.path)] == ["통과"]
    # Nothing waits any more, so nothing is said twice.
    assert book.close() == []


def test_a_record_is_three_tables_and_a_folder_of_pictures(
    tmp_path: Path, layout: Layout
) -> None:
    book = Logbook(tmp_path / "기록", layout, STARTED)

    book.open()

    assert [table.path.name for table in book.tables] == [STEPS, REQUESTS, MESSAGES]
    assert (book.folder / PHOTOS).is_dir()
    # The workbook's own names for its columns head the same columns here.
    where = ["실행", "시각", "판", "시트", "Case No", "No", "담당"]
    place = Place("3", "TS-01", "TS-01-01", "2", "담당자")
    for table in book.tables:
        table.add([*book.row(STARTED.timestamp() + 0.25, place)])
        (row,) = csvfile.read_rows(table.path)
        assert list(row)[:7] == where
        assert list(row.values())[:7] == [
            "2027-01-08 09:30:07",
            "2027-01-08 09:30:07.250",
            "3",
            "TS-01",
            "TS-01-01",
            "2",
            "담당자",
        ]


def test_names_a_picture_after_its_run_and_its_place(
    tmp_path: Path, layout: Layout
) -> None:
    book = Logbook(tmp_path / "기록", layout, STARTED)
    place = Place("3", "TS-01", "TS-01-01", "2", "담당자")
    # A sheet and a case named with marks a file's name cannot have.
    awkward = Place("3", 'A/B: "x"', "C*1?", "<2>", "담당자")

    names = [
        book.picture(place, "단계").name,
        book.picture(place, "메시지-창2").name,
        book.picture(Place("3"), "사진").name,
        book.picture(awkward, "단계").name,
    ]

    assert names == [
        "20270108-093007-001-TS-01-TS-01-01-2-단계.png",
        "20270108-093007-002-TS-01-TS-01-01-2-메시지-창2.png",
        "20270108-093007-003-사진.png",
        "20270108-093007-004-A_B___x_-C_1_-_2_-단계.png",
    ]
    assert book.picture(place, "단계").parent == book.folder / PHOTOS


def test_will_not_take_a_place_that_cannot_hold_a_record(
    tmp_path: Path, layout: Layout
) -> None:
    file = tmp_path / "기록.txt"
    file.write_text("폴더가 아님", encoding="utf-8")

    with pytest.raises(RunbotError) as not_a_folder:
        Logbook(file, layout, STARTED).check()
    with pytest.raises(RunbotError) as nowhere:
        Logbook(tmp_path / "없는 폴더" / "기록", layout, STARTED).check()

    assert "기록.txt" in str(not_a_folder.value)
    assert "없는 폴더" in str(nowhere.value)
    assert file.read_text(encoding="utf-8") == "폴더가 아님"
    # Asking made nothing.
    Logbook(tmp_path / "새 기록", layout, STARTED).check()
    assert not (tmp_path / "새 기록").exists()


def test_holding_a_file_really_keeps_others_out(tmp_path: Path) -> None:
    path = tmp_path / "held.csv"
    path.write_text("x", encoding="utf-8")

    with held_by_another_program(path), pytest.raises(OSError):
        path.open("a", encoding="utf-8")
    with pytest.raises(pywintypes.error), held_by_another_program(tmp_path / "none"):
        pass
