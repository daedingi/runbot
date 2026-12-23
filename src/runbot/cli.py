"""Command line for Runbot: `runbot <command>`.

The modules imported here load their automation libraries only when used, so
each command starts without paying for the others.
"""

import argparse
import csv
import getpass
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from runbot import accounts, browser, csvfile, desktop, signin, sites, sweep
from runbot.errors import RunbotError

Handler = Callable[[argparse.Namespace], int]


def main(argv: Sequence[str] | None = None) -> int:
    """Run the command named in `argv` and return its exit code."""
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command is None:
        parser.print_help()
        return 0
    handler: Handler = args.handler
    try:
        return handler(args)
    except RunbotError as error:
        print(f"오류: {error}", file=sys.stderr)
        return 1


def build_parser() -> argparse.ArgumentParser:
    """Describe every command and option Runbot accepts."""
    parser = argparse.ArgumentParser(prog="runbot", description="반복 작업 자동화 도구")
    commands = parser.add_subparsers(dest="command", metavar="<명령>")
    _add_browser_commands(commands.add_parser("browser", help="브라우저 자동화"))
    _add_desktop_commands(
        commands.add_parser("desktop", help="Windows 프로그램의 입력란과 표 다루기")
    )
    _add_account_commands(
        commands.add_parser("account", help="자동 로그인에 쓸 계정 등록과 확인")
    )
    return parser


def _add_browser_commands(group: argparse.ArgumentParser) -> None:
    commands = group.add_subparsers(metavar="<명령>", required=True)
    address_help = "페이지 주소 (http:// 또는 https://로 시작)"

    check = commands.add_parser("check", help="브라우저를 조작할 수 있는지 확인")
    _add_browser_options(check, headless=True)
    check.set_defaults(handler=_browser_command(_browser_check))

    login = commands.add_parser(
        "login", help="창을 열어 직접 로그인하고 로그인 상태를 저장"
    )
    login.add_argument("url", metavar="<주소>", help=address_help)
    _add_browser_options(login, headless=False)
    login.set_defaults(handler=_browser_command(_browser_login))

    read = commands.add_parser("read", help="웹 페이지의 표를 CSV로 읽기")
    read.add_argument("url", metavar="<주소>", help=address_help)
    read.add_argument(
        "--table", metavar="<표 이름>", help="표가 여러 개일 때 읽을 표의 이름"
    )
    read.add_argument(
        "--csv", type=Path, metavar="<파일>", help="화면에 출력하지 않고 저장할 파일"
    )
    read.add_argument(
        "--wait",
        action="store_true",
        help="창을 띄우고, 로그인하거나 화면을 맞춘 뒤 Enter를 누르면 읽기",
    )
    _add_browser_options(read, headless=None)
    read.set_defaults(handler=_browser_command(_browser_read))

    sweeping = commands.add_parser(
        "sweep", help="여러 화면을 차례로 열어 라벨 키와 글자 대비 검사"
    )
    who = sweeping.add_mutually_exclusive_group(required=True)
    who.add_argument(
        "--account", metavar="<별칭>", help="이 계정으로 로그인해서 훑고 로그아웃"
    )
    who.add_argument("--site", metavar="<사이트>", help="로그인 없이 훑을 사이트")
    sweeping.add_argument(
        "--urls",
        required=True,
        type=Path,
        metavar="<파일>",
        help="훑을 화면의 주소를 한 줄에 하나씩 적은 파일",
    )
    sweeping.add_argument(
        "--check",
        action="append",
        choices=sweep.CHECKS,
        help="할 검사 (여러 번 쓸 수 있음, 기본값: 전부)",
    )
    sweeping.add_argument(
        "--mode",
        action="append",
        default=[],
        metavar="<모드>",
        help="화면을 이 모드로 바꿔서 훑기 (여러 번 쓸 수 있음, 예: dark)",
    )
    sweeping.add_argument(
        "--csv", type=Path, metavar="<파일>", help="화면에 출력하지 않고 저장할 파일"
    )
    _add_browser_options(sweeping, headless=True)
    sweeping.set_defaults(handler=_browser_command(_browser_sweep))


