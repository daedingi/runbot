"""Procedures: how Runbot goes through a scenario's steps with nobody there.

A procedure file belongs to one case of a scenario workbook. For each of its
steps it says what to do in the app and what has to be seen afterwards for the
step to pass. It names screens, fields and buttons the way a helper does (see
helper.py), so it can reach no more than the site's settings list, and it
names neither a site nor an account: which ones they are comes from the
portal a step is done on and from who does it. The same file is good for every
environment.

Workbooks change often, and their steps get other numbers. Each step here
carries a mark of the words it was written for, and a step whose words have
changed since is not gone through on the strength of the old ones.
"""

import hashlib
import tomllib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

from runbot import signin
from runbot.errors import RunbotError
from runbot.helper import ALIAS

if TYPE_CHECKING:
    from runbot.scenario import Step
    from runbot.seats import Seat, Seating
    from runbot.sites import Site

# What can be done in a step, and how many words go with it.
MOVES = {
    "sign_in": 0,
    "wrong_password": 0,
    "sign_out": 0,
    "open": 1,
    "fill": 2,
    "press": 1,
    # A row by its number, or the first one that has `column=value`.
    "row": 1,
    "photo": 0,
}
# The moves that are about signing in. A step that begins with another one
# is done by somebody who is signed in already.
SIGNING = ("sign_in", "wrong_password", "sign_out")

_FILE = ("case", "steps")
_STEP = ("step", "wording", "do", "expect", "skip")
_EXPECT = (
    "signed_in",
    "messages",
    "allow",
    "rows",
    "first_rows",
    "all_rows",
    "newer_than_start",
    "read",
    "same_as_row",
)
# How far the clock of a server may be from this PC's.
_SKEW = timedelta(minutes=2)

type Row = Mapping[str, str]


@dataclass(frozen=True)
class Expected:
    """What has to be seen after a step for it to pass."""

    # Whether somebody is signed in at the end of it.
    signed_in: bool | None = None
    # Codes that have to have come up, beside those the workbook names, and
    # codes that may. Any other message fails the step.
    messages: tuple[str, ...] = ()
    allow: tuple[str, ...] = ()
    # The fewest and the most rows the list may show.
    rows: tuple[int, int | None] | None = None
    # What the rows at the top have in them, from the first one down, and
    # what every row has.
    first_rows: tuple[Row, ...] = ()
    all_rows: Row = field(default_factory=dict)
    # The column whose time says that the rows at the top came of this run.
    newer_than_start: str = ""
    # What the screen's places say, and which column of the row that was
    # pressed they have to repeat.
    read: Row = field(default_factory=dict)
    same_as_row: Row = field(default_factory=dict)


@dataclass(frozen=True)
class Task:
    """What to do for one step of a case."""

    case: str
    step: str
    wording: str
    moves: tuple[tuple[str, ...], ...]
    expected: Expected
    # Why it is left out, for a step no program can do.
    skip: str = ""


@dataclass(frozen=True)
class Findings:
    """What was seen on a screen, held against what was expected."""

    met: tuple[str, ...] = ()
    missed: tuple[str, ...] = ()

    def __add__(self, other: Findings) -> Findings:
        return Findings(self.met + other.met, self.missed + other.missed)


def wording_of(step: Step) -> str:
    """Return a mark of what a step says, which changes when its words do."""
    said = "\n".join(
        " ".join(text.split())
        for words in (step.description, step.expected)
        for text in words
    )
    return hashlib.sha256(said.encode()).hexdigest()[:12]


def read(folder: Path) -> dict[tuple[str, str], Task]:
    """Return the tasks of every procedure file in `folder`, by case and step."""
    if not folder.is_dir():
        raise RunbotError(f"{folder}: 절차 폴더가 없습니다.")
    files = sorted(folder.glob("*.toml"))
    if not files:
        raise RunbotError(f"{folder}: 절차 파일(.toml)이 없습니다.")
    tasks: dict[tuple[str, str], Task] = {}
    for path in files:
        for task in _tasks(path):
            if (task.case, task.step) in tasks:
                raise RunbotError(
                    f"{path}: {task.case} {task.step}단계의 절차가 두 번 있습니다."
                )
            tasks[task.case, task.step] = task
    return tasks


