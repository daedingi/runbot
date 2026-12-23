"""What a person types during a recording, and where it takes them."""

import io
import time
from pathlib import Path

import pytest
from fake_book import Line, write_book

from runbot.marks import (
    HELP,
    LEGEND,
    SEATED_HELP,
    SEATED_LEGEND,
    Keyboard,
    Kind,
    Mark,
    Walk,
    read,
)
from runbot.scenario import Layout, read_steps


@pytest.mark.parametrize(
    ("line", "mark"),
    [
        ("1", Mark(Kind.VERDICT, "통과")),
        ("p", Mark(Kind.VERDICT, "통과")),
        # The same key with the keyboard left in Korean.
        ("ㅔ", Mark(Kind.VERDICT, "통과")),
        ("통과", Mark(Kind.VERDICT, "통과")),
        ("P", Mark(Kind.VERDICT, "통과")),
        ("2 저장이  안 됨 ", Mark(Kind.VERDICT, "실패", "저장이 안 됨")),
        ("ㄹ 저장이 안 됨", Mark(Kind.VERDICT, "실패", "저장이 안 됨")),
        ("3", Mark(Kind.VERDICT, "막힘")),
        ("ㅠ 계정 없음", Mark(Kind.VERDICT, "막힘", "계정 없음")),
        ("4", Mark(Kind.VERDICT, "미실시")),
        ("n", Mark(Kind.VERDICT, "미실시")),
        ("m 두 번 눌러야 함", Mark(Kind.NOTE, words="두 번 눌러야 함")),
        ("ㅡ 두 번 눌러야 함", Mark(Kind.NOTE, words="두 번 눌러야 함")),
        ("s", Mark(Kind.PHOTO)),
        ("x", Mark(Kind.NO_PHOTO)),
        ("u", Mark(Kind.BACK)),
        ("되돌리기", Mark(Kind.BACK)),
        ("g TS-01-01 3", Mark(Kind.GO, words="TS-01-01 3")),
        ("ㅎ 12", Mark(Kind.GO, words="12")),
        ("w", Mark(Kind.WINDOW)),
        ("ㅈ 접수  담당자", Mark(Kind.WINDOW, words="접수 담당자")),
        ("창 승인자", Mark(Kind.WINDOW, words="승인자")),
        ("q", Mark(Kind.QUIT)),
        ("ㅂ", Mark(Kind.QUIT)),
        ("?", Mark(Kind.HELP)),
        ("", Mark(Kind.LOOK)),
        ("   ", Mark(Kind.LOOK)),
        # Not a command: nothing is guessed from it.
        ("pass", Mark(Kind.UNKNOWN)),
        ("12", Mark(Kind.UNKNOWN)),
    ],
)
def test_reads_a_typed_line_as_a_command(line: str, mark: Mark) -> None:
    assert read(line) == mark


def test_every_key_in_the_legend_is_a_command() -> None:
    keys = [part.split()[0] for part in LEGEND.split(" · ")]

    assert keys == ["1", "2", "3", "4", "m", "s", "x", "u", "g", "q", "?"]
    assert all(read(key).kind is not Kind.UNKNOWN for key in keys)
    # The help ends with what the same keys type on a Korean keyboard.
    korean = HELP[HELP.rindex("(") + 1 : HELP.rindex(")")].split()
    assert len(korean) == 10
    assert all(read(key).kind is not Kind.UNKNOWN for key in korean)


def test_a_run_with_seats_has_a_key_for_their_windows_as_well() -> None:
    keys = [part.split()[0] for part in SEATED_LEGEND.split(" · ")]

    assert keys == ["1", "2", "3", "4", "m", "s", "x", "u", "g", "w", "q", "?"]
    assert read("w").kind is Kind.WINDOW
    korean = SEATED_HELP[SEATED_HELP.rindex("(") + 1 : SEATED_HELP.rindex(")")]
    assert korean.split() == [*HELP[HELP.rindex("(") + 1 : -2].split()[:-1], "ㅈ", "ㅂ"]
    assert all(read(key).kind is not Kind.UNKNOWN for key in korean.split())
    # Each line the help of a run without seats has is there, or has its
    # counterpart, and the key for the windows is told of.
    assert len(SEATED_HELP.splitlines()) == len(HELP.splitlines()) + 4
    assert "w <창>" in SEATED_HELP
    assert "w <창>" not in HELP
    assert "w 창" not in LEGEND


