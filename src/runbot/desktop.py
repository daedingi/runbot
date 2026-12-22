"""Desktop automation base: reads and fills the controls of a running Windows program.

Everything here works on controls directly: set a box's value, press a button,
read a list. Nothing moves the real mouse or types on the real keyboard.
"""

import functools
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from ctypes import COMError
from dataclasses import dataclass
from typing import Any

from runbot.errors import RunbotError

_TABLE_KINDS = ("List", "DataGrid", "Table")
_NOTHING_TO_READ = (
    "이 창에서 아무것도 읽을 수 없습니다. "
    "창이 닫혔거나 읽기를 허용하지 않는 프로그램입니다."
)


def _explain_refusal[**P, R](function: Callable[P, R]) -> Callable[P, R]:
    """Report a program's refusal to be read as one line instead of a traceback."""

    @functools.wraps(function)
    def run(*args: P.args, **kwargs: P.kwargs) -> R:
        try:
            return function(*args, **kwargs)
        except COMError as error:
            raise RunbotError(
                "프로그램이 요청을 거부했습니다"
                f"({type(error).__name__}: {error.text or error.hresult}). "
                "아직 지원하지 않는 방식의 프로그램일 수 있습니다."
            ) from error

    return run


@dataclass(frozen=True)
class Form:
    """The input boxes and the button of one window, checked and ready to fill."""

    fields: Mapping[str, Any]
    button: Any


def find_window(title: str) -> Any:
    """Return the one open window whose title is `title`, or else contains it."""
    if not title:
        raise RunbotError("창 제목을 적어 주세요.")
    # Imported here so that commands which never touch a window start fast.
    import win32gui
    from pywinauto.controls.uiawrapper import UIAWrapper
    from pywinauto.uia_element_info import UIAElementInfo

    # Only titles are read here, so other programs' windows are left alone.
    titles: dict[int, str] = {}

    def collect(handle: int, _extra: object) -> bool:
        if win32gui.IsWindowVisible(handle) and win32gui.GetWindowText(handle):
            titles[handle] = win32gui.GetWindowText(handle)
        return True

    win32gui.EnumWindows(collect, None)
    matches = [handle for handle, text in titles.items() if text == title]
    matches = matches or [handle for handle, text in titles.items() if title in text]
    if not matches:
        raise RunbotError(
            f"'{title}' 창을 찾을 수 없습니다. 창이 열려 있는지 확인하세요."
        )
    if len(matches) > 1:
        names = ", ".join(f"'{titles[handle]}'" for handle in matches)
        raise RunbotError(f"'{title}'에 맞는 창이 여러 개입니다: {names}")
    return UIAWrapper(UIAElementInfo(matches[0]))


@_explain_refusal
def describe(window: Any) -> list[str]:
    """List a window's controls, indented by depth, with what addresses each one."""
    lines: list[str] = []

    def walk(element: Any, depth: int) -> None:
        lines.append("  " * depth + _label(element))
        for child in element.children():
            walk(child, depth + 1)

    walk(window, 0)
    if len(lines) == 1:
        raise RunbotError(_NOTHING_TO_READ)
    return lines


@_explain_refusal
def read_table(window: Any, table: str | None = None) -> list[list[str]]:
    """Return the header and the rows of a table in `window`.

    `table` is the table's name or id, needed only when the window has several.
    """
    control = _pick(_controls(window), _TABLE_KINDS, table, "표")
    kind = str(control.element_info.class_name)
    if kind != "SysListView32":
        raise RunbotError(
            "아직 읽을 수 없는 표 형식입니다: "
            f"{kind or control.element_info.control_type}"
        )
    from pywinauto.controls.common_controls import ListViewWrapper

    view = ListViewWrapper(control.handle)
    header = [str(column["text"]) for column in view.columns()]
    rows = [
        [str(view.get_item(row, column).text()) for column in range(len(header))]
        for row in range(view.item_count())
    ]
    return [header, *rows]


