"""Sites Runbot can sign in to, sweep and record, as a settings file describes them.

A site is one web app in one environment. Its table says where the app is and
how to recognise the parts of its pages that Runbot works with. Each part is
given as a selector, the way Playwright reads them, so describing a new site
takes no code.
"""

import os
import re
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from runbot.errors import RunbotError

_SITE = (
    "like",
    "url",
    "auto_login",
    "portal",
    "start",
    "sign_in",
    "sign_out",
    "sweep",
    "record",
    "modes",
    "helper",
    "screens",
)
_SIGN_IN = ("id", "password", "submit", "signed_in", "rejected", "needs_code")
_SIGN_OUT = ("open", "confirm")
_SWEEP = ("busy", "error", "label_files", "label_pattern")
_RECORD = (
    "messages",
    "leave_out",
    "answers",
    "code_fields",
    "no_photo",
    "no_photo_showing",
)
_MODE = ("cookies", "local_storage", "shown_by")
_SCREEN = ("path", "press", "fill", "read", "filled", "grid")
_GRID = ("header", "cells", "values", "press_rows", "times")


@dataclass(frozen=True)
class SignIn:
    """The sign-in form of a site and the ways an attempt can turn out."""

    id: str
    password: str
    submit: str
    # Seen only while someone is signed in.
    signed_in: str
    # Where the site says that it refused, and where it asks for a one-time code.
    rejected: str | None = None
    needs_code: str | None = None


@dataclass(frozen=True)
class SignOut:
    """The control that signs out, and the one that confirms it if the site asks."""

    open: str
    confirm: str | None = None


@dataclass(frozen=True)
class Mode:
    """A way a site can look, such as dark or English, and what switches it on."""

    cookies: Mapping[str, str] = field(default_factory=dict)
    local_storage: Mapping[str, str] = field(default_factory=dict)
    # On a page only while the mode is on: the proof that it took hold.
    shown_by: str | None = None


@dataclass(frozen=True)
class SweepSettings:
    """What a sweep has to know about a site's screens."""

    # Seen while a screen is still loading.
    busy: str | None = None
    # Seen on the screen a site shows in place of one it would not open.
    error: str | None = None
    label_files: tuple[Path, ...] = ()
    label_pattern: str | None = None


@dataclass(frozen=True)
class RecordSettings:
    """What a recording has to know about a site.

    The paths are told by a pattern, held against the path of an address
    without its host or what follows a `?`.
    """

    # Where the site shows a message: a notice, or a window that asks to
    # confirm. Plain CSS, because the page itself keeps watch on these.
    messages: tuple[str, ...] = ()
    # Requests of which nothing at all is kept: signing in, changing a password.
    leave_out: re.Pattern[str] | None = None
    # Requests whose answer is read, for the rows it lists and the message it names.
    answers: re.Pattern[str] | None = None
    # The fields of an answer that say which message it carries.
    code_fields: tuple[str, ...] = ()
    # Screens that are never photographed.
    no_photo: re.Pattern[str] | None = None
    # What makes a screen one not to photograph for as long as it shows, for
    # a screen that has no address of its own to tell it by.
    no_photo_showing: tuple[str, ...] = ()


@dataclass(frozen=True)
class Grid:
    """The list on a screen, drawn as cells that only their places put in rows.

    Plain CSS, because the page itself is asked for all the cells at once.
    """

    header: str
    cells: str
    # The columns, by the words over them, whose values a helper may be told.
    # Of any other it is told whether a cell has something in it.
    values: tuple[str, ...] = ()
    # Whether a helper may press a row of it.
    press_rows: bool = False
    # How a column writes a time, the way `strptime` reads it. In UTC.
    times: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class Screen:
    """What a helper may do on one screen, each thing by a name of its own.

    A helper is another program that works the app during a recording (see
    helper.py). It gives a name from here and never a selector, so what is
    not written down cannot be reached.
    """

    # Within the site, as `Site.address` takes it.
    path: str
    press: Mapping[str, str] = field(default_factory=dict)
    fill: Mapping[str, str] = field(default_factory=dict)
    # Places whose text a helper may be told, and places of which it is told
    # only whether there is something in them.
    read: Mapping[str, str] = field(default_factory=dict)
    filled: Mapping[str, str] = field(default_factory=dict)
    grid: Grid | None = None


