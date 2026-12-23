"""Pairing the steps of two editions by their wording. All steps are made up."""

from collections.abc import Sequence

import pytest
from fake_book import english

from runbot.editions import (
    GONE,
    MUTUAL,
    NEW,
    NEW_ONLY,
    OLD_ONLY,
    SAME,
    Pair,
    compare,
    summary,
    table,
)
from runbot.scenario import Layout, Step, Words

# What a step says: what to do, and what should come of it.
SIGN_IN = (
    "관리자 계정으로 포털에 로그인한다",
    "첫 화면이 표시되고 오른쪽 위에 사용자 이름이 보인다",
)
OPEN_ORDERS = (
    "주문 관리 메뉴에서 주문 목록 화면을 연다",
    "오늘 접수된 주문이 목록에 표시된다",
)
FIND_ORDER = (
    "주문 번호를 입력하고 [조회]를 누른다",
    "입력한 번호의 주문 한 건이 목록에 표시된다",
)
APPROVE = (
    "주문을 선택하고 [승인]을 누른다",
    "「승인되었습니다.(M-201)」 메시지가 표시되고 상태가 승인으로 바뀐다",
)
OPEN_MEMBERS = (
    "회원 관리 메뉴에서 회원 목록 화면을 연다",
    "가입한 회원이 목록에 표시된다",
)
SUSPEND = (
    "회원을 선택하고 [정지]를 누른다",
    "「정지되었습니다.(M-305)」 메시지가 표시되고 상태가 정지로 바뀐다",
)
PRINT_BILL = (
    "정산 메뉴에서 이번 달 청구서를 인쇄한다",
    "청구서가 PDF 파일로 내려받아진다",
)


def step(
    case: str,
    number: int,
    action: str,
    expected: str = "",
    *,
    edition: str = "1",
    actor: str = "담당자",
    screen: str = "[창구] 접수 > 목록",
    action_en: str | None = None,
    expected_en: str | None = None,
) -> Step:
    """Make a step of the case `case`, whose sheet is named after its scenario."""
    return Step(
        edition=edition,
        sheet=case.rsplit("-", 1)[0],
        row=0,
        scenario=Words(),
        case_id=case,
        case_name=Words(),
        step=str(number),
        actor=Words(actor, english(actor)),
        portal="",
        description=Words(action, english(action) if action_en is None else action_en),
        screen=Words(screen, english(screen)),
        expected=Words(
            expected, english(expected) if expected_en is None else expected_en
        ),
        codes=(),
    )


def reworded(wording: tuple[str, str]) -> tuple[str, str]:
    """Say the same thing the way a later edition might."""
    action, expected = wording
    return (
        action.replace("누른다", "클릭한다").replace("화면을 연다", "화면으로 이동한다")
        + " (필수)",
        "결과: "
        + expected.replace("표시된다", "나타난다").replace("보인다", "나타난다"),
    )


def where(found: Step | None) -> str:
    return "" if found is None else f"{found.case_id}#{found.step}"


def outcome(pairs: Sequence[Pair]) -> list[tuple[str, str, str]]:
    """Which step pairs with which, and who picked whom, in the order given."""
    return [(where(pair.new), where(pair.old), pair.chosen_by) for pair in pairs]


OLD = [
    step("TS-07-01", 1, *SIGN_IN),
    step("TS-07-01", 2, *OPEN_ORDERS),
    step("TS-07-01", 3, *APPROVE),
    step("TS-07-02", 1, *SIGN_IN),
    step("TS-07-02", 2, *OPEN_MEMBERS),
    step("TS-07-02", 3, *SUSPEND),
]


