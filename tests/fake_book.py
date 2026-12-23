"""Made-up scenario workbooks, laid out the way a team's template lays them out.

A sheet a scenario: a few lines about the scenario, then a header row, then a
row a step. Beside the columns Runbot reads there is one for the data typed
in at a step, and the book has a sheet of accounts. Both hold SECRET, which
must never come out of a workbook.

The made-up settings also seat the workbook's people, for a recording that
gives each of them windows of their own.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from openpyxl import Workbook

# Stands for a password: in every step's typed-in column and on the accounts sheet.
SECRET = "pw-7391!"

# How these workbooks are laid out, as the settings file says it, without a
# word on who sits where.
BARE = r"""
sheets = '^TS-\d{2}$'
edition = '_r(\d+)$'
portal = '^\[(.+?)\]'
message_code = '\bM-\d{3}\b'
message_files = ['^ko\.json$', '^en\.json$']
scenario = ["시험 이름", "Test Name"]

[columns]
case_id = "Case No"
case_name = ["케이스", "Case"]
actor = ["담당", "Role"]
step = "No"
description = ["할 일", "Action"]
screen = ["화면", "Screen"]
expected = ["기대 결과", "Expected"]
"""
# Who sits where: two of the workbook's actors share windows that a registered
# account is signed in to, and one has windows where a person signs in.
SEATS = """
[people."접수"]
actors = ["담당자", "접수 담당자"]
accounts = ["clerk"]

[people."승인자"]
"""
# The whole of the settings. The example settings in the project folder say
# the same.
LAYOUT = BARE + SEATS

HEADERS = (
    "Case No",
    "케이스",
    "Case",
    "담당",
    "Role",
    "No",
    "할 일",
    "Action",
    "화면",
    "Screen",
    "Typed In",
    "기대 결과",
    "Expected",
    "OK",
    "메모",
)


@dataclass(frozen=True)
class Line:
    """One step, as a test writes it.

    The English beside each Korean text is made from it unless given. `case`
    and `name` go on the first step of a case only, as in a real workbook.
    """

    no: int | float | str
    action: str
    expected: str = ""
    case: str = ""
    name: str = ""
    role: str = "담당자"
    screen: str = "[창구] 접수 > 목록"
    action_en: str | None = None
    expected_en: str | None = None


# A row of a sheet: a step, or cells by their header for a row that is not one.
Row = Line | Mapping[str, object]


def english(text: str) -> str:
    """Return what stands in the English column beside a Korean text."""
    return f"{text} (EN)" if text else ""


def write_book(
    path: Path,
    sheets: Mapping[str, Sequence[Row]],
    *,
    header_row: int = 5,
    header_rows: Mapping[str, int] | None = None,
) -> Path:
    """Write a workbook with one sheet a scenario, and return its path.

    The header row of a sheet is at `header_row` unless `header_rows` puts
    that sheet's somewhere else.
    """
    book = Workbook()
    cover = book.active
    assert cover is not None
    cover.title = "표지"
    cover.append(["시험 시나리오 모음", SECRET])
    accounts = book.create_sheet("Accounts")
    accounts.append(["Case No", "No", "할 일", "Action"])
    accounts.append(["tester", 1, SECRET, SECRET])

    for title, rows in sheets.items():
        sheet = book.create_sheet(title)
        sheet.append(["시험 시나리오 (Test Scenario)"])
        sheet.append(["시험 이름", None, f"{title} 시나리오", None, "작성자", "홍길동"])
        sheet.append(["Test Name", None, f"Scenario {title}"])
        top = (header_rows or {}).get(title, header_row)
        for _ in range(top - 4):
            sheet.append([])
        sheet.append(list(HEADERS))
        # The template leaves a row empty under its header.
        sheet.append([])
        for row in rows:
            cells = _cells(row) if isinstance(row, Line) else row
            sheet.append([cells.get(header) for header in HEADERS])
    book.save(path)
    book.close()
    return path


def _cells(line: Line) -> dict[str, object]:
    action_en, expected_en = line.action_en, line.expected_en
    return {
        "Case No": line.case or None,
        "케이스": line.name or None,
        "Case": english(line.name) or None,
        "담당": line.role,
        "Role": english(line.role),
        "No": line.no,
        "할 일": line.action,
        "Action": english(line.action) if action_en is None else action_en,
        "화면": line.screen,
        "Screen": english(line.screen),
        "Typed In": f"tester / {SECRET}",
        "기대 결과": line.expected,
        "Expected": english(line.expected) if expected_en is None else expected_en,
    }
