"""The record of a run, kept as tables that are only ever added to.

A record is a folder: one table of the verdicts and notes on steps, one of
the requests the app made, one of the messages it showed, and the pictures
taken on the way. Each table is a CSV file a spreadsheet program opens as it
is. A row is added the moment the thing it tells of is over, so whatever ends
a run early costs no more than what was still going on.

Every row starts with the run it belongs to and where in the scenario it
happened. A folder can be given to run after run, and each adds to what is
there.
"""

import csv
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from runbot.errors import RunbotError
from runbot.scenario import Layout, Step

STEPS, REQUESTS, MESSAGES, PHOTOS = "단계.csv", "요청.csv", "메시지.csv", "사진"
# What stands in a file name for a mark that Windows does not allow in one.
_UNFIT = str.maketrans({mark: "_" for mark in '<>:"/\\|?*'})


@dataclass(frozen=True)
class Place:
    """Where in a scenario something happened: what every row is filed under."""

    edition: str
    sheet: str = ""
    case_id: str = ""
    step: str = ""
    actor: str = ""

    @classmethod
    def of(cls, step: Step) -> Place:
        """Return the place of a step."""
        actor = step.actor.first or step.actor.second
        return cls(step.edition, step.sheet, step.case_id, step.step, actor)

    def cells(self) -> list[str]:
        """Return the place as the cells a row starts with, after its run and time."""
        return [self.edition, self.sheet, self.case_id, self.step, self.actor]


class Table:
    """One CSV file of a record: rows go on at its end and are never changed."""

    def __init__(self, path: Path, header: Sequence[str]) -> None:
        self.path = path
        self._header = list(header)
        # Rows that could not be added yet, because another program holds the file.
        self._waiting: list[list[str]] = []
        self.held = False
        # How many rows were there before this run added any.
        self.before = 0
        # Whether this run has added to the file yet.
        self._begun = False

    @property
    def header(self) -> tuple[str, ...]:
        """The names of the table's columns."""
        return tuple(self._header)

    @property
    def width(self) -> int:
        """How many cells a row of the table has."""
        return len(self._header)

    def check(self) -> None:
        """Raise unless rows can be added to the file as it stands now."""
        if not self.path.exists():
            return
        try:
            # An earlier run can have been cut off in the middle of a letter,
            # which is no reason to refuse the rows that come after.
            with self.path.open(
                "r+", encoding="utf-8-sig", errors="replace", newline=""
            ) as file:
                rows = csv.reader(file)
                header = next(rows, None)
                self.before = sum(1 for _ in rows)
        except (OSError, ValueError, csv.Error) as error:
            raise RunbotError(
                f"{self.path}: 이어서 적을 수 없습니다. 다른 프로그램이 열어 "
                "두었거나, Runbot이 적은 기록이 아닙니다."
            ) from error
        if header is not None and header != self._header:
            raise RunbotError(
                f"{self.path}: 칸이 다른 기록입니다. 다른 양식이나 다른 판의 "
                "Runbot으로 적은 폴더이니, 기록할 폴더를 따로 주세요."
            )

    def add(self, row: Sequence[str]) -> None:
        """Add a row, with its last cells empty if it stops short of them.

        If the file is held by another program, the row waits.
        """
        self._waiting.append([*row, *[""] * (self.width - len(row))])
        self.flush()

    def flush(self) -> bool:
        """Write the rows that are waiting, and say whether none is left."""
        if not self._waiting:
            return True
        try:
            fresh = not self.path.exists() or self.path.stat().st_size == 0
            # The byte order mark tells a spreadsheet program the file is UTF-8.
            encoding = "utf-8-sig" if fresh else "utf-8"
            with self.path.open("a", encoding=encoding, newline="") as file:
                if not fresh and not self._begun and not _ends_a_line(self.path):
                    # An earlier run was cut off in the middle of a row.
                    file.write("\r\n")
                rows = csv.writer(file)
                if fresh:
                    rows.writerow(self._header)
                rows.writerows(self._waiting)
        except OSError:
            self.held = True
            return False
        self._waiting.clear()
        self._begun = True
        self.held = False
        return True

    def set_aside(self, stamp: str) -> Path | None:
        """Save the rows that are still waiting in a file of their own.

        Returns that file, or None when no row was waiting. This is for the
        end of a run, when the table itself could not be written to.
        """
        if not self._waiting:
            return None
        aside = self.path.with_name(f"{self.path.stem} 밀린 줄 {stamp}.csv")
        with aside.open("w", encoding="utf-8-sig", newline="") as file:
            rows = csv.writer(file)
            rows.writerow(self._header)
            rows.writerows(self._waiting)
        self._waiting.clear()
        return aside


