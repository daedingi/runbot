"""Site settings, as a person writes them by hand in a file."""

from pathlib import Path

import pytest
from conftest import describe_app

from runbot.errors import RunbotError
from runbot.record import ready
from runbot.sites import find, names, settings_file

TWO_SITES = """
[local]
url = "http://localhost:4200/app/"
auto_login = true
start = "main"

[local.sign_in]
id = "#id"
password = "#password"
submit = "#go"
signed_in = "#out"

[local.modes.dark]
cookies = { theme = "dark" }

[dev]
like = "local"
url = "https://dev.example/app"

[dev.sign_in]
signed_in = "#logout"
"""


def test_reads_how_to_sign_in_to_a_site(sites_file: Path) -> None:
    sites_file.write_text(describe_app("http://127.0.0.1:1"), encoding="utf-8")

    site = find("app")

    assert site.url == "http://127.0.0.1:1/app"
    assert site.auto_login
    assert site.sign_in is not None
    assert site.sign_in.submit == ".sign-in button.enter"
    assert site.modes["dark"].cookies == {"theme": "dark"}


def test_reads_how_a_site_is_recorded(sites_file: Path) -> None:
    sites_file.write_text(describe_app("http://127.0.0.1:1"), encoding="utf-8")

    kept = find("app").record

    assert kept is not None
    assert kept.messages == (".toast .words", ".notice .words")
    assert kept.code_fields == ("messageCode",)
    assert kept.leave_out is not None
    assert kept.leave_out.search("/app/sign-in")
    assert not kept.leave_out.search("/app/sign-in/help")
    assert kept.answers is not None
    assert kept.answers.search("/app/orders/list.json")
    assert kept.no_photo is not None
    assert kept.no_photo.search("/app/screens/secret")
    assert kept.no_photo_showing == (".temporary",)


def test_a_site_is_not_described_for_recording_until_its_settings_do_it(
    sites_file: Path,
) -> None:
    sites_file.write_text(
        describe_app("http://127.0.0.1:1", record=None), encoding="utf-8"
    )
    assert find("app").record is None

    # Described, but with nothing in it: each part is left out by itself.
    sites_file.write_text(
        describe_app("http://127.0.0.1:1", record="\n"), encoding="utf-8"
    )
    bare = find("app").record
    assert bare is not None
    assert (bare.messages, bare.leave_out, bare.answers) == ((), None, None)
    assert (bare.code_fields, bare.no_photo, bare.no_photo_showing) == ((), None, ())


def test_names_the_sites_it_has_when_asked_for_another(sites_file: Path) -> None:
    sites_file.write_text(TWO_SITES, encoding="utf-8")

    with pytest.raises(RunbotError) as failure:
        find("prod")

    assert names() == ["dev", "local"]
    assert "dev, local" in str(failure.value)


def test_says_where_the_settings_file_belongs_when_there_is_none(
    sites_file: Path,
) -> None:
    with pytest.raises(RunbotError) as failure:
        find("app")

    assert str(sites_file) in str(failure.value)


