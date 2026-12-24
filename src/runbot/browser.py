"""Browser automation base: drives the installed browser with a profile Runbot owns."""

import contextlib
import ctypes
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING

from runbot.errors import RunbotError
from runbot.home import data_dir

if TYPE_CHECKING:
    from playwright.sync_api import Browser, Download, Locator, Page

DEFAULT_CHANNEL = "msedge"

# Tables a person can see: real <table> elements, and ones built from other
# elements that declare themselves a table or grid.
_TABLES = (
    "table:visible:not([role=presentation]):not([role=none]), "
    "[role=table]:visible, [role=grid]:visible"
)
# A table's name is its label or, failing that, its caption.
_TABLE_NAMES = """elements => elements.map(element => {
    const labelledBy = (element.getAttribute("aria-labelledby") || "").split(/\\s+/)
        .map(id => document.getElementById(id)).filter(Boolean)
        .map(node => node.innerText).join(" ");
    const caption = element.caption ? element.caption.innerText : "";
    return (element.getAttribute("aria-label") || labelledBy || caption).trim();
})"""
_TABLE_CELLS = """element => {
    const text = node => node.innerText.replace(/\\s+/g, " ").trim();
    if (element instanceof HTMLTableElement) {
        return Array.from(element.rows, row => Array.from(row.cells, text));
    }
    const cells = "[role=columnheader], [role=rowheader], [role=cell], [role=gridcell]";
    return Array.from(element.querySelectorAll("[role=row]"), row =>
        Array.from(row.querySelectorAll(cells), text));
}"""


def default_profile_dir(channel: str = DEFAULT_CHANNEL) -> Path:
    """Return the folder that holds Runbot's browser profile for `channel`.

    The profile contains login cookies, so it lives outside the project and can
    never be committed. Each browser gets its own folder so that one browser
    never opens a profile written by another.
    """
    return data_dir() / "browser-profiles" / channel


@contextmanager
def open_browser(
    *, channel: str = DEFAULT_CHANNEL, headless: bool = True
) -> Iterator[Page]:
    """Open the installed browser with Runbot's profile and yield its tab.

    The profile keeps cookies between runs, so a site stays logged in after one
    manual login (`runbot browser login`). It is separate from the profile the
    person browses with every day.
    """
    # Imported here so that commands which never open a browser start fast.
    from playwright.sync_api import sync_playwright

    with sync_playwright() as playwright:
        context = playwright.chromium.launch_persistent_context(
            default_profile_dir(channel), channel=channel, headless=headless
        )
        try:
            yield context.pages[0]
        finally:
            context.close()


@contextmanager
def open_unsigned(
    *, channel: str = DEFAULT_CHANNEL, headless: bool = True
) -> Iterator[Browser]:
    """Open the installed browser with no profile at all, and yield the browser.

    Nobody is signed in to anything in it. Each set of windows made in it
    (`new_context()`) has cookies of its own, apart from every other set's,
    and what a set learns is held in memory until the browser closes: no
    sign-in is left on disk. Runbot's own profile is not touched.

    Ctrl+C at the terminal does not reach this browser. Whoever opened it
    hears the Ctrl+C and can still use the browser to wind up, as to sign
    out, before the block ends and closes it.
    """
    # Imported here so that commands which never open a browser start fast.
    from playwright.sync_api import sync_playwright

    with contextlib.ExitStack() as opened:
        with _born_deaf_to_ctrl_c():
            playwright = opened.enter_context(sync_playwright())
            engine = playwright.chromium.launch(channel=channel, headless=headless)
        try:
            yield engine
        finally:
            engine.close()