class Logbook:
    """The record a run adds to: its three tables and its folder of pictures."""

    def __init__(self, folder: Path, layout: Layout, started: datetime) -> None:
        self.folder = folder
        # Told apart from other runs in the same folder by when it started.
        self.run = f"{started:%Y-%m-%d %H:%M:%S}"
        self._stamp = f"{started:%Y%m%d-%H%M%S}"
        self._pictures = 0
        # A workbook's own names for its columns head the columns here too.
        where = [
            "실행",
            "시각",
            "판",
            "시트",
            layout.case_id,
            layout.step,
            layout.actor.first or layout.actor.second or "하는 사람",
        ]
        self.steps = Table(
            folder / STEPS,
            [
                *where,
                "포털",
                "판정",
                "사유·메모",
                "코드 대조",
                "예상 코드",
                "화면의 코드",
                "응답의 코드",
                "안 뜬 예상 코드",
                "메시지",
                "요청",
                "실패한 요청",
                "사진",
                "화면",
            ],
        )
        self.requests = Table(
            folder / REQUESTS,
            [
                *where,
                "창",
                "사이트",
                "방식",
                "경로",
                "상태",
                "걸린 시간(ms)",
                "종류",
                "주소의 칸",
                "본문의 칸",
                "응답의 목록",
                "응답의 메시지 코드",
                "비고",
            ],
        )
        self.messages = Table(
            folder / MESSAGES,
            [
                *where,
                "창",
                "사이트",
                "화면",
                "종류",
                "대조",
                "코드",
                "문구",
                "예상 코드",
                "누른 답",
                "사진",
            ],
        )
        self.tables = (self.steps, self.requests, self.messages)

    def check(self) -> None:
        """Raise unless the folder can take this run's record.

        Nothing is made and nothing is changed, so a caller can find out
        before it starts on anything that takes long.
        """
        if self.folder.exists() and not self.folder.is_dir():
            raise RunbotError(f"{self.folder}: 폴더가 아닙니다. 기록할 폴더를 주세요.")
        if not self.folder.exists() and not self.folder.parent.is_dir():
            raise RunbotError(
                f"{self.folder}: 만들 수 없는 자리입니다. 그 위의 폴더가 없습니다."
            )
        for table in self.tables:
            table.check()

    def open(self) -> None:
        """Make the folder ready. Nothing that is already in it is changed."""
        self.check()
        try:
            (self.folder / PHOTOS).mkdir(parents=True, exist_ok=True)
        except OSError as error:
            raise RunbotError(
                f"{self.folder}: 기록할 폴더를 만들 수 없습니다."
            ) from error

    def row(self, at: float, place: Place) -> list[str]:
        """Return the cells every row starts with: its run, its time, its place."""
        when = datetime.fromtimestamp(at)
        return [self.run, f"{when:%Y-%m-%d %H:%M:%S}.{when:%f}"[:23], *place.cells()]

    def picture(self, place: Place, kind: str) -> Path:
        """Return where the next picture goes, named after its run and its place."""
        self._pictures += 1
        told = [place.sheet, place.case_id, place.step, kind]
        name = "-".join([self._stamp, f"{self._pictures:03d}", *filter(None, told)])
        return self.folder / PHOTOS / f"{_fit(name)}.png"

    def close(self) -> list[str]:
        """Write whatever still waits, and say what the person has to know of it."""
        told: list[str] = []
        for table in self.tables:
            if table.flush():
                continue
            aside = table.set_aside(self._stamp)
            if aside:
                told.append(
                    f"{table.path.name}은 다른 프로그램이 열어 두어 적지 못했습니다. "
                    f"밀린 줄은 {aside.name}에 따로 적었습니다."
                )
        return told


def _ends_a_line(path: Path) -> bool:
    with path.open("rb") as file:
        file.seek(-1, 2)
        return file.read(1) in (b"\n", b"\r")


def _fit(name: str) -> str:
    """Return a name a file can have, without the marks Windows keeps for itself."""
    kept = "".join(mark for mark in name.translate(_UNFIT) if mark.isprintable())
    return "_".join(kept.split())[:150].rstrip(". ")
