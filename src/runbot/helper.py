"""Letting another program on this PC work the app while a recording listens.

A recording started with a helper's desk open takes requests beside the lines
the person types: open a screen, fill a field, press a button, read what came
of it. The person has started the recording, signs in, and can end it.

The helper is kept on a short lead. It gives names, never selectors, and only
the names a site's settings list for the screen that is open can be used (see
`sites.Screen`). While a sign-in form is on the screen it can do nothing. What
it is told back has no more in it than the settings allow: of most cells only
whether there is something in them, and never what a browser said went wrong,
which can quote the page.

A value the helper must not know, such as a user ID to search for, it gives by
an alias. The person writes down what the aliases stand for in a file of their
own, and wherever such a value turns up in an answer, its alias stands there.
"""

import contextlib
import hashlib
import json
import os
import queue
import secrets
import threading
import tomllib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from multiprocessing import AuthenticationError
from multiprocessing.connection import Client, Listener
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

from runbot.browser import shown
from runbot.errors import RunbotError
from runbot.home import data_dir

if TYPE_CHECKING:
    from multiprocessing.connection import Connection, PipeConnection

    from playwright.sync_api import Locator, Page

    from runbot.sites import Grid, Screen, Site

    type Line = Connection[Any, Any] | PipeConnection[Any, Any]

# What a helper can ask for, and how many words go with it.
ASKED = {
    "look": 0,
    "open": 1,
    "fill": 2,
    "press": 1,
    "row": 1,
    "read": 0,
    # The case, the step, the verdict, and what it rests on.
    "judge": 4,
}
# What stands before a field's value when it is an alias.
ALIAS = "@"
THERE, EMPTY = "있음", "빔"

# How long a press waits for its button, and an opened screen for its parts.
_PRESS_WAIT, _OPEN_WAIT = 5000, 15000
# The longest request or answer, and how long a helper waits for an answer.
_LONGEST, _ANSWER_WAIT = 1_000_000, 120.0
# The most rows of a list that are told, and options of a field.
_MOST = 50
# A value shorter than this is too likely to be part of something else.
_SHORTEST = 3
# How far apart, in pixels, two edges that belong together may be.
_NEAR = 4.0

_OPTIONS = """field => field instanceof HTMLSelectElement
    ? Array.from(field.options, one =>
        [one.label.replace(/\\s+/g, " ").trim(), one.value])
    : null"""
_KIND = """field => field instanceof HTMLInputElement ? field.type
    : field instanceof HTMLTextAreaElement ? "text" : ''"""
_WORDS = """place => (place instanceof HTMLSelectElement
    ? Array.from(place.selectedOptions, one => one.label).join(" ")
    : "value" in place && typeof place.value === "string" ? place.value
    : place.innerText || "").replace(/\\s+/g, " ").trim()"""
# Header and cells in one look, so that a list that moves in between cannot
# put a cell under another column's words.
_LAID_OUT = """([header, cells]) => {
    const look = selector => Array.from(document.querySelectorAll(selector), node => {
        const box = node.getBoundingClientRect();
        const seen = box.width > 0 && box.height > 0
            && getComputedStyle(node).visibility !== "hidden";
        return {left: box.left, right: box.right, top: box.top, bottom: box.bottom,
                seen, text: (node.innerText || "").replace(/\\s+/g, " ").trim()};
    });
    return [look(header), look(cells)];
}"""


def ready(chosen: Sequence[Site]) -> None:
    """Raise unless there is a site among them that a helper may work."""
    if not any(site.helper and site.screens for site in chosen):
        raise RunbotError(
            "세션이 조작해도 되는 사이트가 없습니다. 사이트 설정에 helper = true와, "
            '조작할 화면의 표([사이트.screens."화면"])를 적어야 합니다.'
        )


# What the aliases stand for.