def test_an_edition_beside_itself_pairs_every_step_with_itself(layout: Layout) -> None:
    steps = [
        *OLD,
        # A case that says exactly what another one says.
        step("TS-07-03", 1, *SIGN_IN),
        step("TS-07-03", 2, *OPEN_ORDERS),
        step("TS-07-03", 3, *APPROVE),
        # A case that says the same thing twice.
        step("TS-08-01", 1, *FIND_ORDER),
        step("TS-08-01", 2, *APPROVE),
        step("TS-08-01", 3, *FIND_ORDER),
        step("TS-08-01", 4, *SUSPEND),
    ]

    pairs = compare(steps, steps, layout)

    assert [pair.new for pair in pairs] == steps
    assert all(pair.old is pair.new for pair in pairs)
    assert {(pair.verdict, pair.likeness, pair.chosen_by) for pair in pairs} == {
        (SAME, 100, MUTUAL)
    }


def test_pairs_steps_by_what_they_say_not_by_their_numbers(layout: Layout) -> None:
    # Renumbered, in another order, and every sentence written anew.
    new = [
        step("TS-21-01", 1, *reworded(SIGN_IN), edition="2"),
        step("TS-21-01", 2, *reworded(OPEN_MEMBERS), edition="2"),
        step("TS-21-01", 3, *reworded(SUSPEND), edition="2"),
        step("TS-21-02", 1, *reworded(SIGN_IN), edition="2"),
        step("TS-21-02", 2, *reworded(OPEN_ORDERS), edition="2"),
        step("TS-21-02", 3, *reworded(APPROVE), edition="2"),
    ]

    pairs = compare(OLD, new, layout)

    # The sign-in reads the same in both cases; each goes with its own case.
    assert outcome(pairs) == [
        ("TS-21-01#1", "TS-07-02#1", MUTUAL),
        ("TS-21-01#2", "TS-07-02#2", MUTUAL),
        ("TS-21-01#3", "TS-07-02#3", MUTUAL),
        ("TS-21-02#1", "TS-07-01#1", MUTUAL),
        ("TS-21-02#2", "TS-07-01#2", MUTUAL),
        ("TS-21-02#3", "TS-07-01#3", MUTUAL),
    ]
    assert {pair.verdict for pair in pairs} == {"설명·예상 결과 바뀜"}
    assert all(pair.likeness is not None and pair.likeness < 100 for pair in pairs)


@pytest.mark.parametrize(
    ("change", "verdict", "changed"),
    [
        ({}, "그대로", ()),
        ({"action": "주문을 고르고 [승인]을 누른다"}, "설명 바뀜", ("할 일",)),
        ({"action_en": "Pick the order and press [Approve]"}, "설명 바뀜", ("Action",)),
        (
            {"expected": "「승인했습니다.(M-201)」 메시지가 표시되고 상태가 바뀐다"},
            "예상 결과 바뀜",
            ("기대 결과",),
        ),
        (
            {"action": "주문을 고르고 [승인]을 누른다", "expected_en": "Approved."},
            "설명·예상 결과 바뀜",
            ("할 일", "Expected"),
        ),
        ({"actor": "검토자"}, "그 밖의 칸 바뀜", ("담당", "Role")),
        ({"screen": "[심사] 주문 > 승인"}, "그 밖의 칸 바뀜", ("화면", "Screen")),
        (
            {"action": "주문을 고르고 [승인]을 누른다", "actor": "검토자"},
            "설명 바뀜",
            ("할 일", "담당", "Role"),
        ),
    ],
    ids=[
        "nothing",
        "description",
        "description in the second language only",
        "expected result",
        "both",
        "actor only",
        "screen only",
        "description and actor",
    ],
)
def test_says_what_differs_between_a_step_and_the_one_it_came_from(
    layout: Layout, change: dict[str, str], verdict: str, changed: tuple[str, ...]
) -> None:
    said = {
        "action": APPROVE[0],
        "expected": APPROVE[1],
        "action_en": "Select the order and press [Approve]",
        "expected_en": "The message is shown and the status changes.",
    }
    old = [step("TS-07-01", 1, **said)]
    new = [step("TS-07-01", 1, **(said | change), edition="2")]

    (pair,) = compare(old, new, layout)

    assert (pair.verdict, pair.changed) == (verdict, changed)
    # Only steps that say the same, word for word, are 100 alike.
    assert (pair.likeness == 100) == (verdict in ("그대로", "그 밖의 칸 바뀜"))
    assert pair.likeness is not None
    assert pair.likeness >= 60


