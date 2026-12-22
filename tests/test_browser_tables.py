"""Reading tables from web pages, against the local test site.

The browser is opened once for the whole file, because these tests only read.
"""

from collections.abc import Iterator

import pytest
from conftest import Site, serve_site
from playwright.sync_api import Page

from runbot.browser import open_browser, read_table
from runbot.errors import RunbotError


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


def test_reads_a_table_once_its_rows_have_arrived(
    page: Page, shared_site: Site
) -> None:
    page.goto(shared_site.url + "/tables")

    assert read_table(page, "월별 매출") == [
        ["월", "매출"],
        ["1월", "1,200"],
        ["2월", "980"],
    ]


def test_reads_a_table_built_without_table_tags(page: Page, shared_site: Site) -> None:
    page.goto(shared_site.url + "/tables")

    assert read_table(page, "재고") == [["품목", "수량"], ["연필", "12"]]


def test_reads_the_only_table_without_being_told_its_name(
    page: Page, shared_site: Site
) -> None:
    page.goto(shared_site.url + "/one-table")

    assert read_table(page) == [["이름"], ["가"]]


def test_asks_which_table_when_a_page_has_several(
    page: Page, shared_site: Site
) -> None:
    page.goto(shared_site.url + "/tables")

    with pytest.raises(RunbotError) as failure:
        read_table(page)

    assert "월별 매출" in str(failure.value)
    assert "재고" in str(failure.value)


def test_lists_the_tables_when_the_one_asked_for_is_missing(
    page: Page, shared_site: Site
) -> None:
    page.goto(shared_site.url + "/tables")

    with pytest.raises(RunbotError) as failure:
        read_table(page, "없는 표")

    assert "월별 매출" in str(failure.value)


def test_reports_a_page_that_has_no_table(page: Page, shared_site: Site) -> None:
    page.goto(shared_site.url + "/files")

    with pytest.raises(RunbotError):
        read_table(page)


def test_refuses_a_table_with_no_rows(page: Page, shared_site: Site) -> None:
    page.goto(shared_site.url + "/tables")

    with pytest.raises(RunbotError):
        read_table(page, "빈 표")