def out_of_date(
    steps: Sequence[Step], tasks: Mapping[tuple[str, str], Task]
) -> list[str]:
    """Say which steps no longer have the words their procedure was written for."""
    told = []
    for step in steps:
        task = tasks.get((step.case_id, step.step))
        if task and task.wording != wording_of(step):
            told.append(
                f"{step.case_id} {step.step}단계: 절차를 쓴 뒤 엑셀의 문구가 "
                f"바뀌었습니다. 절차를 다시 확인하고 wording을 "
                f'"{wording_of(step)}"(으)로 고치세요.'
            )
    return told


def hindrances(
    steps: Sequence[Step],
    tasks: Mapping[tuple[str, str], Task],
    seating: Seating,
    chosen: Sequence[Site],
) -> list[str]:
    """Say what is in the way of going through `steps`, as far as can be told now.

    Nothing is opened. What is found here would otherwise stop a run halfway.
    """
    told = out_of_date(steps, tasks)
    # The screen each seat's window is at, as the steps before leave it.
    at: dict[str, str] = {}
    for step in steps:
        task = tasks.get((step.case_id, step.step))
        if task is None or task.skip:
            continue
        seat = seating.of(step)
        try:
            site = site_of(step, chosen)
            _may_sign_in(site, seat)
            _may_do(task, site, seat, seating, at)
        except RunbotError as error:
            told.append(f"{step.case_id} {step.step}단계: {error}")
    return list(dict.fromkeys(told))


def site_of(step: Step, chosen: Sequence[Site]) -> Site:
    """Return the site a step is done on: the one of its portal."""
    for site in chosen:
        if site.portal and site.portal.casefold() == step.portal.casefold():
            return site
    raise RunbotError(
        f"포털 '{step.portal or '없음'}'의 사이트가 없습니다. --site로 준 사이트의 "
        "portal을 확인하세요."
    )


def _may_sign_in(site: Site, seat: Seat) -> None:
    if not site.helper:
        raise RunbotError(
            f"사이트 '{site.name}'은 Runbot이 조작해도 되는 사이트가 아닙니다"
            "(사이트 설정의 helper)."
        )
    if site.name not in seat.accounts:
        raise RunbotError(
            f"'{seat.name}'이 사이트 '{site.name}'에 로그인할 계정이 없습니다. "
            "`runbot account add`로 등록하고 양식 설정의 [people]에 별칭을 적으세요."
        )
    signin.site_of(seat.accounts[site.name])


def _may_do(
    task: Task, site: Site, seat: Seat, seating: Seating, at: dict[str, str]
) -> None:
    for what, *words in task.moves:
        if what in SIGNING:
            at.pop(seat.name, None)
        elif what == "open":
            if words[0] not in site.screens:
                raise RunbotError(f"화면 '{words[0]}'은 허용 목록에 없습니다.")
            at[seat.name] = words[0]
        elif what in ("fill", "press", "row"):
            if seat.name not in at:
                raise RunbotError(f"화면을 열기(open) 전에 {what}을 할 수 없습니다.")
            screen = site.screens[at[seat.name]]
            there = {"fill": screen.fill, "press": screen.press}.get(what)
            if there is not None and words[0] not in there:
                raise RunbotError(
                    f"'{words[0]}'은 화면 '{at[seat.name]}'의 허용 목록에 없습니다."
                )
            if what == "fill" and words[1].startswith(ALIAS):
                person = seating.named(words[1].removeprefix(ALIAS))
                if person is None or not person.accounts:
                    raise RunbotError(
                        f"'{words[1]}': 계정이 있는 사람의 이름이 아닙니다."
                    )