def test_a_step_with_nothing_like_it_is_new_or_gone(layout: Layout) -> None:
    old = [*OLD, step("TS-09-01", 1, *PRINT_BILL)]
    new = [
        *OLD,
        step("TS-07-02", 4, "회원에게 안내 메일을 보낸다", "메일 한 통이 발송된다"),
    ]

    pairs = compare(old, new, layout)

    assert outcome(pairs)[-2:] == [("TS-07-02#4", "", ""), ("", "TS-09-01#1", "")]
    added, removed = pairs[-2:]
    assert (added.verdict, removed.verdict) == (NEW, GONE)
    # The closest the other edition has is named, for a person to overrule.
    assert added.nearest is not None
    assert added.nearest in old
    assert removed.nearest is not None
    assert removed.nearest in new
    assert added.likeness is not None
    assert removed.likeness is not None
    assert max(added.likeness, removed.likeness) < 60
    assert summary(pairs) == (
        "그대로 6건, 설명 바뀜 0건, 예상 결과 바뀜 0건, 설명·예상 결과 바뀜 0건, "
        "그 밖의 칸 바뀜 0건, 새로 생김 1건, 없어짐 1건"
    )


def test_steps_merged_into_one_all_pair_with_it(layout: Layout) -> None:
    old = [
        step("TS-07-01", 1, *SIGN_IN),
        step("TS-07-01", 2, *OPEN_ORDERS),
        step("TS-07-04", 1, *SIGN_IN),
        step("TS-07-04", 2, *OPEN_ORDERS),
    ]
    new = [
        step("TS-21-01", 1, *SIGN_IN, edition="2"),
        step("TS-21-01", 2, *OPEN_ORDERS, edition="2"),
    ]

    pairs = compare(old, new, layout)

    assert outcome(pairs) == [
        ("TS-21-01#1", "TS-07-01#1", MUTUAL),
        ("TS-21-01#1", "TS-07-04#1", OLD_ONLY),
        ("TS-21-01#2", "TS-07-01#2", MUTUAL),
        ("TS-21-01#2", "TS-07-04#2", OLD_ONLY),
    ]
    assert {pair.verdict for pair in pairs} == {SAME}


def test_a_step_copied_into_two_cases_pairs_with_both(layout: Layout) -> None:
    old = [step("TS-07-01", 1, *SIGN_IN), step("TS-07-01", 2, *OPEN_ORDERS)]
    new = [
        step("TS-21-01", 1, *SIGN_IN, edition="2"),
        step("TS-21-01", 2, *OPEN_ORDERS, edition="2"),
        step("TS-21-02", 1, *SIGN_IN, edition="2"),
        step("TS-21-02", 2, *PRINT_BILL, edition="2"),
    ]

    pairs = compare(old, new, layout)

    assert outcome(pairs) == [
        ("TS-21-01#1", "TS-07-01#1", MUTUAL),
        ("TS-21-01#2", "TS-07-01#2", MUTUAL),
        ("TS-21-02#1", "TS-07-01#1", NEW_ONLY),
        ("TS-21-02#2", "", ""),
    ]


def test_a_step_said_twice_in_a_case_keeps_its_place(layout: Layout) -> None:
    old = [
        step("TS-08-01", 1, *FIND_ORDER),
        step("TS-08-01", 2, *APPROVE),
        step("TS-08-01", 3, *FIND_ORDER),
        step("TS-08-01", 4, *SUSPEND),
    ]
    # A step was put in front, so every number moved on by one.
    new = [
        step("TS-30-01", 1, *SIGN_IN, edition="2"),
        step("TS-30-01", 2, *reworded(FIND_ORDER), edition="2"),
        step("TS-30-01", 3, *reworded(APPROVE), edition="2"),
        step("TS-30-01", 4, *reworded(FIND_ORDER), edition="2"),
        step("TS-30-01", 5, *reworded(SUSPEND), edition="2"),
    ]

    pairs = compare(old, new, layout)

    assert outcome(pairs) == [
        ("TS-30-01#1", "", ""),
        ("TS-30-01#2", "TS-08-01#1", MUTUAL),
        ("TS-30-01#3", "TS-08-01#2", MUTUAL),
        ("TS-30-01#4", "TS-08-01#3", MUTUAL),
        ("TS-30-01#5", "TS-08-01#4", MUTUAL),
    ]