def values_file() -> Path:
    """Return the file that says which value each alias stands for.

    It holds real user IDs, so it is kept out of Git, and a helper is never
    told what is in it. `RUNBOT_VALUES` points somewhere else.
    """
    chosen = os.environ.get("RUNBOT_VALUES")
    return Path(chosen) if chosen else Path(__file__).parents[2] / "values.toml"


def read_values() -> dict[str, str]:
    """Return the value each alias stands for; none if there is no such file.

    What is wrong with the file is said without quoting it.
    """
    path = values_file()
    try:
        with path.open("rb") as file:
            values = tomllib.load(file)
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as error:
        raise RunbotError(
            f"{path}: 읽을 수 없습니다. 한 줄에 하나씩, 별명과 값을 모두 "
            '따옴표로 감싸 "별명" = "값"으로 적었는지 확인하세요.'
        ) from error
    unfit = [name for name, value in values.items() if not _is_value(value)]
    if unfit:
        raise RunbotError(
            f"{path}: {', '.join(unfit)}의 값은 비어 있지 않은 글자여야 합니다."
        )
    return values


def _is_value(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def veiled(text: str, values: Mapping[str, str]) -> str:
    """Return `text` with every value in it that has an alias put as that alias."""
    for name, value in sorted(values.items(), key=lambda one: -len(one[1])):
        if len(value) >= _SHORTEST:
            text = text.replace(value, f"{ALIAS}{name}")
    return text


# Between the two programs.


@dataclass(frozen=True)
class Answer:
    """What came of a request: whether it was done, and what there is to tell."""

    done: bool
    lines: tuple[str, ...]


class Asked:
    """A request a helper waits on the answer to."""

    def __init__(self, words: tuple[str, ...], line: Line) -> None:
        self.words = words
        self._line = line

    def answer(self, done: bool, lines: Sequence[str]) -> None:
        """Answer the request. A helper that has gone away is not missed."""
        told = json.dumps({"done": done, "lines": list(lines)}, ensure_ascii=False)
        with contextlib.suppress(OSError, ValueError):
            self._line.send_bytes(told.encode())
        self._line.close()


class Desk:
    """Where a running recording takes a helper's requests.

    Only programs of the same person on this PC get through: the way in is a
    named pipe, and the key to it is made anew for each run and kept in
    Runbot's own folder. A thread of its own waits for requests, and whoever
    has the desk asks whether one is there.
    """

    def __init__(self, values: Mapping[str, str] | None = None) -> None:
        # What the aliases a helper may give stand for.
        self.values = dict(values or {})
        key = secrets.token_hex(32)
        address = _address()
        try:
            self._door = Listener(address, family="AF_PIPE", authkey=key.encode())
        except OSError as error:
            raise RunbotError(
                "세션의 조작을 받는 기록이 이미 하나 떠 있습니다. "
                "그 기록을 먼저 끝내세요."
            ) from error
        self._address, self._key = address, key
        self._waiting: queue.SimpleQueue[Asked] = queue.SimpleQueue()
        self._closed = False
        _key_file().parent.mkdir(parents=True, exist_ok=True)
        _key_file().write_text(key, encoding="ascii")
        self._thread = threading.Thread(target=self._wait, daemon=True)
        self._thread.start()

    def asked(self) -> Asked | None:
        """Return a request made since the last call, or None if there is none."""
        try:
            return self._waiting.get_nowait()
        except queue.Empty:
            return None

    def close(self) -> None:
        """Take no more requests, and let whoever still waits know."""
        if self._closed:
            return
        self._closed = True
        _key_file().unlink(missing_ok=True)
        # The thread waits for somebody to come, so somebody does.
        with contextlib.suppress(OSError, EOFError, AuthenticationError):
            Client(self._address, family="AF_PIPE", authkey=self._key.encode()).close()
        self._thread.join(timeout=5)
        while (left := self.asked()) is not None:
            left.answer(False, ["기록이 끝났습니다."])

    def _wait(self) -> None:
        with self._door as door:
            while not self._closed:
                try:
                    line = door.accept()
                except OSError, EOFError, AuthenticationError:
                    # Somebody without the key, or who went away at once.
                    continue
                words = None if self._closed else _heard(line)
                if words is None:
                    line.close()
                else:
                    self._waiting.put(Asked(words, line))


def _heard(line: Line) -> tuple[str, ...] | None:
    """Read a request, or return None if what came is not one."""
    try:
        if not line.poll(5):
            return None
        words = json.loads(line.recv_bytes(_LONGEST))
    except OSError, EOFError, ValueError:
        return None
    if not isinstance(words, list) or not all(isinstance(word, str) for word in words):
        return None
    return tuple(words)


def ask(words: Sequence[str]) -> Answer:
    """Ask the recording that is running on this PC for something."""
    try:
        key = _key_file().read_text(encoding="ascii")
        line = Client(_address(), family="AF_PIPE", authkey=key.encode())
    except PermissionError as error:
        # Windows keeps a program with ordinary rights out of an elevated one.
        raise RunbotError(
            "기록은 떠 있지만 연결이 거부되었습니다. 기록을 관리자 권한 터미널에서 "
            "띄웠으면 끝내고, 일반 권한 터미널에서 다시 실행해야 합니다."
        ) from error
    except (OSError, EOFError, AuthenticationError) as error:
        raise RunbotError(
            "세션의 조작을 받는 기록이 떠 있지 않습니다. 사용자가 터미널에서 "
            "`runbot browser record … --helper`를 먼저 실행해야 합니다."
        ) from error
    with line:
        try:
            line.send_bytes(json.dumps(list(words), ensure_ascii=False).encode())
            if not line.poll(_ANSWER_WAIT):
                raise RunbotError(
                    "기록이 답하지 않습니다. 화면에 답을 기다리는 창이 떠 있는지 "
                    "사용자가 확인해야 합니다."
                )
            told = json.loads(line.recv_bytes(_LONGEST))
        except (OSError, EOFError) as error:
            raise RunbotError("기록이 끝나 답을 받지 못했습니다.") from error
    return Answer(told["done"], tuple(told["lines"]))


def _address() -> str:
    # A pipe has one name for the whole PC, so Runbot's folder goes into it.
    where = hashlib.sha256(str(data_dir().resolve()).casefold().encode()).hexdigest()
    return rf"\\.\pipe\runbot-helper-{where[:16]}"


def _key_file() -> Path:
    return data_dir() / "helper.key"


# On the screen.


def screen_of(page: Page, site: Site) -> tuple[str, Screen]:
    """Return the screen of `site` that is open on `page`, with its name."""
    here = _path(page.url)
    for name, screen in site.screens.items():
        if _path(site.address(screen.path)) == here:
            return name, screen
    raise RunbotError(
        "지금 열린 화면은 허용 목록에 없습니다. 열 수 있는 화면: "
        + _listed(site.screens)
    )


def _path(address: str) -> str:
    return urlsplit(address).path.rstrip("/")


def open_screen(page: Page, site: Site, name: str, *, anew: bool = False) -> None:
    """Take `page` to a screen, by its address, and wait until it is drawn.

    A screen that is open already is left as it is, unless it is wanted
    `anew`, without what was typed or listed there before.
    """
    from playwright.sync_api import Error as BrowserError

    screen = _named(site.screens, name, "화면")
    if not anew and _path(page.url) == _path(site.address(screen.path)):
        return
    parts = [*screen.press.values(), *screen.fill.values()]
    if screen.grid:
        parts.append(screen.grid.header)
    try:
        page.goto(
            site.address(screen.path), timeout=_OPEN_WAIT, wait_until="domcontentloaded"
        )
        drawn = shown(page, site.sign_in.id) if site.sign_in else None
        for part in parts:
            drawn = drawn.or_(shown(page, part)) if drawn else shown(page, part)
        if drawn is not None:
            drawn.first.wait_for(timeout=_OPEN_WAIT)
    except BrowserError:
        raise RunbotError(f"화면 '{name}'을 열지 못했습니다.") from None


def signing_in(page: Page, site: Site) -> bool:
    """Say whether the sign-in form is on the screen."""
    return site.sign_in is not None and shown(page, site.sign_in.id).count() > 0


def fill(page: Page, screen: Screen, name: str, value: str) -> None:
    """Put a value into a field, or choose the option called so.

    An option goes by its words, or by its code, which stays the same in
    every language.
    """
    from playwright.sync_api import Error as BrowserError

    field = _one(page, _named(screen.fill, name, "칸"), name)
    try:
        options: list[list[str]] | None = field.evaluate(_OPTIONS)
        if options is not None:
            labels = [label for label, _ in options]
            codes = [code for _, code in options]
            known = labels if labels.count(value) == 1 else codes
            if not value or known.count(value) != 1:
                raise RunbotError(
                    f"칸 '{name}'에 그런 항목이 없습니다. 있는 항목: "
                    + ", ".join(filter(None, labels[:_MOST]))
                )
            field.select_option(index=known.index(value), timeout=_PRESS_WAIT)
        elif field.evaluate(_KIND) not in ("text", "search", "number", "date", "tel"):
            # Not a password, a file, or a box to tick.
            raise RunbotError(f"칸 '{name}'은 글자를 넣는 칸이 아닙니다.")
        else:
            field.fill(value, timeout=_PRESS_WAIT)
    except BrowserError:
        # What the browser says can quote the value.
        raise RunbotError(f"칸 '{name}'을 채우지 못했습니다.") from None


def press(page: Page, screen: Screen, name: str) -> None:
    """Press a button."""
    _press(_one(page, _named(screen.press, name, "단추"), name), f"단추 '{name}'")


def press_row(page: Page, screen: Screen, number: int) -> None:
    """Press a row of the screen's list, counted from 1 as `read` tells them."""
    grid = screen.grid
    if grid is None or not grid.press_rows:
        raise RunbotError("이 화면의 목록은 줄을 누를 수 없게 되어 있습니다.")
    _, rows = _laid_out(page, grid)
    if not 1 <= number <= len(rows):
        raise RunbotError(f"{number}번 줄이 없습니다. 보이는 줄은 {len(rows)}개입니다.")
    _press(page.locator(grid.cells).nth(rows[number - 1][0].index), f"{number}번 줄")


def _press(target: Locator, what: str) -> None:
    from playwright.sync_api import Error as BrowserError

    try:
        target.click(timeout=_PRESS_WAIT)
    except BrowserError:
        raise RunbotError(
            f"{what}을 누르지 못했습니다. 꺼져 있거나 다른 것에 가려져 있을 수 "
            "있습니다."
        ) from None


def read(page: Page, screen: Screen) -> list[str]:
    """Tell what is on a screen, as far as its settings let it be told."""
    lines = [f"{name}: {text}" for name, text in places(page, screen).items()]
    if screen.grid is None:
        return lines
    names, rows = _laid_out(page, screen.grid)
    lines.append(f"목록: 화면에 그려진 줄 {len(rows)}개 (칸: {', '.join(names)})")
    for number, row in enumerate(rows[:_MOST], start=1):
        told = [f"{cell.column or '?'}={cell.told(screen.grid.values)}" for cell in row]
        lines.append(f"{number}. {' | '.join(told)}")
    if len(rows) > _MOST:
        lines.append(f"… {len(rows) - _MOST}줄은 적지 않았습니다.")
    return lines


def places(page: Page, screen: Screen) -> dict[str, str]:
    """Return what the places of a screen say, or whether they say anything."""
    from playwright.sync_api import Error as BrowserError

    try:
        said = {
            name: _text(page, selector) or EMPTY
            for name, selector in screen.read.items()
        }
        for name, selector in screen.filled.items():
            said[name] = THERE if _text(page, selector) else EMPTY
    except BrowserError:
        raise RunbotError("화면을 읽지 못했습니다.") from None
    return said


def rows(page: Page, screen: Screen) -> list[dict[str, str]]:
    """Return the rows of a screen's list, as far as they may be told."""
    grid = screen.grid
    if grid is None:
        raise RunbotError("이 화면에는 목록(grid)이 설정되어 있지 않습니다.")
    return [
        {cell.column: cell.told(grid.values) for cell in row if cell.column}
        for row in _laid_out(page, grid)[1]
    ]


def _text(page: Page, selector: str) -> str:
    places = shown(page, selector)
    return str(places.first.evaluate(_WORDS)) if places.count() else ""


@dataclass(frozen=True)
class _Cell:
    # Its place among all that the grid's selector for cells matches.
    index: int
    # The words over it, or nothing when no column is exactly over it.
    column: str
    text: str

    def told(self, values: Sequence[str]) -> str:
        if not self.text:
            return EMPTY
        return self.text if self.column and self.column in values else THERE


def _laid_out(page: Page, grid: Grid) -> tuple[list[str], list[list[_Cell]]]:
    """Return a list's columns and its rows, worked out from where the cells are."""
    from playwright.sync_api import Error as BrowserError

    try:
        header, cells = page.evaluate(_LAID_OUT, [grid.header, grid.cells])
    except BrowserError:
        raise RunbotError("목록을 읽지 못했습니다.") from None
    over = sorted((one for one in header if one["seen"]), key=lambda one: one["left"])
    seen = [(index, one) for index, one in enumerate(cells) if one["seen"]]
    seen.sort(key=lambda pair: (pair[1]["top"], pair[1]["left"]))
    rows: list[list[tuple[int, dict[str, Any]]]] = []
    for index, one in seen:
        if rows and abs(rows[-1][0][1]["top"] - one["top"]) <= _NEAR:
            rows[-1].append((index, one))
        else:
            rows.append([(index, one)])
    return (
        [one["text"] for one in over],
        [
            [
                _Cell(index, _over(one, over), one["text"])
                for index, one in sorted(row, key=lambda pair: pair[1]["left"])
            ]
            for row in rows
        ],
    )


def _over(cell: Mapping[str, Any], header: Sequence[Mapping[str, Any]]) -> str:
    """Return the words over a cell, if one column is over it edge to edge.

    A cell that reaches over several columns, or a list caught halfway through
    a move, has none: better to tell too little of a cell than another's.
    """
    fitting = {
        str(one["text"])
        for one in header
        if abs(one["left"] - cell["left"]) <= _NEAR
        and abs(one["right"] - cell["right"]) <= _NEAR
    }
    return fitting.pop() if len(fitting) == 1 else ""


def _one(page: Page, selector: str, name: str) -> Locator:
    """Return the one thing on the screen that `selector` means."""
    from playwright.sync_api import Error as BrowserError

    found = shown(page, selector)
    try:
        # It may still be on its way, right after the screen was opened.
        with contextlib.suppress(BrowserError):
            found.first.wait_for(timeout=_PRESS_WAIT)
        count = found.count()
    except BrowserError:
        raise RunbotError(f"'{name}'의 선택자를 읽을 수 없습니다.") from None
    if count != 1:
        raise RunbotError(
            f"'{name}'에 맞는 것이 화면에 {count}개 보입니다. 하나일 때만 조작합니다."
        )
    return found


def _named[Thing](things: Mapping[str, Thing], name: str, what: str) -> Thing:
    if name not in things:
        raise RunbotError(
            f"{what} '{name}'은 허용 목록에 없습니다. 있는 {what}: {_listed(things)}"
        )
    return things[name]


def _listed(names: Mapping[str, object]) -> str:
    return ", ".join(names) or "없음"
