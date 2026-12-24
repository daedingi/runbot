"""A record read back: what the runs kept in a folder say about each step.

A record is only ever added to (see logbook.py), so it holds everything that
was typed, in the order it was typed: a verdict, that it was taken back, the
verdict given instead, and the next day's. Here that is gone through again to
tell which verdict stands, and which messages and requests belong to it.

Nothing is written, and nothing is made in the folder. A row that a run was
cut off in the middle of is passed over and counted; the rows around it are
read all the same.
"""

import csv
import io
import re
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import NamedTuple

from runbot import marks
from runbot.errors import RunbotError
from runbot.logbook import PHOTOS, Logbook, Table
from runbot.scenario import Layout

# Where a row starts: a line that begins with the run and the time. Told by
# this, a row cut off inside its quotes does not swallow the ones after it,
# and a line break inside a cell does not end a row.
_ROW = re.compile(
    r"^(?=\d{4}-\d\d-\d\d \d\d:\d\d:\d\d,\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\.\d{3},)",
    re.MULTILINE,
)
# How many cells every row starts with: its run, its time and its place.
_WHERE = 7
# The notes Runbot itself files about signing in and out (see record.py). They
# stand under whatever step was in front just then, and have nothing to do
# with it. Two of them name an account.
_OWN_NOTE = re.compile(
    r"'.+' 창: (?:"
    r"Runbot이 사이트 '.+'에 로그인했습니다\(계정 .+\)\."
    r"|Runbot이 사이트 '.+'에 로그인하지 못했습니다\(계정 .+\)\."
    r"|Runbot이 사이트 '.+'에서 로그아웃했습니다\."
    r"|사이트 '.+'에 로그인된 표시가 없어 Runbot이 로그아웃하지 않았습니다\."
    r"|사이트 '.+'에서 로그아웃하지 못했습니다\."
    r")"
)


class Where(NamedTuple):
    """A step, by what a row says of it. All empty past the last step."""

    sheet: str
    case_id: str
    step: str


@dataclass(frozen=True)
class Row:
    """One row of a table of the record."""

    run: str
    # To the millisecond, and written so that later sorts after earlier.
    at: str
    edition: str
    where: Where
    # The cells after the place, by the name of their column.
    cells: Mapping[str, str]


@dataclass(eq=False)
class Verdict:
    """A verdict a person gave on a step."""

    row: Row
    taken_back: bool = False

    @property
    def name(self) -> str:
        """Which verdict it is."""
        return self.row.cells["판정"]


@dataclass
class Told:
    """All that a record holds on one step, each in the order it was filed."""

    verdicts: list[Verdict] = field(default_factory=list)
    notes: list[Row] = field(default_factory=list)
    messages: list[Row] = field(default_factory=list)
    requests: list[Row] = field(default_factory=list)

    @property
    def standing(self) -> list[Verdict]:
        """The verdicts nobody took back. The last one is the step's verdict."""
        return [verdict for verdict in self.verdicts if not verdict.taken_back]

    def since(self, verdict: Verdict) -> str:
        """Return when what led to a standing verdict began.

        That is the time of the verdict that stood before it in the same run.
        One that was taken back does not count: the step was not over then,
        and what had happened by then still belongs to it.
        """
        return max(
            (
                one.row.at
                for one in self.standing
                if one.row.run == verdict.row.run and one.row.at < verdict.row.at
            ),
            default="",
        )

    def leading_to(self, rows: Iterable[Row], verdict: Verdict) -> list[Row]:
        """Return which of the step's rows led to a standing verdict, by time."""
        began, ended = self.since(verdict), verdict.row.at
        found = [
            row
            for row in rows
            if row.run == verdict.row.run and began < row.at <= ended
        ]
        return sorted(found, key=lambda row: row.at)

    def unjudged(self, rows: Iterable[Row]) -> list[Row]:
        """Return which of the step's rows led to no verdict that stands."""
        rows = list(rows)
        judged = {
            id(row)
            for verdict in self.standing
            for row in self.leading_to(rows, verdict)
        }
        left = [row for row in rows if id(row) not in judged]
        return sorted(left, key=lambda row: row.at)


@dataclass
class Record:
    """The rows of a record, and what could not be read of it."""

    steps: list[Row]
    requests: list[Row]
    messages: list[Row]
    # How many rows were passed over, by the name of their file.
    damaged: Counter[str]
    # Pictures in the folder that no row names.
    unnamed: list[str]

    def rows(self) -> list[Row]:
        """Return the rows of all three tables."""
        return [*self.steps, *self.requests, *self.messages]


@dataclass
class History:
    """What a record holds on each step of one edition."""

    told: dict[Where, Told]
    # When each run started, in order.
    runs: list[str]
    # Notes Runbot filed about its own signing in and out.
    own_notes: int