def test_cases_that_say_the_same_are_paired_one_to_one(layout: Layout) -> None:
    old = [
        step("TS-07-01", 1, *SIGN_IN),
        step("TS-07-01", 2, *OPEN_ORDERS),
        step("TS-07-03", 1, *SIGN_IN),
        step("TS-07-03", 2, *OPEN_ORDERS),
    ]
    new = [
        step("TS-21-05", 1, *reworded(SIGN_IN), edition="2"),
        step("TS-21-05", 2, *reworded(OPEN_ORDERS), edition="2"),
        step("TS-21-06", 1, *reworded(SIGN_IN), edition="2"),
        step("TS-21-06", 2, *reworded(OPEN_ORDERS), edition="2"),
    ]

    pairs = compare(old, new, layout)

    assert outcome(pairs) == [
        ("TS-21-05#1", "TS-07-01#1", MUTUAL),
        ("TS-21-05#2", "TS-07-01#2", MUTUAL),
        ("TS-21-06#1", "TS-07-03#1", MUTUAL),
        ("TS-21-06#2", "TS-07-03#2", MUTUAL),
    ]


def test_a_case_that_grew_is_told_from_one_that_starts_the_same_way(
    layout: Layout,
) -> None:
    short = [SIGN_IN, OPEN_ORDERS]
    grown = [SIGN_IN, OPEN_ORDERS, FIND_ORDER, APPROVE, PRINT_BILL]
    old = [
        *(step("TS-07-01", at, *said) for at, said in enumerate(short, start=1)),
        *(step("TS-07-02", at, *said) for at, said in enumerate(grown, start=1)),
    ]
    # The longer case comes first here, and every sentence is written anew.
    new = [
        *(
            step("TS-21-01", at, *reworded(said), edition="2")
            for at, said in enumerate(grown, start=1)
        ),
        *(
            step("TS-21-02", at, *reworded(said), edition="2")
            for at, said in enumerate(short, start=1)
        ),
    ]

    pairs = compare(old, new, layout)

    assert outcome(pairs) == [
        *((f"TS-21-01#{at}", f"TS-07-02#{at}", MUTUAL) for at in range(1, 6)),
        *((f"TS-21-02#{at}", f"TS-07-01#{at}", MUTUAL) for at in range(1, 3)),
    ]


def test_a_case_merged_into_another_is_not_taken_for_one_that_starts_the_same_way(
    layout: Layout,
) -> None:
    old = [
        step("TS-07-01", 1, *SIGN_IN),
        step("TS-07-01", 2, *OPEN_ORDERS),
        step("TS-07-01", 3, *APPROVE),
        step("TS-07-02", 1, *SIGN_IN),
        step("TS-07-02", 2, *OPEN_MEMBERS),
    ]
    new = [
        # Both old cases, made one.
        step("TS-21-01", 1, *reworded(SIGN_IN), edition="2"),
        step("TS-21-01", 2, *reworded(OPEN_ORDERS), edition="2"),
        step("TS-21-01", 3, *reworded(APPROVE), edition="2"),
        step("TS-21-01", 4, *reworded(OPEN_MEMBERS), edition="2"),
        # A case that is new, though it opens the way the old ones did and
        # goes on a little like the second of them.
        step("TS-21-02", 1, *reworded(SIGN_IN), edition="2"),
        step("TS-21-02", 2, "회원 관리 메뉴를 닫는다", "메뉴가 닫힌다", edition="2"),
    ]

    pairs = compare(old, new, layout)

    assert outcome(pairs) == [
        ("TS-21-01#1", "TS-07-01#1", MUTUAL),
        ("TS-21-01#1", "TS-07-02#1", OLD_ONLY),
        ("TS-21-01#2", "TS-07-01#2", MUTUAL),
        ("TS-21-01#3", "TS-07-01#3", MUTUAL),
        ("TS-21-01#4", "TS-07-02#2", MUTUAL),
        ("TS-21-02#1", "TS-07-02#1", NEW_ONLY),
        ("TS-21-02#2", "", ""),
    ]


