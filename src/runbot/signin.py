"""Signing a registered account in to its site and out again, on an open page.

What a site hands out at sign-in usually lasts only until the browser closes,
so signing in is a step of the same run as the work that needs it.
"""

import contextlib
import secrets
from collections.abc import Iterator
from contextlib import contextmanager
from typing import TYPE_CHECKING

from runbot import accounts, sites
from runbot.browser import shown
from runbot.errors import RunbotError

if TYPE_CHECKING:
    from playwright.sync_api import Locator, Page

    from runbot.sites import SignIn, Site


class ContraryError(RunbotError):
    """The site answered, but not the way it had to: it is not in the way of a
    test but what the test is there to find."""


_SIGNED_IN, _REJECTED, _NEEDS_CODE, _UNKNOWN = range(4)
_UNCONFIRMED = "지난 로그인의 결과를 확인하지 못했습니다"
_REGISTER_AGAIN = (
    "비밀번호를 확인한 뒤 터미널에서 `runbot account add`로 다시 등록하세요."
)
_SWITCHED_OFF = f"계정이 잠기지 않도록 자동 로그인을 멈췄습니다. {_REGISTER_AGAIN}"


def site_of(name: str) -> Site:
    """Return the site an account signs in to, if it may be signed in right now.

    Nothing is opened, so a caller can find out before it starts a browser.
    """
    account = accounts.find(name)
    if account.blocked:
        raise RunbotError(
            f"계정 '{name}': 자동 로그인이 멈춰 있습니다({account.blocked}). "
            f"{_REGISTER_AGAIN}"
        )
    site = sites.find(account.site)
    _form(site)
    return site


def sign_in(page: Page, name: str, *, timeout: float = 30.0) -> Site:
    """Sign the account registered as `name` in to its site, and return the site.

    One attempt is made. Unless the site confirms it, the account is not tried
    again until a person registers it anew: sites lock an account after a few
    refusals, and the caller may be a program that would simply try again.
    """
    from playwright.sync_api import Error as BrowserError

    site = site_of(name)
    form = _form(site)
    secret = accounts.credentials(name)
    wait = timeout * 1000
    _to_form(page, site, form, timeout)
    _type(shown(page, form.id), secret.user_id, "아이디", wait)
    _type(shown(page, form.password), secret.password, "비밀번호", wait)
    # From the press on, the site counts an attempt. Nothing tries again until
    # this one is known to have worked.
    accounts.block(name, _UNCONFIRMED)
    try:
        shown(page, form.submit).first.click(timeout=wait)
    except BrowserError as error:
        accounts.clear(name)
        raise RunbotError(
            f"사이트 '{site.name}': 로그인 단추를 누르지 못했습니다."
        ) from error

    outcome = _outcome(page, form, wait)
    if outcome == _SIGNED_IN:
        accounts.clear(name)
        if accounts.find(name).refused:
            accounts.note_refusal(name, open_still=False)
        return site
    if outcome == _NEEDS_CODE:
        # The password was taken; what the site wants now only a person has.
        accounts.clear(name)
        raise RunbotError(
            f"사이트 '{site.name}': 인증번호를 요구해 자동 로그인을 멈췄습니다. "
            "인증번호 단계는 사람이 직접 해야 합니다."
        )
    if outcome == _REJECTED:
        assert form.rejected is not None
        said = " ".join(shown(page, form.rejected).first.inner_text().split())[:200]
        accounts.block(name, f"사이트가 거절했습니다: {said}")
        raise ContraryError(
            f"사이트 '{site.name}'이 계정 '{name}'의 로그인을 거절했습니다: {said} "
            f"{_SWITCHED_OFF}"
        )
    raise RunbotError(
        f"사이트 '{site.name}': 계정 '{name}'의 로그인 결과를 확인하지 못했습니다. "
        f"사이트 설정의 signed_in과 rejected를 확인하세요. {_SWITCHED_OFF}"
    )


def be_refused(page: Page, name: str, *, timeout: float = 30.0) -> Site:
    """Try to sign an account in with a password that is wrong, once.

    It is for a test of what the site says then. The account's own password is
    not used, and automatic sign-in stays on. Until a right sign-in has made
    it good this is not done again: refusals in a row lock an account.
    """
    from playwright.sync_api import Error as BrowserError

    site = site_of(name)
    if accounts.find(name).refused:
        raise RunbotError(
            f"계정 '{name}': 지난번에 일부러 틀린 로그인을 아직 맞는 비밀번호로 "
            "되돌리지 못해, 계정이 잠기지 않도록 다시 하지 않습니다. "
            f"`runbot account check {name}`으로 한 번 로그인하면 풀립니다."
        )
    form = _form(site)
    wait = timeout * 1000
    _to_form(page, site, form, timeout)
    _type(shown(page, form.id), accounts.credentials(name).user_id, "아이디", wait)
    _type(shown(page, form.password), f"x-{secrets.token_hex(8)}", "비밀번호", wait)
    # Noted before the press, so that a run that breaks off here is known of.
    accounts.note_refusal(name, open_still=True)
    try:
        shown(page, form.submit).first.click(timeout=wait)
    except BrowserError as error:
        accounts.note_refusal(name, open_still=False)
        raise RunbotError(
            f"사이트 '{site.name}': 로그인 단추를 누르지 못했습니다."
        ) from error
    outcome = _outcome(page, form, wait)
    if outcome != _REJECTED:
        raise ContraryError(
            f"사이트 '{site.name}': 틀린 비밀번호로 로그인했는데 거절하는 안내를 "
            "확인하지 못했습니다."
        )
    return site