def preview(step: Step, task: Task | None) -> list[str]:
    """Tell what a run would do for a step, and what it would hold it against."""
    said = " ".join((step.description.first or step.description.second).split())
    told = [f"{step.case_id} {step.step}단계: {said}"]
    if task is None:
        return [*told, "   절차 없음 - 이 단계부터 이 케이스를 미실시로 적습니다."]
    if task.skip:
        return [*told, f"   하지 않음: {task.skip}"]
    told.append("   조작: " + " → ".join(" ".join(move) for move in task.moves))
    e = task.expected
    checks = [
        {True: "로그인된 상태", False: "로그인되지 않은 상태", None: ""}[e.signed_in],
        " ".join(dict.fromkeys((*step.codes, *e.messages))),
        f"줄 수 {e.rows[0]}~{'' if e.rows[1] is None else e.rows[1]}" if e.rows else "",
        *(f"{at}번 줄 {_said(row)}" for at, row in _counted(list(e.first_rows))),
        f"모든 줄 {_said(e.all_rows)}" if e.all_rows else "",
        f"이번 실행에서 생긴 줄({e.newer_than_start})" if e.newer_than_start else "",
        _said(e.read),
        f"고른 줄과 같음({', '.join(e.same_as_row)})" if e.same_as_row else "",
    ]
    return [*told, "   확인: " + ", ".join(filter(None, checks))]


# Holding what is on the screen against what is expected.


def hold_rows(
    rows: Sequence[Row],
    expected: Expected,
    *,
    started: datetime,
    times: Mapping[str, str],
) -> Findings:
    """Hold the rows a list shows against what is expected of them.

    `started` is when the run began, and `times` says how a column of the
    list writes a time, which is read as UTC.
    """
    met: list[str] = []
    missed: list[str] = []
    if expected.rows is not None:
        fewest, most = expected.rows
        fits = len(rows) >= fewest and (most is None or len(rows) <= most)
        wanted = f"{fewest}줄" if fewest == most else f"{fewest}~{most or ''}줄"
        (met if fits else missed).append(
            f"목록 {len(rows)}줄" + ("" if fits else f"(예상 {wanted})")
        )
    if expected.all_rows:
        wrong = [
            f"{at}번 줄의 {told}"
            for at, row in enumerate(rows, start=1)
            for told in _differing(row, expected.all_rows)
        ]
        if not rows:
            wrong.append("줄이 없음")
        missed += wrong[:3]
        if not wrong:
            met.append(f"모든 줄이 {_said(expected.all_rows)}")
    if expected.first_rows:
        wrong = []
        for at, wanted_row in enumerate(expected.first_rows, start=1):
            if at > len(rows):
                wrong.append(f"{at}번 줄이 없음(예상 {_said(wanted_row)})")
                continue
            told = _differing(rows[at - 1], wanted_row)
            wrong += [f"{at}번 줄의 {one}" for one in told]
        missed += wrong
        if not wrong:
            met.append(
                "맨 위부터 "
                + " / ".join(_said(one, names=False) for one in expected.first_rows)
            )
    if expected.newer_than_start:
        newest = _newer(rows, expected, started=started, times=times)
        met += newest.met
        missed += newest.missed
    return Findings(tuple(met), tuple(missed))


def _newer(
    rows: Sequence[Row],
    expected: Expected,
    *,
    started: datetime,
    times: Mapping[str, str],
) -> Findings:
    column = expected.newer_than_start
    shape = times.get(column)
    if shape is None:
        raise RunbotError(f"'{column}' 칸의 시각 모양(times)이 사이트 설정에 없습니다.")
    count = len(expected.first_rows) or len(rows)
    for at, row in enumerate(rows[:count], start=1):
        try:
            when = datetime.strptime(row.get(column, ""), shape).replace(tzinfo=UTC)
        except ValueError:
            raise RunbotError(
                f"{at}번 줄의 '{column}'을 시각으로 읽을 수 없습니다. "
                "사이트 설정의 times를 확인하세요."
            ) from None
        if when < started.astimezone(UTC) - _SKEW:
            return Findings(missed=(f"{at}번 줄이 이번 실행 전의 기록임",))
    return Findings(met=("이번 실행에서 생긴 줄",)) if rows else Findings()