def _add_browser_options(
    parser: argparse.ArgumentParser, *, headless: bool | None
) -> None:
    # Each command gets its own option objects: argparse shares the objects of a
    # parent parser, so one command's default would overwrite the other's.
    parser.add_argument(
        "--channel",
        default=browser.DEFAULT_CHANNEL,
        help="사용할 브라우저: msedge 또는 chrome (기본값: %(default)s)",
    )
    usual = "--wait가 없으면 True" if headless is None else headless
    parser.add_argument(
        "--headless",
        action=argparse.BooleanOptionalAction,
        default=headless,
        help=f"창을 띄우지 않고 실행 (기본값: {usual})",
    )


def _add_desktop_commands(group: argparse.ArgumentParser) -> None:
    commands = group.add_subparsers(metavar="<명령>", required=True)
    window_help = "대상 창의 제목 또는 그 일부"

    inspect = commands.add_parser(
        "inspect", help="창 안의 입력란, 버튼, 표와 그 이름·id 보기"
    )
    inspect.add_argument("window", metavar="<창 제목>", help=window_help)
    inspect.set_defaults(handler=_desktop_inspect)

    read = commands.add_parser("read", help="창에 있는 표를 CSV로 읽기")
    read.add_argument("window", metavar="<창 제목>", help=window_help)
    read.add_argument(
        "--table", metavar="<이름 또는 id>", help="표가 여러 개일 때 읽을 표"
    )
    read.add_argument(
        "--csv", type=Path, metavar="<파일>", help="화면에 출력하지 않고 저장할 파일"
    )
    read.set_defaults(handler=_desktop_read)

    fill = commands.add_parser(
        "fill", help="CSV의 각 행을 창의 입력란에 넣고 버튼 누르기"
    )
    fill.add_argument("window", metavar="<창 제목>", help=window_help)
    fill.add_argument(
        "csv",
        type=Path,
        metavar="<CSV 파일>",
        help="첫 줄이 입력란 이름 또는 id인 파일",
    )
    fill.add_argument(
        "--press",
        required=True,
        metavar="<버튼>",
        help="행마다 누를 버튼의 이름 또는 id",
    )
    fill.add_argument(
        "--write", action="store_true", help="실제로 입력 (없으면 미리보기만)"
    )
    fill.set_defaults(handler=_desktop_fill)


def _add_account_commands(group: argparse.ArgumentParser) -> None:
    commands = group.add_subparsers(metavar="<명령>", required=True)
    name_help = "계정을 부를 이름"

    add = commands.add_parser(
        "add", help="계정 등록 (아이디와 비밀번호는 터미널에서 직접 입력)"
    )
    add.add_argument("name", metavar="<별칭>", help=name_help)
    add.add_argument(
        "--site", required=True, metavar="<사이트>", help="설정 파일의 사이트 이름"
    )
    add.set_defaults(handler=_account_add)

    listing = commands.add_parser("list", help="등록된 계정 보기")
    listing.set_defaults(handler=_account_list)

    remove = commands.add_parser("remove", help="등록된 계정 지우기")
    remove.add_argument("name", metavar="<별칭>", help=name_help)
    remove.set_defaults(handler=_account_remove)

    check = commands.add_parser(
        "check", help="계정으로 로그인과 로그아웃이 되는지 확인"
    )
    check.add_argument("name", metavar="<별칭>", help=name_help)
    _add_browser_options(check, headless=True)
    check.set_defaults(handler=_browser_command(_account_check))


def _browser_command(handler: Handler) -> Handler:
    """Report a browser failure as one line instead of a traceback."""

    def run(args: argparse.Namespace) -> int:
        # Imported here so that other commands start without the browser library.
        from playwright.sync_api import Error as BrowserError

        try:
            return handler(args)
        except BrowserError as error:
            raise RunbotError(str(error).splitlines()[0]) from error

    return run


def _browser_check(args: argparse.Namespace) -> int:
    with browser.open_browser(channel=args.channel, headless=args.headless) as page:
        engine = page.context.browser
        assert engine is not None
        version = engine.version
    print(f"브라우저 확인 완료: {args.channel} {version}")
    return 0


