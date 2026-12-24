"""Who sits where, from the settings, the registered accounts and a made-up workbook."""

from collections.abc import Sequence
from pathlib import Path

import pytest
from conftest import describe_app
from fake_app import PASSWORD, SECOND_PASSWORD, SECOND_USER, USER
from fake_book import BARE, Line, write_book

from runbot.accounts import block, register
from runbot.errors import RunbotError
from runbot.scenario import Step, read_layout, read_steps
from runbot.seats import NOBODY, Seat, Seating, plan
from runbot.sites import Site, find

SEATS = """
[people."접수"]
actors = ["담당자", "접수 담당자"]
accounts = ["clerk", "clerk-twin"]

[people."승인자"]
accounts = ["boss"]
"""
ROLES = ("접수 담당자", "승인자", "담당자", "감사자", "접수 담당자")


@pytest.fixture(autouse=True)
def settings(sites_file: Path) -> None:
    """Two sites that take registered accounts, and three accounts on them."""
    described = describe_app("http://shop.example")
    sites_file.write_text(
        f'{described}\n[twin]\nlike = "app"\nurl = "http://twin.example/app"\n'
        "auto_login = true\n",
        encoding="utf-8",
    )
    register("clerk", "app", USER, PASSWORD)
    register("clerk-twin", "twin", USER, PASSWORD)
    register("boss", "app", SECOND_USER, SECOND_PASSWORD)


def steps_of(tmp_path: Path, roles: Sequence[str] = ROLES) -> list[Step]:
    """The steps of a workbook in which the people of `roles` take turns."""
    lines = [
        Line(number, "주문을 살펴본다", case="TS-01-01", role=role)
        for number, role in enumerate(roles, start=1)
    ]
    book = write_book(tmp_path / "plan_r1.xlsx", {"TS-01": lines})
    return read_steps(book, read_layout())


def seated(
    tmp_path: Path,
    scenario_file: Path,
    seats: str = SEATS,
    on: Sequence[str] = ("app",),
    roles: Sequence[str] = ROLES,
) -> tuple[Seating, list[Step]]:
    scenario_file.write_text(BARE + seats, encoding="utf-8")
    steps = steps_of(tmp_path, roles)
    chosen: list[Site] = [find(name) for name in on]
    return plan(read_layout(), steps, chosen), steps


def test_seats_the_actors_as_the_settings_group_them(
    tmp_path: Path, scenario_file: Path
) -> None:
    seating, steps = seated(tmp_path, scenario_file)

    assert [seating.of(step).name for step in steps] == [
        "접수",
        "승인자",
        "접수",
        # Nobody listed them, so they have a seat to themselves.
        "감사자",
        "접수",
    ]
    assert seating.of(steps[0]) == Seat(
        "접수", ("담당자", "접수 담당자"), {"app": "clerk"}
    )
    # A seat that lists nobody is the seat of the actor it is named after.
    assert seating.of(steps[1]) == Seat("승인자", ("승인자",), {"app": "boss"})
    assert seating.of(steps[3]) == Seat("감사자", ("감사자",))
    assert [seat.name for seat in seating.among(steps)] == ["접수", "승인자", "감사자"]
    assert [seat.name for seat in seating.among(steps[3:])] == ["감사자", "접수"]
    assert seating.notices == []


def test_signs_in_only_on_the_sites_that_are_recorded(
    tmp_path: Path, scenario_file: Path
) -> None:
    both, steps = seated(tmp_path, scenario_file, on=["app", "twin"])
    other, _ = seated(tmp_path, scenario_file, on=["twin"])

    assert both.of(steps[0]).accounts == {"app": "clerk", "twin": "clerk-twin"}
    assert other.of(steps[0]).accounts == {"twin": "clerk-twin"}
    # An account for a site that is not recorded is no use to the run.
    assert other.of(steps[1]).accounts == {}
    assert other.notices == []


def test_finds_a_seat_by_its_name_or_by_an_actor_of_it(
    tmp_path: Path, scenario_file: Path
) -> None:
    seating, _ = seated(tmp_path, scenario_file)

    assert [
        seat.name if (seat := seating.named(asked)) else None
        for asked in ("접수", "담당자", " 접수  담당자 ", "감사자", "검토자", "")
    ] == ["접수", "접수", "접수", "감사자", None, None]


def test_an_actor_named_like_a_seat_sits_there(
    tmp_path: Path, scenario_file: Path
) -> None:
    seats = '[people."감사자"]\nactors = ["검토자"]\naccounts = ["boss"]\n'

    seating, steps = seated(tmp_path, scenario_file, seats, roles=("감사자", "검토자"))

    assert [seating.of(step).name for step in steps] == ["감사자", "감사자"]
    assert seating.of(steps[0]).accounts == {"app": "boss"}


