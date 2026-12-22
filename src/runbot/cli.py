"""Command line for Runbot: `runbot <command>`.

The modules imported here load their automation libraries only when used, so
each command starts without paying for the others.
"""

import argparse
import csv
import sys
from collections.abc import Callable, Sequence
from pathlib import Path

from runbot.browser import DEFAULT_CHANNEL, open_browser
from runbot.csvfile import read_rows, write_rows
from runbot.desktop import describe, fill, find_form, find_window, read_table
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
    return parser


def _add_browser_commands(group: argparse.ArgumentParser) -> None:
    commands = group.add_subparsers(metavar="<명령>", required=True)

    check = commands.add_parser("check", help="브라우저를 조작할 수 있는지 확인")
    _add_browser_options(check, headless=True)
    check.set_defaults(handler=_browser_command(_check))

    login = commands.add_parser(
        "login", help="창을 열어 직접 로그인하고 로그인 상태를 저장"
    )
    login.add_argument(
        "url", metavar="<주소>", help="로그인할 사이트 주소 (https://로 시작)"
    )
    _add_browser_options(login, headless=False)
    login.set_defaults(handler=_browser_command(_login))


def _add_browser_options(parser: argparse.ArgumentParser, *, headless: bool) -> None:
    # Each command gets its own option objects: argparse shares the objects of a
    # parent parser, so one command's default would overwrite the other's.
    parser.add_argument(
        "--channel",
        default=DEFAULT_CHANNEL,
        help="사용할 브라우저: msedge 또는 chrome (기본값: %(default)s)",
    )
    parser.add_argument(
        "--headless",
        action=argparse.BooleanOptionalAction,
        default=headless,
        help="창을 띄우지 않고 실행 (기본값: %(default)s)",
    )


def _add_desktop_commands(group: argparse.ArgumentParser) -> None:
    commands = group.add_subparsers(metavar="<명령>", required=True)
    window_help = "대상 창의 제목 또는 그 일부"

    inspect = commands.add_parser(
        "inspect", help="창 안의 입력란, 버튼, 표와 그 이름·id 보기"
    )
    inspect.add_argument("window", metavar="<창 제목>", help=window_help)
    inspect.set_defaults(handler=_inspect)

    read = commands.add_parser("read", help="창에 있는 표를 CSV로 읽기")
    read.add_argument("window", metavar="<창 제목>", help=window_help)
    read.add_argument(
        "--table", metavar="<이름 또는 id>", help="표가 여러 개일 때 읽을 표"
    )
    read.add_argument(
        "--csv", type=Path, metavar="<파일>", help="화면에 출력하지 않고 저장할 파일"
    )
    read.set_defaults(handler=_read)

    fill_rows = commands.add_parser(
        "fill", help="CSV의 각 행을 창의 입력란에 넣고 버튼 누르기"
    )
    fill_rows.add_argument("window", metavar="<창 제목>", help=window_help)
    fill_rows.add_argument(
        "csv",
        type=Path,
        metavar="<CSV 파일>",
        help="첫 줄이 입력란 이름 또는 id인 파일",
    )
    fill_rows.add_argument(
        "--press",
        required=True,
        metavar="<버튼>",
        help="행마다 누를 버튼의 이름 또는 id",
    )
    fill_rows.add_argument(
        "--write", action="store_true", help="실제로 입력 (없으면 미리보기만)"
    )
    fill_rows.set_defaults(handler=_fill)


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


def _check(args: argparse.Namespace) -> int:
    with open_browser(channel=args.channel, headless=args.headless) as page:
        browser = page.context.browser
        assert browser is not None
        version = browser.version
    print(f"브라우저 확인 완료: {args.channel} {version}")
    return 0


def _login(args: argparse.Namespace) -> int:
    with open_browser(channel=args.channel, headless=args.headless) as page:
        page.goto(args.url)
        print("브라우저 창에서 로그인하세요. '로그인 상태 유지'가 있으면 선택하세요.")
        try:
            input("로그인을 마쳤으면 이 터미널에서 Enter 키를 누르세요. ")
        except EOFError:
            raise RunbotError("키보드 입력이 가능한 터미널에서 실행하세요.") from None
    print("브라우저를 닫았습니다.")
    return 0


def _inspect(args: argparse.Namespace) -> int:
    for line in describe(find_window(args.window)):
        print(line)
    return 0


def _read(args: argparse.Namespace) -> int:
    rows = read_table(find_window(args.window), args.table)
    if args.csv is None:
        csv.writer(sys.stdout, lineterminator="\n").writerows(rows)
    else:
        write_rows(args.csv, rows)
        print(f"{len(rows) - 1}행을 {args.csv}에 저장했습니다.")
    return 0


def _fill(args: argparse.Namespace) -> int:
    rows = read_rows(args.csv)
    if not rows:
        raise RunbotError(f"{args.csv}: 입력할 행이 없습니다.")
    window = find_window(args.window)
    form = find_form(window, list(rows[0]), args.press)
    if not args.write:
        print(
            f"미리보기: '{window.window_text()}' 창의 입력란 "
            f"{', '.join(form.fields)}에 {len(rows)}행을 넣고, "
            f"행마다 '{args.press}' 버튼을 누릅니다."
        )
        print("아직 아무것도 입력하지 않았습니다. 입력하려면 --write를 붙이세요.")
        return 0
    print(f"{fill(form, rows)}행을 입력했습니다.")
    return 0