def _browser_login(args: argparse.Namespace) -> int:
    with browser.open_browser(channel=args.channel, headless=args.headless) as page:
        page.goto(args.url)
        _wait_for_enter(
            "브라우저 창에서 로그인하세요. '로그인 상태 유지'가 있으면 선택하세요.\n"
            "로그인을 마쳤으면 이 터미널에서 Enter 키를 누르세요. "
        )
    print("브라우저를 닫았습니다.")
    return 0


def _browser_read(args: argparse.Namespace) -> int:
    # Waiting for the person only makes sense with a window they can see.
    headless = not args.wait if args.headless is None else args.headless
    with browser.open_browser(channel=args.channel, headless=headless) as page:
        page.goto(args.url)
        if args.wait:
            _wait_for_enter(
                "브라우저 창에서 로그인하거나 읽을 화면을 맞추세요.\n"
                "준비되면 이 터미널에서 Enter 키를 누르세요. "
            )
        rows = browser.read_table(page, args.table)
    _emit(rows, args.csv)
    return 0


def _browser_sweep(args: argparse.Namespace) -> int:
    name: str | None = args.account
    site = signin.site_of(name) if name else sites.find(args.site)
    addresses = sweep.read_addresses(args.urls, site)
    checks: list[str] = args.check or list(sweep.CHECKS)
    sweep.ready(site, checks, args.mode)
    if args.csv:
        _refuse_unwritable(args.csv)

    still_signed_in: str | None = None
    with (
        browser.open_browser(channel=args.channel, headless=args.headless) as page,
        sweep.looking(page, site, args.mode),
    ):
        if name:
            signin.sign_in(page, name)
        try:
            report = sweep.sweep(
                page, site, addresses, checks, modes=args.mode, signed_in=bool(name)
            )
        finally:
            if name:
                # Failing to sign out must cost neither what the sweep found
                # nor the error it ended with; it is reported after those.
                try:
                    signin.sign_out(page, site)
                except RunbotError as error:
                    still_signed_in = str(error)

    # What was found is kept even when the sweep could not finish.
    _emit_sweep(report, args.csv)
    trouble = [text for text in (report.stopped, still_signed_in) if text]
    if trouble:
        raise RunbotError(" ".join(trouble))
    if not report.opened:
        raise RunbotError("제대로 열린 화면이 없어 검사한 것이 없습니다.")
    return 0


def _account_add(args: argparse.Namespace) -> int:
    # A site name with a typo would otherwise show only at the first sign-in.
    sites.find(args.site)
    if not _at_terminal():
        raise RunbotError(
            "아이디와 비밀번호는 사용자가 직접 입력해야 합니다. "
            "터미널을 열어 이 명령을 실행하세요."
        )
    try:
        print("아이디: ", end="", file=sys.stderr, flush=True)
        user_id = input().strip()
        password = getpass.getpass("비밀번호(입력해도 보이지 않습니다): ")
        again = getpass.getpass("비밀번호 한 번 더: ")
    except EOFError:
        raise RunbotError("입력을 마치지 않아 등록하지 않았습니다.") from None
    if password != again:
        raise RunbotError("두 번 입력한 비밀번호가 서로 달라 등록하지 않았습니다.")
    accounts.register(args.name, args.site, user_id, password)
    print(f"계정 '{args.name}'을 등록했습니다(사이트: {args.site}).")
    return 0


def _account_list(args: argparse.Namespace) -> int:
    known = accounts.everyone()
    if not known:
        print("등록된 계정이 없습니다.")
    for account in known:
        state = (
            f"자동 로그인 멈춤: {account.blocked}" if account.blocked else "사용 가능"
        )
        print(f"{account.name}\t{account.site}\t{state}")
    return 0


def _account_remove(args: argparse.Namespace) -> int:
    accounts.remove(args.name)
    print(f"계정 '{args.name}'을 지웠습니다.")
    return 0