def test_a_repeated_step_that_lost_its_twin_goes_with_the_nearer_one(
    layout: Layout,
) -> None:
    old = [
        step("TS-08-01", 1, *FIND_ORDER),
        step("TS-08-01", 2, *OPEN_ORDERS),
        step("TS-08-01", 3, *APPROVE),
        step("TS-08-01", 4, *SUSPEND),
        step("TS-08-01", 5, *FIND_ORDER),
    ]
    new = [
        step("TS-30-01", 1, *reworded(OPEN_ORDERS), edition="2"),
        step("TS-30-01", 2, *reworded(APPROVE), edition="2"),
        step("TS-30-01", 3, *reworded(SUSPEND), edition="2"),
        step("TS-30-01", 4, *reworded(FIND_ORDER), edition="2"),
    ]

    pairs = compare(old, new, layout)

    # Both old steps say what the one new step says; the last of the case is
    # where the new one stands, and the other is left for a person to judge.
    assert outcome(pairs) == [
        ("TS-30-01#1", "TS-08-01#2", MUTUAL),
        ("TS-30-01#2", "TS-08-01#3", MUTUAL),
        ("TS-30-01#3", "TS-08-01#4", MUTUAL),
        ("TS-30-01#4", "TS-08-01#1", OLD_ONLY),
        ("TS-30-01#4", "TS-08-01#5", MUTUAL),
    ]


def test_the_cutoff_says_how_alike_two_steps_must_read_to_be_one(
    layout: Layout,
) -> None:
    old = [step("TS-07-01", 1, *APPROVE)]
    new = [step("TS-21-01", 1, *reworded(APPROVE), edition="2")]

    (paired,) = compare(old, new, layout)
    apart = compare(old, new, layout, cutoff=100)

    assert paired.likeness is not None
    assert 60 <= paired.likeness < 100
    assert outcome(apart) == [("TS-21-01#1", "", ""), ("", "TS-07-01#1", "")]
    # What would have been the pair is still named, with how alike it reads.
    assert [(pair.nearest, pair.likeness) for pair in apart] == [
        (old[0], paired.likeness),
        (new[0], paired.likeness),
    ]


def test_finds_a_step_among_many_that_read_differently(layout: Layout) -> None:
    others = [
        step(
            "TS-40-01",
            number,
            f"{number}번 창고의 재고 목록을 연다",
            f"{number}번 창고의 재고가 표시된다",
        )
        for number in range(1, 41)
    ]
    old = [*others[:25], step("TS-07-01", 3, *APPROVE), *others[25:]]
    new = [step("TS-21-02", 3, *reworded(APPROVE), edition="2")]

    pairs = compare(old, new, layout)

    assert outcome(pairs)[0] == ("TS-21-02#3", "TS-07-01#3", MUTUAL)
    assert [pair.verdict for pair in pairs[1:]] == [GONE] * 40