@dataclass(frozen=True)
class Site:
    """One web app in one environment."""

    name: str
    url: str
    # Off unless the site's own table switches it on.
    auto_login: bool = False
    # What a scenario workbook calls this site where it says which one a step
    # is done on.
    portal: str = ""
    start: str = ""
    sign_in: SignIn | None = None
    sign_out: SignOut | None = None
    modes: Mapping[str, Mode] = field(default_factory=dict)
    sweep: SweepSettings = field(default_factory=SweepSettings)
    # None until the site's own table describes it: nothing is recorded on a
    # guess of where a site signs people in.
    record: RecordSettings | None = None
    # Whether a helper may work the site at all. Like `auto_login`, off unless
    # the site's own table switches it on.
    helper: bool = False
    # The screens a helper may work, by name.
    screens: Mapping[str, Screen] = field(default_factory=dict)

    def address(self, path: str) -> str:
        """Return the full address of `path`, which must be a page of this site.

        `path` is a full address, a path from the top of the host (`/app/main`),
        or a path within the site (`main`).
        """
        if path.startswith(("http://", "https://")):
            full = path
        elif path.startswith("/"):
            host = urlsplit(self.url)
            full = f"{host.scheme}://{host.netloc}{path}"
        else:
            full = f"{self.url}/{path}" if path else self.url
        if not self.holds(full):
            raise RunbotError(f"사이트 '{self.name}' 밖의 주소입니다: {full}")
        return full

    def holds(self, address: str) -> bool:
        """Say whether `address` is a page of this site."""
        mine, theirs = urlsplit(self.url), urlsplit(address)
        if (mine.scheme, mine.netloc.lower()) != (theirs.scheme, theirs.netloc.lower()):
            return False
        return theirs.path == mine.path or theirs.path.startswith(f"{mine.path}/")


def settings_file() -> Path:
    """Return the file that describes the sites.

    It names internal addresses and page structure, so it sits in the project
    folder but is kept out of Git. `RUNBOT_SITES` points somewhere else.
    """
    chosen = os.environ.get("RUNBOT_SITES")
    return Path(chosen) if chosen else Path(__file__).parents[2] / "sites.toml"


def find(name: str) -> Site:
    """Return the site called `name`."""
    tables = _tables()
    if name not in tables:
        known = ", ".join(sorted(tables)) or "없음"
        raise RunbotError(
            f"사이트 '{name}': {settings_file()}에 없습니다. 있는 사이트: {known}"
        )
    return _site(name, _resolved(name, tables, ()))


def mode_of(site: Site, name: str) -> Mode:
    """Return the mode of `site` called `name`."""
    if name not in site.modes:
        known = ", ".join(sorted(site.modes)) or "없음"
        raise RunbotError(
            f"사이트 '{site.name}': '{name}' 모드가 설정에 없습니다. 있는 모드: {known}"
        )
    return site.modes[name]


def names() -> list[str]:
    """Return the name of every site in the settings file."""
    return sorted(_tables())


def _tables() -> dict[str, dict[str, Any]]:
    path = settings_file()
    try:
        with path.open("rb") as file:
            tables = tomllib.load(file)
    except FileNotFoundError:
        raise RunbotError(
            f"사이트 설정 파일이 없습니다: {path}. "
            "sites.example.toml을 복사해 만드세요."
        ) from None
    except (OSError, ValueError) as error:
        raise RunbotError(f"{path}: 읽을 수 없습니다. {error}") from error
    for name, values in tables.items():
        if not isinstance(values, dict):
            raise RunbotError(f"{path}: '{name}'은 사이트([{name}])가 아닙니다.")
    return tables


def _resolved(
    name: str, tables: Mapping[str, dict[str, Any]], seen: tuple[str, ...]
) -> dict[str, Any]:
    """Return a site's table laid over the table it says it is `like`."""
    own = tables[name]
    model = own.get("like")
    if model is None:
        return dict(own)
    if not isinstance(model, str) or model not in tables:
        raise RunbotError(f"사이트 '{name}': like가 가리키는 '{model}'이 없습니다.")
    if model in (*seen, name):
        raise RunbotError(f"사이트 '{name}': like가 돌아서 자신을 가리킵니다.")
    merged = _laid_over(_resolved(model, tables, (*seen, name)), own)
    # Where a site is, which portal it is, and whether it may be signed in to
    # automatically or worked by a helper, is never taken from another site:
    # each one has to say so itself.
    for key in ("url", "auto_login", "portal", "helper"):
        merged.pop(key, None)
        if key in own:
            merged[key] = own[key]
    return merged


def _laid_over(under: dict[str, Any], over: Mapping[str, Any]) -> dict[str, Any]:
    merged = dict(under)
    for key, value in over.items():
        below = merged.get(key)
        if isinstance(value, dict) and isinstance(below, dict):
            merged[key] = _laid_over(below, value)
        else:
            merged[key] = value
    return merged