@_explain_refusal
def find_form(window: Any, field_names: Sequence[str], press: str) -> Form:
    """Check that `window` has each named input box and the button, and return them.

    Boxes and the button are addressed by name or id. Nothing is typed.
    """
    controls = _controls(window)
    fields = {name: _pick(controls, ("Edit",), name, "입력란") for name in field_names}
    for name, field in fields.items():
        if not field.is_enabled():
            raise RunbotError(f"입력란 '{name}': 지금은 입력할 수 없는 상태입니다.")
    return Form(fields, _pick(controls, ("Button",), press, "버튼"))


def fill(form: Form, rows: Iterable[Mapping[str, str]], *, timeout: float = 5.0) -> int:
    """Enter each row into the form, pressing its button after each one.

    Returns how many rows went in. Stops at the first row that fails, and the
    error says which row that was, so the rest can be entered later.
    """
    from pywinauto.uia_defines import NoPatternInterfaceError

    done = 0
    for number, row in enumerate(rows, start=1):
        try:
            _enter(form, row, timeout)
        except RunbotError as error:
            raise RunbotError(_stopped(number, done, str(error))) from error
        except (COMError, NoPatternInterfaceError) as error:
            reason = "프로그램의 입력란이나 버튼이 응답하지 않습니다."
            raise RunbotError(_stopped(number, done, reason)) from error
        done += 1
    return done


def _enter(form: Form, row: Mapping[str, str], timeout: float) -> None:
    if not any(row.values()):
        raise RunbotError("값이 모두 비어 있는 행입니다.")
    for name, value in row.items():
        box = form.fields[name].iface_value
        box.SetValue(value)
        shown = str(box.CurrentValue)
        if shown != value:
            raise RunbotError(
                f"입력란 '{name}': 넣은 값 '{value}', 프로그램이 바꾼 값 '{shown}'. "
                "값이 달라 버튼을 누르지 않았습니다."
            )
    form.button.iface_invoke.Invoke()

    # A press can return before the program has handled it. Entering the next
    # row then would overwrite this one, so wait until the program changes a
    # box again (programs usually clear them) before going on.
    entered = [
        (form.fields[name].iface_value, value) for name, value in row.items() if value
    ]
    deadline = time.monotonic() + timeout
    while all(str(box.CurrentValue) == value for box, value in entered):
        if time.monotonic() > deadline:
            raise RunbotError(
                "버튼을 눌렀지만 프로그램이 입력란을 비우지 않았습니다. "
                "이 행이 들어갔는지 확인하세요."
            )
        time.sleep(0.05)


def _controls(window: Any) -> list[Any]:
    """Return every control in a window; a window that shows none cannot be used."""
    controls: list[Any] = window.descendants()
    if not controls:
        # A closed program leaves an empty shell behind rather than an error.
        raise RunbotError(_NOTHING_TO_READ)
    return controls


def _stopped(number: int, done: int, reason: str) -> str:
    return f"{number}번째 행에서 멈췄습니다({done}행까지 입력됨). {reason}"


def _pick(
    controls: Sequence[Any], kinds: Sequence[str], key: str | None, what: str
) -> Any:
    """Return the one control of the given kinds that `key` names; never guess."""
    candidates = [c for c in controls if c.element_info.control_type in kinds]
    if key is None:
        matches = candidates
    else:
        matches = [
            c
            for c in candidates
            if key in (c.element_info.name, c.element_info.automation_id)
        ]
    if len(matches) == 1:
        return matches[0]
    if not candidates:
        raise RunbotError(f"{what}: 이 창에 없습니다.")
    listing = "\n".join(f"  {_label(control)}" for control in matches or candidates)
    if matches:
        raise RunbotError(
            f"{what}: 여러 개가 맞습니다. 이름이나 id로 하나를 고르세요.\n{listing}"
        )
    raise RunbotError(
        f"{what}: '{key}'에 맞는 것이 없습니다. 이 창에 있는 것:\n{listing}"
    )


def _label(element: Any) -> str:
    info = element.element_info
    return (
        f'{info.control_type} "{info.name}" '
        f"id={info.automation_id} class={info.class_name}"
    )