def _account_check(args: argparse.Namespace) -> int:
    # Asked before the browser opens, so an account that may not be used fails fast.
    signin.site_of(args.name)
    with browser.open_browser(channel=args.channel, headless=args.headless) as page:
        site = signin.sign_in(page, args.name)
        signin.sign_out(page, site)
    print(f"계정 '{args.name}': '{site.name}'에 로그인했다가 로그아웃했습니다.")
    return 0


def _desktop_inspect(args: argparse.Namespace) -> int:
    for line in desktop.describe(desktop.find_window(args.window)):
        print(line)
    return 0


def _desktop_read(args: argparse.Namespace) -> int:
    _emit(desktop.read_table(desktop.find_window(args.window), args.table), args.csv)
    return 0


def _desktop_fill(args: argparse.Namespace) -> int:
    rows = csvfile.read_rows(args.csv)
    if not rows:
        raise RunbotError(f"{args.csv}: 입력할 행이 없습니다.")
    window = desktop.find_window(args.window)
    form = desktop.find_form(window, list(rows[0]), args.press)
    if not args.write:
        print(
            f"미리보기: '{window.window_text()}' 창의 입력란 "
            f"{', '.join(form.fields)}에 {len(rows)}행을 넣고, "
            f"행마다 '{args.press}' 버튼을 누릅니다."
        )
        print("아직 아무것도 입력하지 않았습니다. 입력하려면 --write를 붙이세요.")
        return 0
    print(f"{desktop.fill(form, rows)}행을 입력했습니다.")
    return 0


def _wait_for_enter(message: str) -> None:
    """Show `message` and wait until the person presses Enter."""
    # On stderr, so that a table printed afterwards is the only thing on stdout.
    print(message, end="", file=sys.stderr, flush=True)
    try:
        input()
    except EOFError:
        print(file=sys.stderr)
        raise RunbotError("키보드 입력이 가능한 터미널에서 실행하세요.") from None


def _emit(rows: list[list[str]], target: Path | None) -> None:
    """Print a table as CSV, or save it to `target` and say so."""
    if target is None:
        csv.writer(sys.stdout, lineterminator="\n").writerows(rows)
    else:
        csvfile.write_rows(target, rows)
        print(f"{len(rows) - 1}행을 {target}에 저장했습니다.")


def _emit_sweep(report: sweep.Report, target: Path | None) -> None:
    """Print what a sweep found as CSV, or save it, and sum it up beside it."""
    checked = [row[2] for row in report.rows[1:]]
    summary = (
        f"화면 {report.asked}개 중 {report.opened}개를 확인했습니다. "
        f"라벨 {checked.count(sweep.LABELS)}건, 대비 {checked.count(sweep.CONTRAST)}건."
    )
    if target is None:
        csv.writer(sys.stdout, lineterminator="\n").writerows(report.rows)
        # On stderr, so that the table is the only thing on stdout.
        print(summary, file=sys.stderr)
        return
    try:
        csvfile.write_rows(target, report.rows)
    except OSError as error:
        raise RunbotError(f"{target}: 결과를 저장하지 못했습니다.") from error
    print(f"{summary} 결과를 {target}에 저장했습니다.")


def _refuse_unwritable(target: Path) -> None:
    """Fail now, not after a long sweep, if the result cannot be saved there."""
    try:
        if target.exists():
            # Opening for change fails while another program holds the file.
            with target.open("r+b"):
                pass
        elif not target.parent.is_dir():
            raise FileNotFoundError(target.parent)
    except OSError as error:
        raise RunbotError(
            f"{target}: 저장할 수 없는 자리입니다. 폴더가 없거나, "
            "다른 프로그램이 파일을 열어 두었습니다."
        ) from error


def _at_terminal() -> bool:
    """Say whether a person is at the keyboard, able to type without being seen."""
    # Imported here so that commands which never ask for a password start fast.
    import pywintypes
    import win32console

    # Asked of Windows itself: `isatty()` also says yes when input comes from
    # the null device, which is what a program gives a command it runs unattended.
    try:
        # Any, because the type stubs leave the handle's methods untyped.
        keyboard: Any = win32console.GetStdHandle(win32console.STD_INPUT_HANDLE)
        if keyboard is None:
            return False
        keyboard.GetConsoleMode()
    except pywintypes.error:
        return False
    return True