def test_settings_file_is_in_the_project_folder_unless_moved(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("RUNBOT_SITES")

    assert settings_file() == Path(__file__).parents[1] / "sites.toml"


def test_the_example_settings_describe_sites_that_can_be_used(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    example = Path(__file__).parents[1] / "sites.example.toml"
    monkeypatch.setenv("RUNBOT_SITES", str(example))

    local, dev = find("shop-local"), find("shop-dev")

    assert local.sign_in is not None
    assert local.sign_out is not None
    assert set(local.modes) == {"dark", "en"}
    assert dev.sign_in == local.sign_in
    assert dev.url == "https://shop-dev.example.com/admin"
    # Described for recording too, and the site that is like it with it.
    ready([local, dev])
    assert local.record is not None
    assert local.record.leave_out is not None
    assert local.record.leave_out.search("/admin/session/login")
    assert dev.record == local.record


@pytest.mark.parametrize(
    ("settings", "named"),
    [
        ('url = "http://a.example"\nauto_logn = true', "auto_logn"),
        ('url = "http://a.example"\nauto_login = "yes"', "auto_login"),
        ('url = "localhost:4200"', "url"),
        ('url = "http://a.example"\n[local.sign_in]\npasword = 1', "pasword"),
        ("url = \"http://a.example\"\n[local.sweep]\nlabel_pattern = '['", "label_"),
        ("url = \"http://a.example\"\n[local.record]\nleave_out = '['", "leave_out"),
        ('url = "http://a.example"\n[local.record]\nmesages = []', "mesages"),
        ('url = "http://a.example"\n[local.record]\nmessages = ".a"', "messages"),
    ],
    ids=[
        "unknown",
        "not a flag",
        "not an address",
        "unknown part",
        "bad pattern",
        "bad path pattern",
        "unknown record part",
        "not a list",
    ],
)
def test_names_a_setting_it_cannot_use(
    sites_file: Path, settings: str, named: str
) -> None:
    sites_file.write_text(f"[local]\n{settings}\n", encoding="utf-8")

    with pytest.raises(RunbotError) as failure:
        find("local")

    assert named in str(failure.value)


def test_a_site_like_another_differs_only_where_it_says(sites_file: Path) -> None:
    sites_file.write_text(TWO_SITES, encoding="utf-8")

    local, dev = find("local"), find("dev")

    assert local.sign_in is not None
    assert dev.sign_in is not None
    assert dev.sign_in.id == local.sign_in.id
    assert dev.sign_in.signed_in == "#logout"
    assert dev.start == "main"
    assert dev.modes == local.modes


def test_a_site_like_another_is_not_signed_in_to_unless_it_says_so(
    sites_file: Path,
) -> None:
    sites_file.write_text(TWO_SITES, encoding="utf-8")

    assert find("local").auto_login
    assert not find("dev").auto_login


def test_a_site_says_itself_which_portal_it_is(sites_file: Path) -> None:
    named = TWO_SITES.replace("[local]\n", '[local]\nportal = "창구"\n')
    sites_file.write_text(named, encoding="utf-8")

    assert find("local").portal == "창구"
    # Taken over, it would make two sites out to be the same portal.
    assert find("dev").portal == ""


def test_a_site_like_another_still_gives_its_own_address(sites_file: Path) -> None:
    no_address = TWO_SITES.replace('url = "https://dev.example/app"', "")
    sites_file.write_text(no_address, encoding="utf-8")

    with pytest.raises(RunbotError) as failure:
        find("dev")

    assert "url" in str(failure.value)


def test_refuses_sites_that_are_each_like_the_other(sites_file: Path) -> None:
    circular = TWO_SITES.replace("[local]", '[local]\nlike = "dev"')
    sites_file.write_text(circular, encoding="utf-8")

    with pytest.raises(RunbotError):
        find("dev")


@pytest.mark.parametrize(
    ("path", "address"),
    [
        ("", "http://localhost:4200/app"),
        ("main", "http://localhost:4200/app/main"),
        ("/app/pot/users?kind=1", "http://localhost:4200/app/pot/users?kind=1"),
        ("http://localhost:4200/app/main", "http://localhost:4200/app/main"),
    ],
)
def test_gives_the_full_address_of_a_page(
    sites_file: Path, path: str, address: str
) -> None:
    sites_file.write_text(TWO_SITES, encoding="utf-8")

    assert find("local").address(path) == address


@pytest.mark.parametrize(
    "path",
    [
        "/other/main",
        "/application",
        "http://localhost:4201/app/main",
        "https://x.y/app",
    ],
)
def test_refuses_an_address_outside_the_site(sites_file: Path, path: str) -> None:
    sites_file.write_text(TWO_SITES, encoding="utf-8")

    with pytest.raises(RunbotError):
        find("local").address(path)


def test_a_helper_is_let_in_only_by_the_sites_own_table(sites_file: Path) -> None:
    screens = """
[local.screens."목록"]
path = "orders"
press = { "조회" = "#look" }

[local.screens."목록".grid]
header = "th"
cells = "td"
values = ["상태"]
"""
    allowed = TWO_SITES.replace("auto_login = true", "auto_login = true\nhelper = true")
    sites_file.write_text(allowed + screens, encoding="utf-8")

    local, dev = find("local"), find("dev")

    assert local.helper
    assert local.screens["목록"].press == {"조회": "#look"}
    grid = local.screens["목록"].grid
    assert grid is not None
    assert (grid.values, grid.press_rows) == (("상태",), False)
    # The screens are the same app's, but whether they may be worked is not.
    assert dev.screens == local.screens
    assert not dev.helper


@pytest.mark.parametrize(
    ("screen", "told"),
    [
        ('press = { "조회" = "#look" }', "path이 없습니다"),
        ('path = "a"\nclick = { "조회" = "#look" }', "모르는 항목 click"),
        ('path = "a"\npress = ["#look"]', "press은 이름"),
        ('path = "a"\ngrid = { header = "th" }', "cells이 없습니다"),
    ],
)
def test_says_what_is_wrong_with_a_screen(
    sites_file: Path, screen: str, told: str
) -> None:
    sites_file.write_text(
        f'{TWO_SITES}\n[local.screens."목록"]\n{screen}\n', encoding="utf-8"
    )

    with pytest.raises(RunbotError, match=told):
        find("local")