def read_record(folder: Path, layout: Layout) -> Record:
    """Read the record in a folder, without touching anything in it."""
    if not folder.is_dir():
        raise RunbotError(f"{folder}: 기록 폴더가 없습니다.")
    # Only asked what its tables are called and headed. Nothing is opened.
    book = Logbook(folder, layout, datetime.now())
    damaged: Counter[str] = Counter()
    tables = [_read_table(table, damaged) for table in book.tables]
    if all(rows is None for rows in tables):
        raise RunbotError(
            f"{folder}: Runbot이 적은 기록이 없습니다. "
            "browser record의 --out으로 준 폴더를 주세요."
        )
    steps, requests, messages = (rows or [] for rows in tables)
    named = {
        name for row in [*steps, *messages] for name in row.cells["사진"].split("; ")
    }
    kept = sorted(path.name for path in (folder / PHOTOS).glob("*.png"))
    unnamed = [name for name in kept if name not in named]
    return Record(steps, requests, messages, damaged, unnamed)


def gather(record: Record, edition: str) -> History:
    """Sort what a record holds on one edition by step, and see what stands."""
    told: defaultdict[Where, Told] = defaultdict(Told)
    # The verdicts of each run that nobody has taken back yet, the latest last.
    given: defaultdict[str, list[Verdict]] = defaultdict(list)
    own_notes = 0
    for row in _of(record.steps, edition):
        kind = row.cells["판정"]
        if kind in marks.VERDICTS:
            verdict = Verdict(row)
            told[row.where].verdicts.append(verdict)
            given[row.run].append(verdict)
        elif kind == marks.TAKEN_BACK:
            _take_back(given[row.run], row.where)
        elif _OWN_NOTE.fullmatch(row.cells["사유·메모"]):
            own_notes += 1
        else:
            told[row.where].notes.append(row)
    for row in _of(record.messages, edition):
        told[row.where].messages.append(row)
    for row in _of(record.requests, edition):
        told[row.where].requests.append(row)
    runs = sorted({row.run for row in _of(record.rows(), edition)})
    return History(dict(told), runs, own_notes)


def _of(rows: Iterable[Row], edition: str) -> list[Row]:
    return [row for row in rows if row.edition == edition]


def _take_back(given: list[Verdict], where: Where) -> None:
    """Take back the latest verdict of a run, as `Walk.back` did.

    The row that says so names the step. It is always that of the latest
    verdict, unless the row of a verdict in between was lost.
    """
    for at in range(len(given) - 1, -1, -1):
        if given[at].row.where == where:
            given.pop(at).taken_back = True
            return


def _read_table(table: Table, damaged: Counter[str]) -> list[Row] | None:
    """Read a table and the rows set aside from it, or None if there is neither."""
    # What `Table.set_aside` calls the file of the rows a run could not add.
    asides = sorted(table.path.parent.glob(f"{table.path.stem} 밀린 줄 *.csv"))
    if not table.path.exists() and not asides:
        return None
    rows = _read_rows(table, table.path, damaged) if table.path.exists() else []
    for path in asides:
        late = _read_rows(table, path, damaged)
        if late:
            # They are the last rows of their run, so they go after its others
            # and before those of the runs that came later.
            before = [at for at, row in enumerate(rows) if row.run <= late[0].run]
            spot = before[-1] + 1 if before else 0
            rows[spot:spot] = late
    return rows


def _read_rows(table: Table, path: Path, damaged: Counter[str]) -> list[Row]:
    try:
        # A run can have been cut off in the middle of a letter.
        text = path.read_bytes().decode("utf-8-sig", errors="replace")
    except OSError as error:
        raise RunbotError(
            f"{path}: 읽을 수 없습니다. 다른 프로그램이 열어 두었으면 닫고 "
            "다시 실행하세요."
        ) from error
    if not text.strip():
        return []
    head, *pieces = _ROW.split(text)
    lines = _cells(head)
    if not lines or tuple(lines[0]) != table.header:
        raise RunbotError(
            f"{path}: 칸이 다른 기록입니다. 지금 양식 설정과 다른 양식으로 적었거나, "
            "표 프로그램으로 저장해 모양이 바뀐 파일입니다."
        )
    lost = len(lines) - 1
    rows: list[Row] = []
    for piece in pieces:
        first, *rest = _cells(piece)
        if len(first) == table.width:
            run, at, edition, sheet, case_id, step = first[: _WHERE - 1]
            cells = dict(zip(table.header[_WHERE:], first[_WHERE:], strict=True))
            rows.append(Row(run, at, edition, Where(sheet, case_id, step), cells))
        else:
            lost += 1
        # What is left of a row cut off before its time was written.
        lost += len(rest)
    if lost:
        damaged[path.name] += lost
    return rows


def _cells(text: str) -> list[list[str]]:
    """Return the rows of a piece of a table, the empty lines left out.

    A row that breaks off inside its quotes comes back as a single cell, which
    is no row of any table.
    """
    rows: list[list[str]] = []
    try:
        for row in csv.reader(io.StringIO(text, newline=""), strict=True):
            if row:
                rows.append(row)
    except csv.Error:
        rows.append([""])
    return rows