def test_a_step_that_names_nobody_has_a_seat_all_the_same(
    tmp_path: Path, scenario_file: Path
) -> None:
    seating, steps = seated(tmp_path, scenario_file, roles=("", "담당자"))

    assert [seating.of(step).name for step in steps] == [NOBODY, "접수"]


def test_refuses_an_account_nobody_registered(
    tmp_path: Path, scenario_file: Path
) -> None:
    seats = SEATS.replace('"boss"', '"bos"')

    with pytest.raises(RunbotError) as failure:
        seated(tmp_path, scenario_file, seats)

    assert "'bos'" in str(failure.value)
    assert "runbot account add" in str(failure.value)


def test_refuses_two_accounts_of_one_site_at_a_seat(
    tmp_path: Path, scenario_file: Path
) -> None:
    seats = SEATS.replace('"clerk-twin"', '"spare"')
    register("spare", "app", SECOND_USER, SECOND_PASSWORD)

    with pytest.raises(RunbotError) as failure:
        seated(tmp_path, scenario_file, seats)

    assert "'접수'" in str(failure.value)
    assert "clerk, spare" in str(failure.value)


def test_leaves_a_seat_to_a_person_when_its_account_may_not_be_signed_in(
    tmp_path: Path, scenario_file: Path, sites_file: Path
) -> None:
    block("boss", "사이트가 거절했습니다")
    # The other site has not said that it may be signed in to.
    settings = sites_file.read_text(encoding="utf-8")
    not_allowed = 'url = "http://twin.example/app"\nauto_login = true\n'
    assert not_allowed in settings
    sites_file.write_text(
        settings.replace(not_allowed, 'url = "http://twin.example/app"\n'),
        encoding="utf-8",
    )

    seating, steps = seated(tmp_path, scenario_file, on=["app", "twin"])

    assert seating.of(steps[0]).accounts == {"app": "clerk"}
    assert seating.of(steps[1]).accounts == {}
    stopped, refused = sorted(seating.notices)
    assert stopped.startswith("창 '승인자': 계정 'boss': 자동 로그인이 멈춰 있습니다")
    assert refused.startswith("창 '접수': 사이트 'twin': 자동 로그인이 허용되어")
    assert all(notice.endswith("직접 로그인하세요.") for notice in seating.notices)
    # Neither notice gives away what the accounts sign in with.
    for secret in (USER, PASSWORD, SECOND_USER, SECOND_PASSWORD):
        assert secret not in "".join(seating.notices)


def test_a_seat_starts_at_the_site_the_settings_name(
    tmp_path: Path, scenario_file: Path
) -> None:
    seats = '[people."감사자"]\nstart_site = "twin"\n'

    seating, steps = seated(tmp_path, scenario_file, seats, on=["app", "twin"])

    assert seating.of(steps[3]) == Seat("감사자", ("감사자",), start_site="twin")
    assert seating.of(steps[0]).start_site == ""
    assert seating.notices == []

    # Not one of the sites of this run: said, and left to the first of them.
    seating, steps = seated(tmp_path, scenario_file, seats, on=["app"])

    assert seating.of(steps[3]).start_site == ""
    assert seating.notices == [
        "창 '감사자': 시작 사이트 'twin'은 이번에 기록하는 사이트가 아니어서, "
        "첫 사이트의 시작 화면으로 엽니다."
    ]


def test_refuses_a_start_site_there_is_no_such_site_of(
    tmp_path: Path, scenario_file: Path
) -> None:
    with pytest.raises(RunbotError, match="twni"):
        seated(tmp_path, scenario_file, '[people."감사자"]\nstart_site = "twni"\n')


def test_says_so_when_the_settings_name_an_actor_the_workbook_lacks(
    tmp_path: Path, scenario_file: Path
) -> None:
    seating, _ = seated(tmp_path, scenario_file, roles=("접수 담당자", "감사자"))

    assert seating.notices == [
        "창 '접수'에 적힌 사람 담당자: 이 엑셀의 단계에는 없습니다.",
        "창 '승인자'에 적힌 사람 승인자: 이 엑셀의 단계에는 없습니다.",
    ]


def test_needs_the_workbook_to_say_who_does_a_step(
    tmp_path: Path, scenario_file: Path
) -> None:
    without = BARE.replace('actor = ["담당", "Role"]', "")
    assert without != BARE
    scenario_file.write_text(without + SEATS, encoding="utf-8")
    steps = steps_of(tmp_path)

    with pytest.raises(RunbotError) as failure:
        plan(read_layout(), steps, [find("app")])

    assert "actor" in str(failure.value)