@pytest.fixture
def walk(tmp_path: Path, layout: Layout) -> Walk:
    """A run of two sheets: three steps in two cases, then one more."""
    book = write_book(
        tmp_path / "plan_r1.xlsx",
        {
            "TS-01": [
                Line(1, "로그인한다", case="TS-01-01", name="주문 승인"),
                Line(2, "주문을 승인한다"),
                Line(1, "주문을 지운다", case="TS-01-02", name="주문 삭제"),
            ],
            "TS-02": [Line(1, "회원을 찾는다", case="TS-02-01", name="회원 조회")],
        },
    )
    return Walk(read_steps(book, layout))


def here(walk: Walk) -> tuple[str, str] | None:
    return (walk.step.case_id, walk.step.step) if walk.step else None


def test_a_verdict_moves_on_and_can_be_taken_back(walk: Walk) -> None:
    assert here(walk) == ("TS-01-01", "1")

    walk.judged()
    walk.judged()
    assert here(walk) == ("TS-01-02", "1")
    back = walk.back()

    assert back is not None
    assert (back.case_id, back.step) == here(walk) == ("TS-01-01", "2")
    assert walk.back() is not None
    # Nothing was given a verdict before the first step.
    assert walk.back() is None
    assert here(walk) == ("TS-01-01", "1")


def test_there_is_no_step_in_front_after_the_last(walk: Walk) -> None:
    for _ in range(6):
        walk.judged()

    assert walk.step is None
    assert walk.at == 4
    # The way back still leads to the step given a verdict last.
    assert walk.back() is not None
    assert here(walk) == ("TS-02-01", "1")


@pytest.mark.parametrize(
    ("where", "found"),
    [
        ("3", ("TS-01-02", "1")),
        ("TS-01-01 2", ("TS-01-01", "2")),
        ("ts-01-02", ("TS-01-02", "1")),
        # A sheet, which is where its first step is.
        ("TS-02", ("TS-02-01", "1")),
        ("TS-01 2", ("TS-01-01", "2")),
    ],
)
def test_goes_to_the_place_a_person_names(
    walk: Walk, where: str, found: tuple[str, str]
) -> None:
    assert walk.go(where)

    assert here(walk) == found


@pytest.mark.parametrize("where", ["", "0", "5", "TS-09", "TS-01-01 9", "주문"])
def test_stays_where_it_is_when_there_is_no_such_place(walk: Walk, where: str) -> None:
    walk.judged()

    assert not walk.go(where)

    assert here(walk) == ("TS-01-01", "2")


def test_lists_the_cases_with_the_number_to_go_to_each_by(walk: Walk) -> None:
    assert walk.cases() == [
        "   1  TS-01 · TS-01-01 주문 승인",
        "   3  TS-01 · TS-01-02 주문 삭제",
        "   4  TS-02 · TS-02-01 회원 조회",
    ]


def test_the_keyboard_hands_over_lines_without_making_anyone_wait(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("sys.stdin", io.StringIO("1\n2 저장이 안 됨\r\n\nq"))
    keyboard = Keyboard()
    typed: list[str] = []

    # Asking never waits: it is asked again until the lines have come.
    until = time.monotonic() + 5
    with pytest.raises(EOFError):
        while time.monotonic() < until:
            line = keyboard.line()
            if line is not None:
                typed.append(line)

    assert typed == ["1", "2 저장이 안 됨", "", "q"]
    # Gone stays gone.
    with pytest.raises(EOFError):
        keyboard.line()