def hold_places(
    places: Row, expected: Expected, pressed: Row | None = None
) -> Findings:
    """Hold what a screen's places say against what is expected of them."""
    met: list[str] = []
    missed: list[str] = []
    wrong = _differing(places, expected.read)
    missed += wrong
    if expected.read and not wrong:
        met.append(_said(expected.read))
    if expected.same_as_row:
        if pressed is None:
            raise RunbotError("same_as_row는 줄(row)을 누른 단계에서만 쓸 수 있습니다.")
        wrong = _differing(
            places,
            {name: pressed.get(col, "") for name, col in expected.same_as_row.items()},
        )
        missed += wrong
        if not wrong:
            met.append(f"고른 줄과 같음({', '.join(expected.same_as_row.values())})")
    return Findings(tuple(met), tuple(missed))


def hold_messages(
    shown: Sequence[Sequence[str]], codes: Sequence[str], expected: Expected
) -> Findings:
    """Hold the messages that came up against those that had to, or may.

    `codes` are the ones the workbook names for the step. Of each message
    that came up, `shown` has the codes it can be: several where they share a
    wording, and none where no code was found for it.
    """
    wanted = tuple(dict.fromkeys((*codes, *expected.messages)))
    fine = {*wanted, *expected.allow}
    lacking = [code for code in wanted if not any(code in one for one in shown)]
    more = ["/".join(one) for one in shown if one and not fine.intersection(one)]
    unknown = sum(not one for one in shown)
    missed = [f"메시지 {code}이 안 뜸" for code in lacking]
    missed += [f"예상에 없는 메시지 {one}" for one in dict.fromkeys(more)]
    if unknown:
        missed.append(f"코드를 못 찾은 메시지 {unknown}건")
    met = [f"메시지 {' '.join(wanted)}"] if wanted and not lacking else []
    return Findings(tuple(met), tuple(missed))


def row_meant(rows: Sequence[Row], which: str) -> int:
    """Return the number of the row that `which` means, counted from 1."""
    if which.isdecimal():
        return int(which)
    column, _, value = which.partition("=")
    for at, row in enumerate(rows, start=1):
        if row.get(column) == value:
            return at
    raise RunbotError(f"'{which}'인 줄이 화면에 없습니다.")


def _differing(there: Row, wanted: Row) -> list[str]:
    return [
        f"{name}={there.get(name, '없는 칸')}(예상 {value})"
        for name, value in wanted.items()
        if there.get(name) != value
    ]


def _said(row: Row, *, names: bool = True) -> str:
    return "·".join(
        f"{name}={value}" if names else value for name, value in row.items()
    )


# Reading a file.


def _tasks(path: Path) -> list[Task]:
    try:
        with path.open("rb") as file:
            values = tomllib.load(file)
    except (OSError, ValueError) as error:
        raise RunbotError(f"{path}: 읽을 수 없습니다. {error}") from error
    _only(str(path), values, _FILE)
    case = _text(str(path), values, "case")
    steps = values.get("steps")
    if not isinstance(steps, list) or not steps:
        raise RunbotError(f"{path}: 단계([[steps]])가 없습니다.")
    return [_task(f"{path}의 {at}번째 단계", case, one) for at, one in _counted(steps)]


def _counted(items: list[Any]) -> list[tuple[int, Any]]:
    return list(enumerate(items, start=1))


def _task(where: str, case: str, values: object) -> Task:
    if not isinstance(values, dict):
        raise RunbotError(f"{where}: 표([[steps]])로 적어야 합니다.")
    _only(where, values, _STEP)
    step, wording = _text(where, values, "step"), _text(where, values, "wording")
    if "skip" in values:
        if "do" in values or "expect" in values:
            raise RunbotError(f"{where}: skip과 do·expect는 함께 적을 수 없습니다.")
        skip = _text(where, values, "skip")
        return Task(case, step, wording, (), Expected(), skip)
    moves = values.get("do")
    if not isinstance(moves, list) or not moves:
        raise RunbotError(f"{where}: 할 일(do)이 없습니다.")
    expected = _expected(where, values.get("expect"))
    if expected == Expected():
        # A step that expects nothing would always pass.
        raise RunbotError(f"{where}: 확인할 것(expect)이 없습니다.")
    return Task(
        case, step, wording, tuple(_move(where, one) for one in moves), expected
    )


