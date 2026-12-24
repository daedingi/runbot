"""Scenario workbooks, read into one table of steps.

A scenario workbook gives each scenario a sheet. Under a header row, every
row of a sheet is one step of a case: who does what on which screen and what
should come of it, often in two languages side by side. How the sheets and
the columns are named is each team's own affair, so a settings file says it.

Only the sheets and the columns named there are asked for. A workbook also
holds what has no place in a table that gets handed around, such as the data
typed in at a step and the accounts to test with.
"""

import os
import re
import tomllib
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, NamedTuple
from xml.etree.ElementTree import ParseError
from zipfile import BadZipFile

from runbot.errors import RunbotError

if TYPE_CHECKING:
    from openpyxl.worksheet._read_only import ReadOnlyWorksheet

_SETTINGS = (
    "sheets",
    "edition",
    "portal",
    "message_code",
    "message_files",
    "scenario",
    "columns",
    "people",
)
_COLUMNS = (
    "case_id",
    "case_name",
    "actor",
    "step",
    "description",
    "screen",
    "expected",
)
_SEAT = ("actors", "accounts", "start_site")
# A header row sits under a few lines about the scenario, never far down.
_HEADER_WITHIN = 50


class Words(NamedTuple):
    """The same text in each language a workbook is written in.

    A workbook in one language leaves `second` empty.
    """

    first: str = ""
    second: str = ""


# What stands for a column, or a label, that a workbook does not have.
_NONE = Words()


@dataclass(frozen=True)
class SeatSettings:
    """A seat, as the settings give it: the windows one of a scenario's people has.

    A recording can give each of the people a scenario is gone through as
    windows with a sign-in of their own (see seats.py).
    """

    name: str
    # The workbook's actors who work at it.
    actors: tuple[str, ...]
    # The registered accounts Runbot signs in with at it. None: a person signs in.
    accounts: tuple[str, ...] = ()
    # The site its windows open at when a person signs in, whatever its steps say.
    start_site: str = ""


@dataclass(frozen=True)
class Layout:
    """How a team lays out its scenario workbooks."""

    # Which sheets hold a scenario. No other sheet is read.
    sheets: re.Pattern[str]
    # The columns to read, each by its header as the header row spells it.
    case_id: str
    step: str
    description: Words
    case_name: Words = _NONE
    actor: Words = _NONE
    screen: Words = _NONE
    expected: Words = _NONE
    # The label, above the table, of the line that names the scenario.
    scenario: Words = _NONE
    # Where a file's name says which edition it is.
    edition: re.Pattern[str] | None = None
    # Where a screen says which portal it belongs to.
    portal: re.Pattern[str] | None = None
    # What a message code looks like.
    message_code: re.Pattern[str] | None = None
    # Which of an app's label files hold its messages, by file name: one
    # pattern a language, in the order a pair of columns gives the languages.
    message_files: tuple[re.Pattern[str], ...] = ()
    # Which of a workbook's actors share windows, and who signs in there.
    seats: tuple[SeatSettings, ...] = ()


@dataclass(frozen=True)
class Step:
    """One step of a case, as a row of a scenario sheet gives it."""

    edition: str
    # A scenario's sheet is named after the scenario.
    sheet: str
    # The row of the sheet the step is on, for finding it again.
    row: int
    scenario: Words
    case_id: str
    case_name: Words
    step: str
    actor: Words
    portal: str
    description: Words
    screen: Words
    expected: Words
    # The message codes the expected result names.
    codes: tuple[str, ...]


def settings_file() -> Path:
    """Return the file that describes the layout.

    It spells out a team's own sheet and column names, so it sits in the
    project folder but is kept out of Git. `RUNBOT_SCENARIO` points somewhere
    else.
    """
    chosen = os.environ.get("RUNBOT_SCENARIO")
    return Path(chosen) if chosen else Path(__file__).parents[2] / "scenario.toml"