class _Table:
    """One table of the settings file, read with the checks a typo calls for."""

    def __init__(self, where: str, values: object, allowed: tuple[str, ...]) -> None:
        if not isinstance(values, dict):
            raise RunbotError(f"{where}: 표로 적어야 합니다.")
        unknown = sorted(set(values) - set(allowed))
        if unknown:
            raise RunbotError(
                f"{where}: 모르는 항목 {', '.join(unknown)}. "
                f"쓸 수 있는 항목: {', '.join(allowed)}"
            )
        self.where = where
        self.values: dict[str, Any] = values

    def text(self, key: str) -> str | None:
        value = self.values.get(key)
        if value is not None and not (isinstance(value, str) and value):
            raise RunbotError(f"{self.where}: {key}은 비어 있지 않은 글자여야 합니다.")
        return value

    def need(self, key: str) -> str:
        value = self.text(key)
        if value is None:
            raise RunbotError(f"{self.where}: {key}이 없습니다.")
        return value

    def flag(self, key: str) -> bool:
        value = self.values.get(key, False)
        if not isinstance(value, bool):
            raise RunbotError(f"{self.where}: {key}은 true 또는 false여야 합니다.")
        return value

    def texts(self, key: str) -> list[str]:
        value = self.values.get(key, [])
        if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
            raise RunbotError(f"{self.where}: {key}은 글자의 목록이어야 합니다.")
        return value

    def pattern(self, key: str) -> re.Pattern[str] | None:
        value = self.text(key)
        if value is None:
            return None
        try:
            return re.compile(value)
        except re.error as error:
            raise RunbotError(
                f"{self.where}: {key}이 정규식이 아닙니다. {error}"
            ) from error

    def pairs(self, key: str) -> dict[str, str]:
        value = self.values.get(key, {})
        if not isinstance(value, dict) or not all(
            isinstance(v, str) for v in value.values()
        ):
            raise RunbotError(f'{self.where}: {key}은 이름 = "값"의 표여야 합니다.')
        return value

    def part(self, key: str, allowed: tuple[str, ...]) -> _Table | None:
        if key not in self.values:
            return None
        return _Table(f"{self.where}의 {key}", self.values[key], allowed)


def _site(name: str, values: dict[str, Any]) -> Site:
    where = f"사이트 '{name}'"
    table = _Table(where, values, _SITE)
    url = table.need("url").rstrip("/")
    host = urlsplit(url)
    if host.scheme not in ("http", "https") or not host.hostname:
        raise RunbotError(f"{where}: url은 http:// 또는 https://로 시작해야 합니다.")
    listed = values.get("modes", {})
    modes = _Table(
        f"{where}의 modes", listed, tuple(listed) if isinstance(listed, dict) else ()
    )
    drawn = values.get("screens", {})
    screens = _Table(
        f"{where}의 screens", drawn, tuple(drawn) if isinstance(drawn, dict) else ()
    )
    return Site(
        name=name,
        url=url,
        auto_login=table.flag("auto_login"),
        portal=table.text("portal") or "",
        start=table.text("start") or "",
        sign_in=_sign_in(table.part("sign_in", _SIGN_IN)),
        sign_out=_sign_out(table.part("sign_out", _SIGN_OUT)),
        modes={mode: _mode(modes.part(mode, _MODE)) for mode in modes.values},
        sweep=_sweep(table.part("sweep", _SWEEP)),
        record=_record(table.part("record", _RECORD)),
        helper=table.flag("helper"),
        screens={name: _screen(screens.part(name, _SCREEN)) for name in screens.values},
    )


def _sign_in(table: _Table | None) -> SignIn | None:
    if table is None:
        return None
    return SignIn(
        id=table.need("id"),
        password=table.need("password"),
        submit=table.need("submit"),
        signed_in=table.need("signed_in"),
        rejected=table.text("rejected"),
        needs_code=table.text("needs_code"),
    )


def _sign_out(table: _Table | None) -> SignOut | None:
    if table is None:
        return None
    return SignOut(open=table.need("open"), confirm=table.text("confirm"))


def _mode(table: _Table | None) -> Mode:
    assert table is not None
    return Mode(
        cookies=table.pairs("cookies"),
        local_storage=table.pairs("local_storage"),
        shown_by=table.text("shown_by"),
    )


def _sweep(table: _Table | None) -> SweepSettings:
    if table is None:
        return SweepSettings()
    pattern = table.text("label_pattern")
    if pattern:
        try:
            re.compile(pattern)
        except re.error as error:
            raise RunbotError(
                f"{table.where}: label_pattern이 정규식이 아닙니다. {error}"
            ) from error
    return SweepSettings(
        busy=table.text("busy"),
        error=table.text("error"),
        label_files=tuple(Path(file) for file in table.texts("label_files")),
        label_pattern=pattern,
    )


def _record(table: _Table | None) -> RecordSettings | None:
    if table is None:
        return None
    return RecordSettings(
        messages=tuple(table.texts("messages")),
        leave_out=table.pattern("leave_out"),
        answers=table.pattern("answers"),
        code_fields=tuple(table.texts("code_fields")),
        no_photo=table.pattern("no_photo"),
        no_photo_showing=tuple(table.texts("no_photo_showing")),
    )


def _screen(table: _Table | None) -> Screen:
    assert table is not None
    grid = table.part("grid", _GRID)
    return Screen(
        path=table.need("path"),
        press=table.pairs("press"),
        fill=table.pairs("fill"),
        read=table.pairs("read"),
        filled=table.pairs("filled"),
        grid=Grid(
            header=grid.need("header"),
            cells=grid.need("cells"),
            values=tuple(grid.texts("values")),
            press_rows=grid.flag("press_rows"),
            times=grid.pairs("times"),
        )
        if grid
        else None,
    )