def _move(where: str, words: object) -> tuple[str, ...]:
    if (
        not isinstance(words, list)
        or not words
        or not all(isinstance(word, str) for word in words)
    ):
        raise RunbotError(f'{where}: do는 ["press", "조회"]처럼 적어야 합니다.')
    if MOVES.get(words[0]) != len(words) - 1:
        raise RunbotError(
            f"{where}: 할 수 없는 일이거나 낱말의 수가 다릅니다: {' '.join(words)}. "
            f"할 수 있는 일: {', '.join(MOVES)}"
        )
    return tuple(words)


def _expected(where: str, values: object) -> Expected:
    inside = f"{where}의 expect"
    if values is None:
        return Expected()
    if not isinstance(values, dict):
        raise RunbotError(f"{inside}: 표로 적어야 합니다.")
    _only(inside, values, _EXPECT)
    signed_in = values.get("signed_in")
    if signed_in is not None and not isinstance(signed_in, bool):
        raise RunbotError(f"{inside}: signed_in은 true 또는 false여야 합니다.")
    first = values.get("first_rows", [])
    if not isinstance(first, list):
        raise RunbotError(f"{inside}: first_rows는 표의 목록이어야 합니다.")
    return Expected(
        signed_in=signed_in,
        messages=_texts(inside, values, "messages"),
        allow=_texts(inside, values, "allow"),
        rows=_range(inside, values.get("rows")),
        first_rows=tuple(_row(inside, "first_rows", one) for one in first),
        all_rows=_row(inside, "all_rows", values.get("all_rows", {})),
        newer_than_start=_text(inside, values, "newer_than_start")
        if "newer_than_start" in values
        else "",
        read=_row(inside, "read", values.get("read", {})),
        same_as_row=_row(inside, "same_as_row", values.get("same_as_row", {})),
    )


def _range(where: str, value: object) -> tuple[int, int | None] | None:
    if value is None:
        return None
    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        return value, value
    if (
        isinstance(value, list)
        and len(value) in (1, 2)
        and all(isinstance(one, int) and one >= 0 for one in value)
    ):
        return value[0], value[1] if len(value) == 2 else None
    raise RunbotError(
        f"{where}: rows는 3(꼭 3줄), [1](1줄 이상), [1, 5](1~5줄)처럼 적어야 합니다."
    )


def _row(where: str, key: str, values: object) -> dict[str, str]:
    if not isinstance(values, dict) or not all(
        isinstance(value, str) for value in values.values()
    ):
        raise RunbotError(f'{where}: {key}은 {{ "칸" = "값" }}으로 적어야 합니다.')
    return values


def _texts(where: str, values: Mapping[str, Any], key: str) -> tuple[str, ...]:
    value = values.get(key, [])
    if not isinstance(value, list) or not all(isinstance(one, str) for one in value):
        raise RunbotError(f"{where}: {key}은 글자의 목록이어야 합니다.")
    return tuple(value)


def _text(where: str, values: Mapping[str, Any], key: str) -> str:
    value = values.get(key)
    if not isinstance(value, str) or not value.strip():
        raise RunbotError(f"{where}: {key}이 없거나 글자가 아닙니다.")
    return value


def _only(where: str, values: Mapping[str, Any], known: Sequence[str]) -> None:
    unknown = sorted(set(values) - set(known))
    if unknown:
        raise RunbotError(
            f"{where}: 모르는 항목 {', '.join(unknown)}. "
            f"쓸 수 있는 항목: {', '.join(known)}"
        )