def read_layout() -> Layout:
    """Return the layout the settings file describes."""
    path = settings_file()
    try:
        with path.open("rb") as file:
            values = tomllib.load(file)
    except FileNotFoundError:
        raise RunbotError(
            f"시나리오 양식 파일이 없습니다: {path}. "
            "scenario.example.toml을 복사해 만드세요."
        ) from None
    except (OSError, ValueError) as error:
        raise RunbotError(f"{path}: 읽을 수 없습니다. {error}") from error

    where = str(path)
    _only_known(where, values, _SETTINGS)
    columns = values.get("columns")
    if not isinstance(columns, dict):
        raise RunbotError(f"{where}: 칸 이름을 적는 [columns] 표가 없습니다.")
    inside = f"{where}의 columns"
    _only_known(inside, columns, _COLUMNS)
    sheets = _pattern(where, values, "sheets")
    if sheets is None:
        raise RunbotError(f"{where}: sheets가 없습니다.")
    return Layout(
        sheets=sheets,
        case_id=_name(inside, columns, "case_id"),
        step=_name(inside, columns, "step"),
        description=_names(inside, columns, "description", needed=True),
        case_name=_names(inside, columns, "case_name"),
        actor=_names(inside, columns, "actor"),
        screen=_names(inside, columns, "screen"),
        expected=_names(inside, columns, "expected"),
        scenario=_names(where, values, "scenario"),
        edition=_pattern(where, values, "edition"),
        portal=_pattern(where, values, "portal"),
        message_code=_pattern(where, values, "message_code"),
        message_files=_patterns(where, values, "message_files"),
        seats=_seats(where, values),
    )


def edition_of(path: Path, layout: Layout) -> str:
    """Return which edition a workbook is, as its file name says.

    A name the layout's pattern does not fit stands for itself.
    """
    if layout.edition:
        found = layout.edition.search(path.stem)
        if found and _caught(found):
            return _caught(found)
    return path.stem


def read_steps(path: Path, layout: Layout) -> list[Step]:
    """Return every step in the workbook at `path`, in the order its sheets give them.

    Of the workbook, only the sheets the layout names are read, and of those
    only the columns it names. Nothing is written.
    """
    # Imported here so that commands which never read a workbook start fast.
    from openpyxl import load_workbook
    from openpyxl.utils.exceptions import InvalidFileException

    if not path.is_file():
        raise RunbotError(f"{path}: 엑셀 파일이 없습니다.")
    broken = (ValueError, KeyError, BadZipFile, InvalidFileException, ParseError)
    try:
        book = load_workbook(path, read_only=True, data_only=True)
    except OSError as error:
        raise RunbotError(
            f"{path}: 열 수 없습니다. 다른 프로그램이 잠가 두었는지 확인하세요."
        ) from error
    except broken as error:
        raise RunbotError(
            f"{path}: 엑셀 파일(.xlsx)이 아니거나 깨져 있습니다."
        ) from error

    edition = edition_of(path, layout)
    steps: list[Step] = []
    try:
        sheets = [
            sheet for sheet in book.worksheets if layout.sheets.search(sheet.title)
        ]
        if not sheets:
            raise RunbotError(
                f"{path}: 시나리오 시트가 없습니다. 양식 설정({settings_file()})의 "
                "sheets에 맞는 시트 이름이 없습니다."
            )
        for sheet in sheets:
            where = f"{path}의 '{sheet.title}' 시트"
            steps += _steps_of(sheet, layout, edition, where)
    except (OSError, *broken) as error:
        raise RunbotError(
            f"{path}: 읽다가 멈췄습니다. 파일이 깨져 있습니다."
        ) from error
    finally:
        book.close()
    if not steps:
        raise RunbotError(f"{path}: 시나리오 시트에 단계가 없습니다.")
    return steps


def _steps_of(
    sheet: ReadOnlyWorksheet, layout: Layout, edition: str, where: str
) -> Iterator[Step]:
    # A file can understate how far a sheet reaches; this reads to its real end.
    sheet.reset_dimensions()
    top, columns, scenario = _table_top(sheet, layout, where)
    # One reading for each stretch of wanted columns: a column between two of
    # them, such as the data typed in at a step, is never part of what comes back.
    stretches = _stretches(sorted(set(columns.values())))
    readings = [
        sheet.iter_rows(min_row=top + 1, min_col=first, max_col=last, values_only=True)
        for first, last in stretches
    ]
    # Where each header's cell is in what a row's readings give back.
    spots = {
        name: (at, column - first)
        for name, column in columns.items()
        for at, (first, last) in enumerate(stretches)
        if first <= column <= last
    }
    case_id, case_name = "", Words()
    for row, pieces in enumerate(zip(*readings, strict=False), start=top + 1):
        # A column the layout does not name reads as empty.
        said = {"": ""} | {
            name: _text(pieces[at][offset]) for name, (at, offset) in spots.items()
        }
        step = said[layout.step]
        description = Words(*(said[name] for name in layout.description))
        if not step or not any(description):
            # A note between the steps, or the blank rows under the table.
            continue
        # A case's number and name stand on its first step only.
        named = Words(*(said[name] for name in layout.case_name))
        if said[layout.case_id] and said[layout.case_id] != case_id:
            case_id, case_name = said[layout.case_id], named
        elif any(named):
            case_name = named
        screen = Words(*(said[name] for name in layout.screen))
        expected = Words(*(said[name] for name in layout.expected))
        yield Step(
            edition=edition,
            sheet=sheet.title,
            row=row,
            scenario=scenario,
            case_id=case_id,
            case_name=case_name,
            step=step,
            actor=Words(*(said[name] for name in layout.actor)),
            portal=_portal(layout, screen),
            description=description,
            screen=screen,
            expected=expected,
            codes=_codes(layout, expected),
        )


