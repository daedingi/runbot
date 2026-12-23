"""Signing in and out, with a real headless browser against the local test app.

The browser is opened once for the whole file; every test starts signed out.
"""

from collections.abc import Iterator
from pathlib import Path

import pytest
from conftest import Site, describe_app, serve_site
from fake_app import (
    CAUTIOUS_USER,
    PASSWORD,
    REFUSAL,
    SECOND_PASSWORD,
    SECOND_USER,
    USER,
)
from playwright.sync_api import Page

from runbot.accounts import find, register
from runbot.browser import open_browser
from runbot.errors import RunbotError
from runbot.signin import sign_in, sign_out, signed_in


@pytest.fixture(scope="module")
def shared_site() -> Iterator[Site]:
    with serve_site() as site:
        yield site


@pytest.fixture(scope="module")
def page(shared_site: Site, tmp_path_factory: pytest.TempPathFactory) -> Iterator[Page]:
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("RUNBOT_HOME", str(tmp_path_factory.mktemp("runbot-home")))
        with open_browser() as shared_page:
            yield shared_page


@pytest.fixture(autouse=True)
def fresh_app(page: Page, shared_site: Site, sites_file: Path) -> None:
    """Start signed out, with the app described and nothing on its record."""
    page.context.clear_cookies()
    shared_site.app.attempts.clear()
    shared_site.app.sessions.clear()
    sites_file.write_text(describe_app(shared_site.url), encoding="utf-8")


def test_signs_a_registered_account_in_and_out(page: Page, shared_site: Site) -> None:
    register("clerk", "app", USER, PASSWORD)

    site = sign_in(page, "clerk")

    assert page.inner_text(".who") == USER
    # The form came with another ID already in it.
    assert shared_site.app.attempts == [(USER, True)]

    sign_out(page, site)

    assert page.locator(".sign-in").is_visible()
    assert shared_site.app.sessions == {}


def test_a_refused_password_is_not_tried_a_second_time(
    page: Page, shared_site: Site
) -> None:
    register("clerk", "app", USER, "wrong-guess")

    with pytest.raises(RunbotError) as refused:
        sign_in(page, "clerk")
    with pytest.raises(RunbotError) as stopped:
        sign_in(page, "clerk")

    assert REFUSAL in str(refused.value)
    assert "runbot account add" in str(stopped.value)
    assert shared_site.app.attempts == [(USER, False)]
    assert find("clerk").blocked


def test_registering_again_puts_a_stopped_account_back_to_work(
    page: Page, shared_site: Site
) -> None:
    register("clerk", "app", USER, "wrong-guess")
    with pytest.raises(RunbotError):
        sign_in(page, "clerk")

    register("clerk", "app", USER, PASSWORD)
    sign_in(page, "clerk")

    assert page.inner_text(".who") == USER
    assert find("clerk").blocked is None


def test_an_error_never_repeats_the_password(
    page: Page, shared_site: Site, sites_file: Path
) -> None:
    frozen = describe_app(shared_site.url, password=".sign-in input[name=frozen]")
    sites_file.write_text(frozen, encoding="utf-8")
    register("clerk", "app", USER, PASSWORD)

    with pytest.raises(RunbotError) as failure:
        sign_in(page, "clerk", timeout=1.5)

    error = failure.value
    assert PASSWORD not in str(error)
    # Nothing that came before it is carried along either.
    assert error.__cause__ is None
    assert error.__context__ is None
    assert shared_site.app.attempts == []
    assert find("clerk").blocked is None


def test_stops_at_a_one_time_code_without_giving_up_on_the_account(
    page: Page, shared_site: Site
) -> None:
    register("careful", "app", CAUTIOUS_USER, PASSWORD)

    with pytest.raises(RunbotError) as stopped:
        sign_in(page, "careful")

    assert "인증번호" in str(stopped.value)
    assert find("careful").blocked is None


def test_does_not_sign_in_to_a_site_that_has_not_allowed_it(
    page: Page, shared_site: Site, sites_file: Path
) -> None:
    sites_file.write_text(
        describe_app(shared_site.url, auto_login=False), encoding="utf-8"
    )
    register("clerk", "app", USER, PASSWORD)
    visits = len(shared_site.visits)

    with pytest.raises(RunbotError) as refused:
        sign_in(page, "clerk")

    assert "auto_login" in str(refused.value)
    assert len(shared_site.visits) == visits


def test_does_not_type_on_a_page_outside_the_site(
    page: Page, shared_site: Site, sites_file: Path
) -> None:
    sites_file.write_text(
        describe_app(shared_site.url, start="elsewhere"), encoding="utf-8"
    )
    register("clerk", "app", USER, PASSWORD)

    with pytest.raises(RunbotError) as refused:
        sign_in(page, "clerk")

    assert "localhost" in str(refused.value)
    assert page.input_value(".sign-in input[name=password]") == ""
    assert shared_site.app.attempts == []


def test_signs_out_whoever_was_signed_in_before(page: Page, shared_site: Site) -> None:
    register("clerk", "app", USER, PASSWORD)
    register("other", "app", SECOND_USER, SECOND_PASSWORD)
    sign_in(page, "clerk")

    sign_in(page, "other")

    assert page.inner_text(".who") == SECOND_USER
    assert list(shared_site.app.sessions.values()) == [SECOND_USER]


def test_stops_the_account_when_it_cannot_tell_how_a_sign_in_went(
    page: Page, shared_site: Site, sites_file: Path
) -> None:
    sites_file.write_text(
        describe_app(shared_site.url, signed_in=".no-such-mark"), encoding="utf-8"
    )
    register("clerk", "app", USER, PASSWORD)

    with pytest.raises(RunbotError):
        sign_in(page, "clerk", timeout=1.5)

    assert shared_site.app.attempts == [(USER, True)]
    assert find("clerk").blocked


def test_signs_out_from_a_page_that_has_no_way_out_on_it(
    page: Page, shared_site: Site
) -> None:
    register("clerk", "app", USER, PASSWORD)
    site = sign_in(page, "clerk")
    # A bare error page: nothing of the app's frame, so no control to sign out with.
    page.goto(site.address("screens/broken"))

    sign_out(page, site, timeout=5)

    assert shared_site.app.sessions == {}


def test_signing_out_when_nobody_is_signed_in_changes_nothing(
    page: Page, shared_site: Site
) -> None:
    register("clerk", "app", USER, PASSWORD)
    site = sign_in(page, "clerk")
    shared_site.app.sessions.clear()
    page.goto(site.address("screens/clean"))

    sign_out(page, site, timeout=5)

    assert page.locator(".sign-in").is_visible()


def test_work_that_fails_still_leaves_the_account_signed_out(
    page: Page, shared_site: Site
) -> None:
    register("clerk", "app", USER, PASSWORD)

    with pytest.raises(RuntimeError, match="work failed"), signed_in(page, "clerk"):
        assert shared_site.app.sessions
        raise RuntimeError("work failed")

    assert shared_site.app.sessions == {}
