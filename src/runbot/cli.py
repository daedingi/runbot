"""Command line for Runbot: `runbot <command>`."""

import argparse
import sys
from collections.abc import Callable, Sequence

from playwright.sync_api import Error as BrowserError

from runbot.browser import DEFAULT_CHANNEL, open_browser


def main(argv: Sequence[str] | None = None) -> int:
    """Run the command named in `argv` and return its exit code."""
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command is None:
        parser.print_help()
        return 0
    handler: Callable[[argparse.Namespace], int] = args.handler
    try:
        return handler(args)
    except BrowserError as error:
        print(f"오류: {str(error).splitlines()[0]}", file=sys.stderr)
        return 1


def build_parser() -> argparse.ArgumentParser:
    """Describe every command and option Runbot accepts."""
    parser = argparse.ArgumentParser(prog="runbot", description="반복 작업 자동화 도구")
    commands = parser.add_subparsers(dest="command", metavar="<명령>")

    browser = commands.add_parser("browser", help="브라우저 자동화")
    browser_commands = browser.add_subparsers(metavar="<명령>", required=True)

    check = browser_commands.add_parser(
        "check", help="브라우저를 조작할 수 있는지 확인"
    )
    _add_browser_options(check, headless=True)
    check.set_defaults(handler=_check)

    login = browser_commands.add_parser(
        "login", help="창을 열어 직접 로그인하고 로그인 상태를 저장"
    )
    login.add_argument(
        "url", metavar="<주소>", help="로그인할 사이트 주소 (https://로 시작)"
    )
    _add_browser_options(login, headless=False)
    login.set_defaults(handler=_login)

    return parser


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
            print("오류: 키보드 입력이 가능한 터미널에서 실행하세요.", file=sys.stderr)
            return 1
    print("브라우저를 닫았습니다.")
    return 0
