"""Scenario workbooks read into steps, from made-up workbooks (see fake_book.py)."""

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fake_book import BARE, HEADERS, LAYOUT, SECRET, Line, Row, write_book
from openpyxl import load_workbook
from openpyxl.worksheet._read_only import ReadOnlyWorksheet

from runbot.errors import RunbotError
from runbot.scenario import (
    Layout,
    SeatSettings,
    Words,
    edition_of,
    read_layout,
    read_steps,
    settings_file,
)

SIGN_IN = Line(1, "로그인한다", "첫 화면이 보인다", case="TS-02-01", name="로그인")


def test_reads_every_step_with_its_case_and_its_scenario(
    tmp_path: Path, layout: Layout
) -> None:
    listed = Line(
        1, "접수 목록을 연다", "목록이 보인다", case="TS-01-01", name="접수 조회"
    )
    found = Line(2, "[조회]를 누른다", "「조회했습니다.(M-101)」가 보인다")
    opened = Line(
        1,
        "접수 건을 연다",
        "상세가 보인다",
        case="TS-01-02",
        name="접수 상세",
        role="검토자",
        screen="[심사] 접수 > 상세",
    )
    book = write_book(
        tmp_path / "plan_r7.xlsx",
        {"TS-01": [listed, found, opened], "TS-02": [SIGN_IN]},
    )

    steps = read_steps(book, layout)

    assert [(step.sheet, step.case_id, step.step, step.row) for step in steps] == [
        ("TS-01", "TS-01-01", "1", 7),
        ("TS-01", "TS-01-01", "2", 8),
        ("TS-01", "TS-01-02", "1", 9),
        ("TS-02", "TS-02-01", "1", 7),
    ]
    second = steps[1]
    assert second.edition == "7"
    assert second.scenario == Words("TS-01 시나리오", "Scenario TS-01")
    # The case is named on its first step only; the steps under it share it.
    assert second.case_name == Words("접수 조회", "접수 조회 (EN)")
    assert second.actor == Words("담당자", "담당자 (EN)")
    assert second.description == Words("[조회]를 누른다", "[조회]를 누른다 (EN)")
    assert second.screen == Words("[창구] 접수 > 목록", "[창구] 접수 > 목록 (EN)")
    assert second.expected == Words(
        "「조회했습니다.(M-101)」가 보인다", "「조회했습니다.(M-101)」가 보인다 (EN)"
    )
    assert second.portal == "창구"
    assert second.codes == ("M-101",)
    assert (steps[0].codes, steps[2].portal) == ((), "심사")
    assert steps[2].case_name == Words("접수 상세", "접수 상세 (EN)")
    assert steps[2].actor.first == "검토자"


def test_finds_the_header_row_wherever_a_sheet_has_it(
    tmp_path: Path, layout: Layout
) -> None:
    first = Line(1, "접수 목록을 연다", case="TS-01-01")
    book = write_book(
        tmp_path / "plan.xlsx",
        {"TS-01": [first], "TS-02": [SIGN_IN]},
        header_rows={"TS-01": 4, "TS-02": 23},
    )

    steps = read_steps(book, layout)

    assert [(step.sheet, step.row) for step in steps] == [("TS-01", 6), ("TS-02", 25)]


def test_what_the_layout_does_not_name_never_comes_out(
    tmp_path: Path, layout: Layout
) -> None:
    book = write_book(tmp_path / "plan.xlsx", {"TS-02": [SIGN_IN]})
    # It really is in the workbook: beside the step, and on a sheet of its own.
    inside = load_workbook(book)
    assert SECRET in str(inside["TS-02"].cell(7, HEADERS.index("Typed In") + 1).value)
    assert inside["Accounts"].cell(2, 3).value == SECRET
    inside.close()

    steps = read_steps(book, layout)

    assert len(steps) == 1
    assert SECRET not in repr(steps)


