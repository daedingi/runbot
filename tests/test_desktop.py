"""The desktop base, exercised against a small real Windows program."""

import uuid
from collections.abc import Callable, Iterator
from ctypes import COMError
from typing import TYPE_CHECKING, Any

import pytest

from runbot.desktop import describe, fill, find_form, find_window, read_table
from runbot.errors import RunbotError

if TYPE_CHECKING:
    from conftest import Program, StartProgram

SEEDED = [["김철수", "1500"], ["이영희", "2300"]]
NEW_ROWS = [{"이름": "홍길동", "금액": "9900"}, {"이름": "성춘향", "금액": "120"}]


def test_finds_a_window_by_part_of_its_title(program: Program) -> None:
    unique_part = program.title.split()[-1]

    assert find_window(unique_part).window_text() == program.title


def test_prefers_the_window_whose_title_matches_exactly(
    start_program: StartProgram,
) -> None:
    token = uuid.uuid4().hex[:8]
    start_program(f"{token} 사본")
    start_program(token)

    assert find_window(token).window_text() == token


def test_refuses_to_choose_between_windows_that_both_match(
    start_program: StartProgram,
) -> None:
    token = uuid.uuid4().hex[:8]
    start_program(f"{token} 가")
    start_program(f"{token} 나")

    with pytest.raises(RunbotError) as failure:
        find_window(token)

    assert f"{token} 가" in str(failure.value)
    assert f"{token} 나" in str(failure.value)


@pytest.mark.parametrize("title", ["", f"없는 창 {uuid.uuid4().hex}"])
def test_reports_a_window_it_cannot_identify(title: str) -> None:
    with pytest.raises(RunbotError):
        find_window(title)


def test_describe_shows_how_to_address_each_control(program: Program) -> None:
    lines = describe(find_window(program.title))

    name_box = next(line for line in lines if "Edit" in line and "이름" in line)
    assert "101" in name_box
    assert name_box.startswith("  ")
    assert not lines[0].startswith(" ")


def test_reads_a_table_with_its_header(program: Program) -> None:
    assert read_table(find_window(program.title)) == [["이름", "금액"], *SEEDED]


def test_asks_which_table_when_a_window_has_several(
    start_program: StartProgram,
) -> None:
    window = find_window(start_program(extras=True).title)

    with pytest.raises(RunbotError) as failure:
        read_table(window)

    assert "104" in str(failure.value)
    assert "105" in str(failure.value)


def test_reads_the_table_that_was_asked_for(start_program: StartProgram) -> None:
    window = find_window(start_program(extras=True).title)

    assert read_table(window, "105") == [["코드"], ["A1"], ["B2"]]


def test_names_a_kind_of_table_it_cannot_read_yet(
    start_program: StartProgram,
) -> None:
    window = find_window(start_program(extras=True).title)

    with pytest.raises(RunbotError) as failure:
        read_table(window, "106")

    assert "ListBox" in str(failure.value)


def test_fill_enters_every_row_in_order(program: Program) -> None:
    form = find_form(find_window(program.title), ["이름", "금액"], "추가")

    assert fill(form, NEW_ROWS) == 2

    assert program.rows() == [*SEEDED, ["홍길동", "9900"], ["성춘향", "120"]]


def test_fill_can_address_controls_by_id(program: Program) -> None:
    form = find_form(find_window(program.title), ["101", "102"], "111")

    fill(form, [{"101": "홍길동", "102": "9900"}])

    assert program.rows() == [*SEEDED, ["홍길동", "9900"]]


@pytest.mark.parametrize(
    ("fields", "button"),
    [(["이름", "없는칸"], "추가"), (["이름", "비고"], "추가"), (["이름"], "없는 버튼")],
    ids=["missing field", "disabled field", "missing button"],
)
def test_rejects_a_form_it_could_not_fill(
    program: Program, fields: list[str], button: str
) -> None:
    with pytest.raises(RunbotError):
        find_form(find_window(program.title), fields, button)


def test_fill_stops_when_the_program_changes_what_was_entered(
    program: Program,
) -> None:
    form = find_form(find_window(program.title), ["이름", "금액"], "추가")
    rows = [{"이름": "홍길동", "금액": "9900"}, {"이름": "성춘향", "금액": "1,000원"}]

    with pytest.raises(RunbotError) as failure:
        fill(form, rows)

    assert "2번째" in str(failure.value)
    assert program.rows() == [*SEEDED, ["홍길동", "9900"]]


def test_fill_stops_when_the_program_does_not_take_the_row(program: Program) -> None:
    form = find_form(find_window(program.title), ["이름", "금액"], "검사")

    with pytest.raises(RunbotError) as failure:
        fill(form, NEW_ROWS, timeout=0.3)

    assert "1번째" in str(failure.value)
    assert program.rows() == SEEDED


def test_fill_says_how_far_it_got_when_the_program_goes_away(
    program: Program,
) -> None:
    form = find_form(find_window(program.title), ["이름", "금액"], "추가")

    def rows() -> Iterator[dict[str, str]]:
        yield NEW_ROWS[0]
        program.close()
        yield NEW_ROWS[1]

    with pytest.raises(RunbotError) as failure:
        fill(form, rows())

    assert "2번째" in str(failure.value)
    assert program.rows() == [*SEEDED, ["홍길동", "9900"]]


def test_fill_refuses_a_row_with_nothing_in_it(program: Program) -> None:
    form = find_form(find_window(program.title), ["이름", "금액"], "추가")

    with pytest.raises(RunbotError):
        fill(form, [{"이름": "", "금액": ""}])

    assert program.rows() == SEEDED


OPERATIONS: list[Callable[[Any], object]] = [
    describe,
    read_table,
    lambda window: find_form(window, ["이름"], "추가"),
]


def test_says_the_same_thing_whenever_a_window_shows_nothing(program: Program) -> None:
    # A closed program leaves an empty shell behind rather than an error, and so
    # does a window that refuses to be read. Blaming a missing table would mislead.
    window = find_window(program.title)
    program.close()
    explanations = set()

    for operation in OPERATIONS:
        with pytest.raises(RunbotError) as failure:
            operation(window)
        explanations.add(str(failure.value))

    assert len(explanations) == 1


class RefusingWindow:
    """A window whose program refuses every request, as one run as administrator can."""

    def children(self) -> list[object]:
        raise COMError(
            -2147024891, "액세스가 거부되었습니다.", (None, None, None, 0, None)
        )

    descendants = children
    element_info = property(children)


@pytest.mark.parametrize("operation", OPERATIONS, ids=["describe", "read", "form"])
def test_names_the_refusal_when_a_program_will_not_be_read(
    operation: Callable[[Any], object],
) -> None:
    with pytest.raises(RunbotError) as failure:
        operation(RefusingWindow())

    assert "COMError" in str(failure.value)
