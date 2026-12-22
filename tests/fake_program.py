"""A tiny native Windows program that stands in for a real one in tests.

It is a ledger: text boxes labelled 이름 and 금액, a disabled box labelled 비고, a
button 추가 that appends the two values as a row to a list, and a button 검사
that does nothing. The 금액 box keeps digits only, as programs that clean their
input do. It records its rows and the text in its boxes to a JSON file, so a
test can check what the program itself received.

It never takes the keyboard focus and sits in a corner of the screen.

Usage: fake_program.py <window title> <state file> <seed rows as JSON> [extras]
"extras" adds a second list and a plain list box to the window.
"""

import contextlib
import json
import sys
import time
from pathlib import Path

import commctrl
import win32api
import win32con
import win32gui
from win32gui_struct import PackLVCOLUMN, PackLVITEM

ID_NAME, ID_AMOUNT, ID_NOTE, ID_ADD, ID_CHECK = 101, 102, 103, 111, 112
ID_LEDGER, ID_CODES, ID_PLAIN = 104, 105, 106


class Ledger:
    def __init__(
        self, title: str, state_file: Path, seed: list[list[str]], extras: bool
    ) -> None:
        self.state_file = state_file
        self.rows: list[list[str]] = []
        win32gui.InitCommonControls()
        self.instance = win32api.GetModuleHandle(None)

        window_class = win32gui.WNDCLASS()
        window_class.hInstance = self.instance
        window_class.lpszClassName = "RunbotFakeProgram"
        window_class.hbrBackground = win32con.COLOR_BTNFACE + 1
        window_class.hCursor = win32gui.LoadCursor(0, win32con.IDC_ARROW)
        window_class.lpfnWndProc = {
            win32con.WM_COMMAND: self.on_command,
            win32con.WM_DESTROY: self.on_destroy,
        }
        width, height = 340, 480 if extras else 330
        self.window = win32gui.CreateWindowEx(
            win32con.WS_EX_NOACTIVATE | win32con.WS_EX_TOOLWINDOW,
            win32gui.RegisterClass(window_class),
            title,
            win32con.WS_OVERLAPPED | win32con.WS_CAPTION | win32con.WS_SYSMENU,
            win32api.GetSystemMetrics(win32con.SM_CXSCREEN) - width - 20,
            win32api.GetSystemMetrics(win32con.SM_CYSCREEN) - height - 80,
            width,
            height,
            0,
            0,
            self.instance,
            None,
        )

        box = win32con.WS_BORDER | win32con.WS_TABSTOP | win32con.ES_AUTOHSCROLL
        button = win32con.WS_TABSTOP | win32con.BS_PUSHBUTTON
        self.control("STATIC", "이름", 0, (10, 12, 50, 20), 201)
        self.name = self.control("EDIT", "", box, (65, 10, 150, 22), ID_NAME)
        self.control("STATIC", "금액", 0, (10, 42, 50, 20), 202)
        self.amount = self.control("EDIT", "", box, (65, 40, 150, 22), ID_AMOUNT)
        self.control("STATIC", "비고", 0, (10, 72, 50, 20), 203)
        self.control("EDIT", "", box | win32con.WS_DISABLED, (65, 70, 150, 22), ID_NOTE)
        self.control("BUTTON", "추가", button, (230, 10, 80, 22), ID_ADD)
        self.control("BUTTON", "검사", button, (230, 40, 80, 22), ID_CHECK)
        self.ledger = self.list_view(ID_LEDGER, (10, 105, 300, 170), ["이름", "금액"])
        for row in seed:
            self.append(self.ledger, len(self.rows), row)
            self.rows.append(row)
        if extras:
            codes = self.list_view(ID_CODES, (10, 285, 145, 140), ["코드"])
            self.append(codes, 0, ["A1"])
            self.append(codes, 1, ["B2"])
            plain = self.control(
                "LISTBOX", "", win32con.WS_BORDER, (165, 285, 145, 140), ID_PLAIN
            )
            win32gui.SendMessage(plain, win32con.LB_ADDSTRING, 0, "하나")

        self.save()
        win32gui.ShowWindow(self.window, win32con.SW_SHOWNOACTIVATE)

    def control(
        self,
        kind: str,
        text: str,
        style: int,
        box: tuple[int, int, int, int],
        control_id: int,
    ) -> int:
        return win32gui.CreateWindowEx(
            0,
            kind,
            text,
            win32con.WS_CHILD | win32con.WS_VISIBLE | style,
            *box,
            self.window,
            control_id,
            self.instance,
            None,
        )

    def list_view(
        self, control_id: int, box: tuple[int, int, int, int], headings: list[str]
    ) -> int:
        view = self.control(
            "SysListView32",
            "",
            win32con.WS_BORDER | commctrl.LVS_REPORT,
            box,
            control_id,
        )
        for index, heading in enumerate(headings):
            column, _keep = PackLVCOLUMN(
                fmt=commctrl.LVCFMT_LEFT, cx=130, text=heading, subItem=index
            )
            win32gui.SendMessage(view, commctrl.LVM_INSERTCOLUMNW, index, column)
        return view

    def append(self, view: int, index: int, cells: list[str]) -> None:
        item, _keep = PackLVITEM(item=index, subItem=0, text=cells[0])
        win32gui.SendMessage(view, commctrl.LVM_INSERTITEMW, 0, item)
        for column in range(1, len(cells)):
            item, _keep = PackLVITEM(item=index, subItem=column, text=cells[column])
            win32gui.SendMessage(view, commctrl.LVM_SETITEMW, 0, item)

    def save(self) -> None:
        state = {
            "rows": self.rows,
            "fields": {
                "이름": win32gui.GetWindowText(self.name),
                "금액": win32gui.GetWindowText(self.amount),
            },
        }
        fresh = self.state_file.with_suffix(".new")
        fresh.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
        for _attempt in range(100):
            # A reader may hold the file open for an instant; replacing it then fails.
            with contextlib.suppress(PermissionError):
                fresh.replace(self.state_file)
                return
            time.sleep(0.01)

    def on_command(self, hwnd: int, message: int, wparam: int, lparam: int) -> int:
        control_id, event = win32api.LOWORD(wparam), win32api.HIWORD(wparam)
        if control_id == ID_ADD and event == win32con.BN_CLICKED:
            row = [
                win32gui.GetWindowText(self.name),
                win32gui.GetWindowText(self.amount),
            ]
            self.append(self.ledger, len(self.rows), row)
            self.rows.append(row)
            self.save()
            win32gui.SetWindowText(self.name, "")
            win32gui.SetWindowText(self.amount, "")
        elif control_id in (ID_NAME, ID_AMOUNT) and event == win32con.EN_CHANGE:
            typed = win32gui.GetWindowText(self.amount)
            digits = "".join(character for character in typed if character.isdigit())
            if digits != typed:
                win32gui.SetWindowText(self.amount, digits)
            self.save()
        return 0

    def on_destroy(self, hwnd: int, message: int, wparam: int, lparam: int) -> int:
        win32gui.PostQuitMessage(0)
        return 0


if __name__ == "__main__":
    Ledger(
        sys.argv[1],
        Path(sys.argv[2]),
        json.loads(sys.argv[3]),
        extras=sys.argv[4:] == ["extras"],
    )
    print("ready", flush=True)
    win32gui.PumpMessages()