def test_asks_a_sheet_only_for_the_columns_the_layout_names(
    tmp_path: Path, layout: Layout, monkeypatch: pytest.MonkeyPatch
) -> None:
    book = write_book(tmp_path / "plan.xlsx", {"TS-02": [SIGN_IN]})
    # Each time a sheet is read: its name, then the first and last row and column.
    asked: list[tuple[object, ...]] = []
    read_rows = ReadOnlyWorksheet.iter_rows

    def watched(sheet: ReadOnlyWorksheet, **bounds: Any) -> Iterator[Any]:
        where = (
            bounds.get(key) for key in ("min_row", "max_row", "min_col", "max_col")
        )
        asked.append((sheet.title, *where))
        return read_rows(sheet, **bounds)

    monkeypatch.setattr(ReadOnlyWorksheet, "iter_rows", watched)

    read_steps(book, layout)

    typed_in, verdict = HEADERS.index("Typed In") + 1, HEADERS.index("OK") + 1
    assert asked == [
        # Down to the header row, to find it; the steps start under it.
        ("TS-02", 1, 50, None, None),
        ("TS-02", 6, None, 1, typed_in - 1),
        ("TS-02", 6, None, typed_in + 1, verdict - 1),
    ]


def test_a_row_is_a_step_only_with_a_number_and_something_to_do(
    tmp_path: Path, layout: Layout
) -> None:
    rows: list[Row] = [
        Line(1, "접수 목록을 연다", case="TS-01-01", name="접수 조회"),
        {"메모": "여기까지 준비 단계"},
        {"No": 9, "기대 결과": "할 일이 없는 줄"},
        {"할 일": "번호가 없는 줄", "Action": "No number"},
        Line(2, "[조회]를 누른다"),
    ]
    book = write_book(tmp_path / "plan.xlsx", {"TS-01": rows})

    steps = read_steps(book, layout)

    assert [(step.case_id, step.step, step.row) for step in steps] == [
        ("TS-01-01", "1", 7),
        ("TS-01-01", "2", 11),
    ]


def test_reads_a_cell_as_one_line_of_text(tmp_path: Path, layout: Layout) -> None:
    rows = [
        {
            "Case No": " TS-01-01 ",
            "No": 3.0,
            "할 일": "목록을  연다\n그리고 [조회]를 누른다",
            "기대 결과": 12,
        }
    ]
    book = write_book(tmp_path / "plan.xlsx", {"TS-01": rows})

    (step,) = read_steps(book, layout)

    assert (step.case_id, step.step) == ("TS-01-01", "3")
    assert step.description == Words("목록을 연다 그리고 [조회]를 누른다", "")
    assert step.expected.first == "12"


@pytest.mark.parametrize(
    ("file", "edition"),
    [("plan_r12.xlsx", "12"), ("plan_draft.xlsx", "plan_draft")],
    ids=["named in the file name", "not named"],
)
def test_names_the_edition_after_the_file(
    tmp_path: Path, layout: Layout, file: str, edition: str
) -> None:
    book = write_book(tmp_path / file, {"TS-02": [SIGN_IN]})

    assert edition_of(book, layout) == edition
    assert read_steps(book, layout)[0].edition == edition


def test_reads_a_workbook_kept_in_one_language(
    tmp_path: Path, scenario_file: Path
) -> None:
    scenario_file.write_text(
        """
        sheets = '^TS-'
        [columns]
        case_id = "Case No"
        step = "No"
        description = "할 일"
        expected = ["기대 결과"]
        """,
        encoding="utf-8",
    )
    book = write_book(tmp_path / "plan_r3.xlsx", {"TS-02": [SIGN_IN]})

    (step,) = read_steps(book, read_layout())

    assert step.description == Words("로그인한다", "")
    assert step.expected == Words("첫 화면이 보인다", "")
    # What the settings leave out stays empty, and the file names the edition.
    assert (step.actor, step.screen, step.scenario) == (Words(), Words(), Words())
    assert (step.portal, step.codes, step.edition) == ("", (), "plan_r3")


def test_reports_a_workbook_that_is_not_there(tmp_path: Path, layout: Layout) -> None:
    with pytest.raises(RunbotError) as failure:
        read_steps(tmp_path / "없는 파일.xlsx", layout)

    assert "없는 파일.xlsx" in str(failure.value)