def test_steps_that_differ_only_in_a_number_still_find_each_other(
    layout: Layout,
) -> None:
    def stock(case: str, number: int, shelf: int, edition: str) -> Step:
        return step(
            case,
            number,
            f"{shelf}번 창고의 재고 목록을 연다",
            f"{shelf}번 창고의 재고가 표시된다",
            edition=edition,
        )

    # Nearly every letter is in both steps of an edition, and in the other's too.
    old = [stock("TS-40-01", 1, 1, "1"), stock("TS-40-01", 2, 2, "1")]
    new = [stock("TS-41-01", 1, 3, "2"), stock("TS-41-01", 2, 4, "2")]

    pairs = compare(old, new, layout)

    assert outcome(pairs) == [
        ("TS-41-01#1", "TS-40-01#1", MUTUAL),
        ("TS-41-01#2", "TS-40-01#2", MUTUAL),
    ]
    assert all(pair.likeness is not None and pair.likeness >= 90 for pair in pairs)


def test_pairs_steps_when_only_one_edition_has_a_second_language(
    layout: Layout,
) -> None:
    old = [
        step("TS-07-01", 1, *SIGN_IN, action_en="", expected_en=""),
        step("TS-07-01", 2, *APPROVE, action_en="", expected_en=""),
    ]
    new = [
        step("TS-07-01", 1, *SIGN_IN, edition="2"),
        step("TS-07-01", 2, *APPROVE, edition="2"),
    ]

    pairs = compare(old, new, layout)

    assert outcome(pairs) == [
        ("TS-07-01#1", "TS-07-01#1", MUTUAL),
        ("TS-07-01#2", "TS-07-01#2", MUTUAL),
    ]
    assert {(pair.verdict, pair.changed) for pair in pairs} == {
        ("설명·예상 결과 바뀜", ("Action", "Expected"))
    }
    # Not the same wording, however alike the part both have reads.
    assert {pair.likeness for pair in pairs} == {99}


def test_an_empty_edition_leaves_every_step_new_or_gone(layout: Layout) -> None:
    assert [pair.verdict for pair in compare(OLD, [], layout)] == [GONE] * 6
    assert [pair.verdict for pair in compare([], OLD, layout)] == [NEW] * 6
    assert [pair.likeness for pair in compare([], OLD, layout)] == [None] * 6


def test_lays_the_pairs_out_under_the_headers_of_the_workbook(layout: Layout) -> None:
    old = [step("TS-07-01", 3, *APPROVE), step("TS-09-01", 1, *PRINT_BILL)]
    new = [step("TS-21-02", 5, *APPROVE, edition="2", actor="검토자")]

    rows = table(compare(old, new, layout), layout)

    assert rows[0] == [
        "판정",
        "닮은 정도",
        "고른 쪽",
        "바뀐 칸",
        *["새 판", "새 시트", "새 Case No", "새 No"],
        *["옛 판", "옛 시트", "옛 Case No", "옛 No"],
        *["새 담당", "옛 담당", "새 화면", "옛 화면"],
        *["새 할 일", "옛 할 일", "새 기대 결과", "옛 기대 결과"],
        *["새 Role", "옛 Role", "새 Screen", "옛 Screen"],
        *["새 Action", "옛 Action", "새 Expected", "옛 Expected"],
        "가까운 후보",
    ]
    assert rows[1] == [
        "그 밖의 칸 바뀜",
        "100",
        "서로",
        "담당, Role",
        *["2", "TS-21", "TS-21-02", "5"],
        *["1", "TS-07", "TS-07-01", "3"],
        *["검토자", "담당자", "[창구] 접수 > 목록", "[창구] 접수 > 목록"],
        *[APPROVE[0], APPROVE[0], APPROVE[1], APPROVE[1]],
        *["검토자 (EN)", "담당자 (EN)"],
        *["[창구] 접수 > 목록 (EN)", "[창구] 접수 > 목록 (EN)"],
        *[english(APPROVE[0]), english(APPROVE[0])],
        *[english(APPROVE[1]), english(APPROVE[1])],
        "",
    ]
    gone = rows[2]
    assert gone[:4] == ["없어짐", gone[1], "", ""]
    assert gone[4:12] == ["", "", "", "", "1", "TS-09", "TS-09-01", "1"]
    assert gone[-1] == "TS-21 / TS-21-02 / 5"
    assert len(rows) == 3
    assert {len(row) for row in rows} == {29}