def _table_top(
    sheet: ReadOnlyWorksheet, layout: Layout, where: str
) -> tuple[int, dict[str, int], Words]:
    """Find the header row of a sheet by what it says, not by where it is.

    Returns its row number, the column each header the layout names is in,
    and the scenario's name, read off the lines above on the way down.
    """
    wanted = [
        name
        for name in (
            layout.case_id,
            layout.step,
            *layout.case_name,
            *layout.actor,
            *layout.description,
            *layout.screen,
            *layout.expected,
        )
        if name
    ]
    named: dict[str, str] = {}
    rows = sheet.iter_rows(min_row=1, max_row=_HEADER_WITHIN, values_only=True)
    for number, row in enumerate(rows, start=1):
        cells = [_text(value) for value in row]
        if layout.case_id in cells and layout.step in cells:
            missing = [name for name in wanted if name not in cells]
            if missing:
                raise RunbotError(
                    f"{where}: 머리 줄({number}행)에 {', '.join(missing)} 칸이 "
                    f"없습니다. 양식 설정({settings_file()})의 칸 이름을 확인하세요."
                )
            columns = {name: cells.index(name) + 1 for name in wanted}
            scenario = Words(*(named.get(label, "") for label in layout.scenario))
            return number, columns, scenario
        for at, cell in enumerate(cells):
            if cell and cell in layout.scenario and cell not in named:
                # The name stands to the right of its label.
                named[cell] = next((text for text in cells[at + 1 :] if text), "")
    raise RunbotError(
        f"{where}: 머리 줄을 찾지 못했습니다. 첫 {_HEADER_WITHIN}행 안에 "
        f"'{layout.case_id}' 칸과 '{layout.step}' 칸이 함께 있는 줄이 없습니다."
    )


def _stretches(columns: list[int]) -> list[tuple[int, int]]:
    """Group sorted column numbers into unbroken stretches, each (first, last)."""
    stretches: list[tuple[int, int]] = []
    for column in columns:
        if stretches and column == stretches[-1][1] + 1:
            stretches[-1] = (stretches[-1][0], column)
        else:
            stretches.append((column, column))
    return stretches


def _text(value: object) -> str:
    """Return what a cell says, on one line."""
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        # A whole number can come back from a cell as 3.0.
        return str(int(value))
    return " ".join(str(value).split())


def _portal(layout: Layout, screen: Words) -> str:
    if layout.portal:
        for text in screen:
            found = layout.portal.search(text)
            if found:
                return _caught(found)
    return ""


def _codes(layout: Layout, expected: Words) -> tuple[str, ...]:
    if layout.message_code is None:
        return ()
    found = (
        match.group()
        for text in expected
        for match in layout.message_code.finditer(text)
    )
    # Each code once, in the order the text names them.
    return tuple(dict.fromkeys(found))


def _caught(found: re.Match[str]) -> str:
    """Return the part a pattern picks out: its first group, or all it matched."""
    picked: str | None = found.group(1) if found.re.groups else found.group()
    return picked or ""


def _only_known(
    where: str, values: Mapping[str, Any], allowed: tuple[str, ...]
) -> None:
    unknown = sorted(set(values) - set(allowed))
    if unknown:
        raise RunbotError(
            f"{where}: 모르는 항목 {', '.join(unknown)}. "
            f"쓸 수 있는 항목: {', '.join(allowed)}"
        )


def _pattern(where: str, values: Mapping[str, Any], key: str) -> re.Pattern[str] | None:
    value = values.get(key)
    if value is None:
        return None
    if not (isinstance(value, str) and value):
        raise RunbotError(f"{where}: {key}은 비어 있지 않은 글자여야 합니다.")
    try:
        return re.compile(value)
    except re.error as error:
        raise RunbotError(f"{where}: {key}이 정규식이 아닙니다. {error}") from error