@pytest.mark.parametrize("name", ["plan.xlsx", "plan.txt"])
def test_reports_a_file_that_is_not_a_workbook(
    tmp_path: Path, layout: Layout, name: str
) -> None:
    path = tmp_path / name
    path.write_text("Case No,No,할 일\n", encoding="utf-8")

    with pytest.raises(RunbotError) as failure:
        read_steps(path, layout)

    assert name in str(failure.value)


def test_reports_a_workbook_without_a_scenario_sheet(
    tmp_path: Path, layout: Layout
) -> None:
    book = write_book(tmp_path / "plan.xlsx", {"Notes": [SIGN_IN]})

    with pytest.raises(RunbotError) as failure:
        read_steps(book, layout)

    assert "sheets" in str(failure.value)


def test_reports_a_workbook_without_a_step(tmp_path: Path, layout: Layout) -> None:
    book = write_book(tmp_path / "plan.xlsx", {"TS-01": [{"메모": "아직 비어 있음"}]})

    with pytest.raises(RunbotError):
        read_steps(book, layout)


def test_names_the_sheet_and_the_column_a_header_row_lacks(
    tmp_path: Path, scenario_file: Path
) -> None:
    renamed = LAYOUT.replace('actor = ["담당", "Role"]', 'actor = ["담당", "Owner"]')
    scenario_file.write_text(renamed, encoding="utf-8")
    book = write_book(tmp_path / "plan.xlsx", {"TS-02": [SIGN_IN]})

    with pytest.raises(RunbotError) as failure:
        read_steps(book, read_layout())

    assert "'TS-02' 시트" in str(failure.value)
    assert "Owner 칸" in str(failure.value)


def test_names_the_sheet_that_has_no_header_row(
    tmp_path: Path, scenario_file: Path
) -> None:
    scenario_file.write_text(LAYOUT.replace('step = "No"', 'step = "순번"'), "utf-8")
    book = write_book(tmp_path / "plan.xlsx", {"TS-02": [SIGN_IN]})

    with pytest.raises(RunbotError) as failure:
        read_steps(book, read_layout())

    assert "'TS-02' 시트" in str(failure.value)
    assert "순번" in str(failure.value)


def test_says_where_the_layout_file_belongs_when_there_is_none(
    scenario_file: Path,
) -> None:
    with pytest.raises(RunbotError) as failure:
        read_layout()

    assert str(scenario_file) in str(failure.value)
    assert "scenario.example.toml" in str(failure.value)