def raise_front(engine: Browser) -> None:
    """Put the browser's front window above the windows of every other program.

    The browser puts its own windows in order when it is asked to, but Windows
    lets no program in the background step in front of the one a person is
    typing in. It does let a window be laid on top without the keyboard: what
    the person types goes on to where it went before.

    A browser without windows on the screen, or gone, is left alone.
    """
    # Imported here so that commands which never open a browser start fast.
    import pywintypes
    import win32con
    import win32gui
    import win32process
    from playwright.sync_api import Error as BrowserError

    try:
        session = engine.new_browser_cdp_session()
        told = session.send("SystemInfo.getProcessInfo")
        session.detach()
    except BrowserError:
        return
    process = next(one["id"] for one in told["processInfo"] if one["type"] == "browser")
    windows: list[int] = []

    def collect(handle: int, _: object) -> None:
        if (
            win32gui.IsWindowVisible(handle)
            and win32process.GetWindowThreadProcessId(handle)[1] == process
            and (win32gui.GetClassName(handle) or "").startswith("Chrome_WidgetWin")
        ):
            windows.append(handle)

    # A window can go while it is looked at, and one left behind is no
    # reason to end what the person is in the middle of.
    with contextlib.suppress(pywintypes.error):
        # From the front to the back.
        win32gui.EnumWindows(collect, None)
        if not windows:
            return
        still = win32con.SWP_NOMOVE | win32con.SWP_NOSIZE | win32con.SWP_NOACTIVATE
        # On top of everything, and then no longer kept there: it stays where
        # it is until the person puts another window in front.
        for place in (win32con.HWND_TOPMOST, win32con.HWND_NOTOPMOST):
            win32gui.SetWindowPos(windows[0], place, 0, 0, 0, 0, still)


@contextmanager
def _born_deaf_to_ctrl_c() -> Iterator[None]:
    """Have the programs started inside the block never hear Ctrl+C.

    A console sends Ctrl+C to every program attached to it, and the program
    that drives the browser answers by closing the browser. Whether a
    program is sent Ctrl+C at all is settled when it starts: it takes over
    what the program starting it has set at that moment.
    """
    # Asked of Windows itself: no handler, and a yes, is how a program says
    # that Ctrl+C is not for it or for the programs it starts.
    console = ctypes.windll.kernel32
    console.SetConsoleCtrlHandler(None, True)
    try:
        yield
    finally:
        # This program hears Ctrl+C again; one that was started deaf to it
        # itself, which a command a person runs at a terminal is not, would
        # hear it from here on too.
        console.SetConsoleCtrlHandler(None, False)


def shown(page: Page, selector: str) -> Locator:
    """Return what `selector` matches on the page that a person can see.

    Pages keep much that is hidden: a menu not yet opened, a form behind the
    one in front. Asking for the visible ones keeps those out of the way.
    """
    return page.locator(selector).filter(visible=True)


def read_table(
    page: Page, table: str | None = None, *, timeout: float = 10.0
) -> list[list[str]]:
    """Return the rows of a table on the page as text, header row first.

    `table` is the table's name (its caption or label), needed only when the
    page shows several. Pages often draw a table first and fetch its rows
    afterwards, so this waits for the page to stop loading before it reads.
    """
    from playwright.sync_api import TimeoutError as StillLoading

    # A page that keeps talking to its server never goes quiet; read it anyway.
    with contextlib.suppress(StillLoading):
        page.wait_for_load_state("networkidle", timeout=timeout * 1000)

    tables = page.locator(_TABLES)
    names: list[str] = tables.evaluate_all(_TABLE_NAMES)
    wanted = [
        index for index, name in enumerate(names) if table is None or name == table
    ]
    if len(wanted) != 1:
        raise RunbotError(_which_table(names, table, found=len(wanted)))
    rows: list[list[str]] = tables.nth(wanted[0]).evaluate(_TABLE_CELLS)
    if not rows:
        raise RunbotError("표에 행이 없습니다.")
    return rows


def _which_table(names: list[str], table: str | None, *, found: int) -> str:
    if not names:
        return "표: 이 페이지에 없습니다. 로그인이 필요한 페이지라면 먼저 로그인하세요."
    listing = "\n".join(f"  {name or '(이름 없음)'}" for name in names)
    if table is None:
        return f"표: 여러 개가 있습니다. 읽을 표의 이름을 지정하세요.\n{listing}"
    if found:
        return f"표: '{table}'이라는 이름이 여러 개입니다."
    return f"표: '{table}'에 맞는 것이 없습니다. 이 페이지에 있는 표:\n{listing}"


def save_download(download: Download, folder: Path) -> Path:
    """Keep a downloaded file in `folder` under the name the site gave it.

    The browser deletes its own copy when it closes, so a download that is not
    saved is lost.
    """
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / download.suggested_filename
    download.save_as(target)
    return target