def _patterns(
    where: str, values: Mapping[str, Any], key: str
) -> tuple[re.Pattern[str], ...]:
    """Read one pattern, or one pattern a language."""
    value = values.get(key)
    if value is None:
        return ()
    listed = [value] if isinstance(value, str) else value
    if (
        not isinstance(listed, list)
        or not 1 <= len(listed) <= 2
        or not all(isinstance(shape, str) and shape for shape in listed)
    ):
        raise RunbotError(
            f"{where}: {key}은 정규식 하나이거나, "
            "언어마다 하나씩 적은 정규식 둘의 목록이어야 합니다."
        )
    try:
        return tuple(re.compile(shape) for shape in listed)
    except re.error as error:
        raise RunbotError(f"{where}: {key}이 정규식이 아닙니다. {error}") from error


def _seats(where: str, values: Mapping[str, Any]) -> tuple[SeatSettings, ...]:
    """Read who sits where: a table a seat, named after the seat."""
    tables = values.get("people", {})
    if not isinstance(tables, dict):
        raise RunbotError(
            f'{where}: people은 창마다 표([people."<창 이름>"])로 적어야 합니다.'
        )
    seats: dict[str, SeatSettings] = {}
    # Which seat each actor and each account has been given to so far.
    sitting: dict[str, str] = {}
    signing: dict[str, str] = {}
    for written, table in tables.items():
        name = _text(written)
        inside = f"{where}의 people.{name}"
        if not name or name in seats:
            raise RunbotError(f"{inside}: 창 이름은 비어 있지 않고 서로 달라야 합니다.")
        if not isinstance(table, dict):
            raise RunbotError(f"{inside}: 표로 적어야 합니다.")
        _only_known(inside, table, _SEAT)
        # A seat that names no actor is the seat of the actor it is named after.
        actors = _listed(inside, table, "actors") or (name,)
        aliases = _listed(inside, table, "accounts")
        for kind, given, taken in (
            ("사람", actors, sitting),
            ("계정", aliases, signing),
        ):
            for one in given:
                if one in taken:
                    raise RunbotError(
                        f"{inside}: {kind} '{one}'은 창 '{taken[one]}'에도 적혀 "
                        f"있습니다. {kind} 하나는 한 창에만 적을 수 있습니다."
                    )
                taken[one] = name
        start_site = table.get("start_site", "")
        if not isinstance(start_site, str) or (
            "start_site" in table and not start_site.strip()
        ):
            raise RunbotError(
                f"{inside}: start_site는 비어 있지 않은 사이트 이름 하나여야 합니다."
            )
        seats[name] = SeatSettings(name, actors, aliases, _text(start_site))
    return tuple(seats.values())


def _listed(where: str, values: Mapping[str, Any], key: str) -> tuple[str, ...]:
    """Read a list of names, each once and on one line."""
    value = values.get(key, [])
    if not isinstance(value, list) or not all(
        isinstance(name, str) and name.strip() for name in value
    ):
        raise RunbotError(f"{where}: {key}은 비어 있지 않은 이름의 목록이어야 합니다.")
    return tuple(dict.fromkeys(_text(name) for name in value))


def _name(where: str, values: Mapping[str, Any], key: str) -> str:
    value = values.get(key)
    if value is None:
        raise RunbotError(f"{where}: {key}이 없습니다.")
    if not (isinstance(value, str) and value.strip()):
        raise RunbotError(f"{where}: {key}은 비어 있지 않은 칸 이름이어야 합니다.")
    return _text(value)


def _names(
    where: str, values: Mapping[str, Any], key: str, *, needed: bool = False
) -> Words:
    """Read the header of a column: one name, or one name a language."""
    value = values.get(key)
    if value is None:
        if needed:
            raise RunbotError(f"{where}: {key}이 없습니다.")
        return Words()
    listed = [value] if isinstance(value, str) else value
    if (
        not isinstance(listed, list)
        or not 1 <= len(listed) <= 2
        or not all(isinstance(name, str) and name.strip() for name in listed)
    ):
        raise RunbotError(
            f"{where}: {key}은 칸 이름 하나이거나, "
            "언어마다 하나씩 적은 칸 이름 둘의 목록이어야 합니다."
        )
    return Words(*(_text(name) for name in listed))