def sign_out(page: Page, site: Site, *, timeout: float = 30.0) -> None:
    """Sign out through the site's own control, and wait until it has happened.

    The page in front may not have that control: a bare error page has nothing
    of the site on it. The site's start page is opened then, and if that asks
    to sign in, nobody is signed in and nothing is left to do.
    """
    from playwright.sync_api import Error as BrowserError

    way, form = site.sign_out, site.sign_in
    if way is None or form is None:
        raise RunbotError(
            f"사이트 '{site.name}': 로그아웃 방법(sign_out)이 설정에 없습니다."
        )
    wait = timeout * 1000
    inside, id_box = shown(page, form.signed_in), shown(page, form.id)
    try:
        if not inside.count():
            page.goto(site.address(site.start))
            inside.or_(id_box).first.wait_for(timeout=wait)
            if not inside.count():
                return
        shown(page, way.open).first.click(timeout=wait)
        if way.confirm:
            shown(page, way.confirm).first.click(timeout=wait)
        inside.first.wait_for(state="hidden", timeout=wait)
    except BrowserError as error:
        raise RunbotError(
            f"사이트 '{site.name}': 로그아웃을 확인하지 못했습니다."
        ) from error


@contextmanager
def signed_in(page: Page, name: str, *, timeout: float = 30.0) -> Iterator[Site]:
    """Sign `name` in for the length of the block, and out again after it."""
    site = sign_in(page, name, timeout=timeout)
    try:
        yield site
    except BaseException:
        # The work failed; leave quietly, so that its error is the one reported.
        with contextlib.suppress(Exception):
            sign_out(page, site, timeout=timeout)
        raise
    sign_out(page, site, timeout=timeout)


def _form(site: Site) -> SignIn:
    if not site.auto_login:
        raise RunbotError(
            f"사이트 '{site.name}': 자동 로그인이 허용되어 있지 않습니다. "
            f"허용하려면 {sites.settings_file()}의 이 사이트에 "
            "auto_login = true를 적어야 합니다."
        )
    if site.sign_in is None:
        raise RunbotError(
            f"사이트 '{site.name}': 로그인 화면 설명(sign_in)이 설정에 없습니다."
        )
    return site.sign_in


def _to_form(page: Page, site: Site, form: SignIn, timeout: float) -> None:
    """Take the page to the site's sign-in form, with nobody signed in."""
    wait = timeout * 1000
    no_form = f"사이트 '{site.name}': 로그인 화면이 나타나지 않았습니다."
    page.goto(site.address(site.start))
    inside, id_box = shown(page, form.signed_in), shown(page, form.id)
    _wait_for(inside.or_(id_box), wait, no_form)
    if inside.count():
        # Someone is signed in already, and a site does not say who.
        sign_out(page, site, timeout=timeout)
        _wait_for(id_box, wait, no_form)
    if not site.holds(page.url):
        raise RunbotError(
            f"사이트 '{site.name}': 로그인 화면의 주소가 사이트 밖입니다({page.url}). "
            "비밀번호를 입력하지 않았습니다."
        )


def _wait_for(what: Locator, wait: float, otherwise: str) -> None:
    from playwright.sync_api import Error as BrowserError

    try:
        what.first.wait_for(timeout=wait)
    except BrowserError as error:
        raise RunbotError(otherwise) from error


def _type(box: Locator, value: str, what: str, wait: float) -> None:
    """Type `value` into a box, without ever repeating it in an error."""
    from playwright.sync_api import Error as BrowserError

    typed = True
    try:
        box.first.fill(value, timeout=wait)
    except BrowserError:
        # Playwright's own message quotes what it was typing, so it is dropped
        # here and a new error is raised outside this block, with no trace of it.
        typed = False
    if not typed:
        raise RunbotError(
            f"{what} 입력란에 입력하지 못했습니다. 사이트 설정의 선택자를 확인하세요."
        )


def _outcome(page: Page, form: SignIn, wait: float) -> int:
    """Wait for the site to answer a sign-in, and say which way it went."""
    from playwright.sync_api import TimeoutError as StillWaiting

    inside = shown(page, form.signed_in)
    any_answer = inside
    for selector in (form.rejected, form.needs_code):
        if selector:
            any_answer = any_answer.or_(shown(page, selector))
    try:
        any_answer.first.wait_for(timeout=wait)
    except StillWaiting:
        return _UNKNOWN
    if not inside.count():
        # A notice can open a moment before the rest of the page follows it.
        page.wait_for_timeout(500)
    if inside.count():
        return _SIGNED_IN
    if form.needs_code and shown(page, form.needs_code).count():
        return _NEEDS_CODE
    if form.rejected and shown(page, form.rejected).count():
        return _REJECTED
    return _UNKNOWN