def test_layout_file_is_in_the_project_folder_unless_moved(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("RUNBOT_SCENARIO")

    assert settings_file() == Path(__file__).parents[1] / "scenario.toml"


def test_the_example_layout_is_the_one_the_made_up_workbooks_have(
    tmp_path: Path, layout: Layout, monkeypatch: pytest.MonkeyPatch
) -> None:
    example = Path(__file__).parents[1] / "scenario.example.toml"
    monkeypatch.setenv("RUNBOT_SCENARIO", str(example))
    book = write_book(tmp_path / "plan_r2.xlsx", {"TS-02": [SIGN_IN]})

    assert read_layout() == layout
    assert read_steps(book, read_layout()) == read_steps(book, layout)


def test_takes_one_message_file_pattern_or_one_a_language(
    scenario_file: Path, layout: Layout
) -> None:
    assert [named.pattern for named in layout.message_files] == [
        r"^ko\.json$",
        r"^en\.json$",
    ]

    written = "message_files = ['^ko\\.json$', '^en\\.json$']"
    assert written in LAYOUT
    scenario_file.write_text(
        LAYOUT.replace(written, "message_files = 'words'"), encoding="utf-8"
    )
    assert [named.pattern for named in read_layout().message_files] == ["words"]

    scenario_file.write_text(LAYOUT.replace(written, ""), encoding="utf-8")
    assert read_layout().message_files == ()


@pytest.mark.parametrize(
    ("written", "instead", "named"),
    [
        ("sheets = '^TS-\\d{2}$'", "sheets = '['", "sheets"),
        ("sheets = '^TS-\\d{2}$'", "", "sheets"),
        ("edition = ", "editon = ", "editon"),
        ("message_code = '\\bM-\\d{3}\\b'", "message_code = 7", "message_code"),
        ("message_files = [", "message_files = 7 #[", "message_files"),
        ("message_files = [", "message_files = ['a', 'b', 'c'] #[", "message_files"),
        ("message_files = [", "message_files = ['['] #[", "message_files"),
        ('step = "No"', "", "step"),
        ('step = "No"', 'stp = "No"', "stp"),
        ('case_id = "Case No"', 'case_id = ""', "case_id"),
        ('description = ["할 일", "Action"]', "", "description"),
        ('actor = ["담당", "Role"]', 'actor = ["a", "b", "c"]', "actor"),
        ('screen = ["화면", "Screen"]', "screen = [1, 2]", "screen"),
        ("[columns]", "[column]", "column"),
    ],
    ids=[
        "bad pattern",
        "no sheets",
        "unknown setting",
        "not a pattern",
        "files that are not patterns",
        "too many file patterns",
        "bad file pattern",
        "no step column",
        "unknown column",
        "empty name",
        "no description",
        "too many names",
        "names that are not text",
        "no columns",
    ],
)
def test_names_a_setting_it_cannot_use(
    scenario_file: Path, written: str, instead: str, named: str
) -> None:
    assert written in LAYOUT
    scenario_file.write_text(LAYOUT.replace(written, instead), encoding="utf-8")

    with pytest.raises(RunbotError) as failure:
        read_layout()

    assert named in str(failure.value)


def test_reads_who_sits_where(scenario_file: Path, layout: Layout) -> None:
    assert layout.seats == (
        SeatSettings("접수", ("담당자", "접수 담당자"), ("clerk",)),
        # A seat that lists nobody is the seat of the actor it is named after.
        SeatSettings("승인자", ("승인자",)),
    )

    scenario_file.write_text(
        BARE
        + '[people." 접수  창구 "]\nactors = ["담당자", " 접수  담당자", "담당자"]\n',
        encoding="utf-8",
    )
    assert read_layout().seats == (
        SeatSettings("접수 창구", ("담당자", "접수 담당자")),
    )

    scenario_file.write_text(
        BARE + '[people."감사자"]\nstart_site = " app "\n', encoding="utf-8"
    )
    assert read_layout().seats == (
        SeatSettings("감사자", ("감사자",), start_site="app"),
    )

    scenario_file.write_text(BARE, encoding="utf-8")
    assert read_layout().seats == ()


@pytest.mark.parametrize(
    ("seats", "named"),
    [
        (
            '[people."가"]\nactors = ["담당자"]\n[people."나"]\nactors = ["담당자"]',
            "담당자",
        ),
        ('[people."담당자"]\n[people."접수"]\nactors = ["담당자"]', "'담당자'"),
        (
            '[people."가"]\naccounts = ["clerk"]\n[people."나"]\naccounts = ["clerk"]',
            "clerk",
        ),
        ('[people."접수"]\nactors = "담당자"', "actors"),
        ('[people."접수"]\naccounts = [""]', "accounts"),
        ('[people."접수"]\nsite = "app"', "site"),
        ('[people."접수"]\nstart_site = " "', "start_site"),
        ('[people."접수"]\nstart_site = ["app"]', "start_site"),
        ('[people]\n"접수" = "clerk"', "people.접수"),
        ('[people." "]', "창 이름"),
        ('[people."접수"]\n[people."접수 "]', "창 이름"),
    ],
    ids=[
        "an actor at two seats",
        "an actor at a seat named after them and at another",
        "an account at two seats",
        "actors that are not a list",
        "an account without a name",
        "unknown setting",
        "a start site without a name",
        "a start site that is a list",
        "a seat that is not a table",
        "a seat without a name",
        "two seats of one name",
    ],
)
def test_names_what_is_wrong_with_the_seats(
    scenario_file: Path, seats: str, named: str
) -> None:
    scenario_file.write_text(f"{BARE}\n{seats}\n", encoding="utf-8")

    with pytest.raises(RunbotError) as failure:
        read_layout()

    assert named in str(failure.value)


def test_seats_have_to_be_a_table_each(scenario_file: Path) -> None:
    scenario_file.write_text(
        BARE.replace("[columns]", "people = 3\n[columns]"), encoding="utf-8"
    )

    with pytest.raises(RunbotError) as failure:
        read_layout()

    assert "people" in str(failure.value)
