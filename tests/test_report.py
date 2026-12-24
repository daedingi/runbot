"""The draft made from a record: what it tells of each step, and what it keeps back."""

from collections.abc import Callable, Sequence
from datetime import timedelta
from pathlib import Path

import pytest
from fake_book import Line, write_book
from fake_record import ALIAS, DAY, HOST, VALUE, Run

from runbot import record, report
from runbot.errors import RunbotError
from runbot.history import read_record
from runbot.logbook import PHOTOS, STEPS
from runbot.scenario import Layout, read_steps

BOOK = {
    "TS-01": [
        Line(1, "주문을 연다", case="TS-01-01", name="주문 승인"),
        Line(2, "[승인]을 누른다", "「승인되었습니다.(M-201)」가 표시된다"),
        Line(3, "목록을 다시 조회한다"),
        Line(4, "주문을 인쇄한다"),
        Line(1, "주문을 지운다", case="TS-01-02", name="주문 삭제"),
    ],
    "TS-02": [Line(1, "정산을 연다", case="TS-02-01", name="정산")],
}
Drafted = Callable[..., report.Draft]


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    return tmp_path / "기록"


@pytest.fixture
def drafted(tmp_path: Path, folder: Path, layout: Layout) -> Drafted:
    """Make the draft of what is in the folder, held against a workbook."""

    def make(sheets: dict[str, Sequence[Line]] | None = None) -> report.Draft:
        book = write_book(tmp_path / "plan_r3.xlsx", sheets or BOOK)
        return report.draft(
            read_steps(book, layout),
            read_record(folder, layout),
            workbook=book.name,
            folder=folder.name,
        )

    return make


def part(text: str, title: str) -> list[str]:
    """Return the lines under a heading, up to the next one, without empty ones."""
    lines = text.splitlines()
    began = lines.index(title) + 1
    ended = next(
        (at for at in range(began, len(lines)) if lines[at].startswith("#")),
        len(lines),
    )
    return [line for line in lines[began:ended] if line]


def test_a_draft_as_a_whole(folder: Path, layout: Layout, drafted: Drafted) -> None:
    run = Run(folder, layout).go("1").request().request()
    run.verdict("통과", pictures=["p1.png"])
    run.go("2").request("/orders/approve", "500")
    run.message("M-204", "목록에서 뺐습니다.", stands=record.OTHER, expected="M-201")
    run.verdict(
        "실패",
        "저장이 안 됨",
        check=record.OTHER,
        expected="M-201",
        came="M-204",
        missing="M-201",
        pictures=["p2.png", "(로그인 화면)"],
    )
    run.go("3").verdict("통과")

    made = drafted()

    assert made.text == (
        """\
# 통합테스트 실측 결과 초안 (판 3, 2027-01-08)

- 시나리오: `plan_r3.xlsx` 중 기록이 있는 케이스 1개. 기록이 없는 케이스 2개는 담지 않음.
- 기록: `기록` · 실행 1번(처음 2027-01-08 09:30, 마지막 2027-01-08 09:30 시작).
- 표기: 통과 / 실패 / 막힘 / 미실시는 사람이 내린 판정. 판정 없음은 메시지나 요청 같은 기록만 있고 판정이 없는 단계, 기록 없음은 기록이 하나도 없는 단계.
- 코드를 못 찾은 문구와 사이트 밖 호스트는 옮기지 않고 건수만 적음. 문구는 기록 폴더의 메시지.csv에 있음.

## 결과 요약

| ID | 이름 | 결과 | 메모 |
|---|---|---|---|
| TS-01-01 | 주문 승인 | 통과 1·3 / 실패 2 / 기록 없음 4 | 2: 저장이 안 됨 |

## 케이스별 기록

### TS-01 TS-01 시나리오

#### TS-01-01 주문 승인

- **1 통과** (2027-01-08 09:30)
  - 요청: 2건
  - 사진: `p1.png`
- **2 실패** (2027-01-08 09:30)
  - 사유: 저장이 안 됨
  - 코드 대조: 예상과 다름 (예상 M-201, 뜬 것 M-204)
  - 메시지: 「목록에서 뺐습니다.」(M-204) - 예상과 다름
  - 요청: 1건(실패 1건: `POST /orders/approve` 500)
  - 사진: `p2.png` (안 찍은 까닭: 로그인 화면)
- **3 통과** (2027-01-08 09:30)
- 기록 없음: 4

## 예상 코드와 실제 코드가 다른 단계

되돌리거나 다른 단계에 다녀온 뒤 메시지를 다시 띄우지 않고 판정만 고친 단계도 「예상 코드 안 뜸」으로 적힘.

| 케이스 | 단계 | 판정 | 코드 대조 | 예상 코드 | 뜬 코드 | 안 뜬 예상 코드 |
|---|---|---|---|---|---|---|
| TS-01-01 | 2 | 실패 | 예상과 다름 | M-201 | M-204 | M-201 |

## 결함·문서 불일치 메모

(직접 적습니다.)

## DB에 만들거나 바꾼 것

(직접 적습니다.)

## 시험 계정·데이터

(직접 적습니다.)
"""  # noqa: E501
    )
    assert made.notices == []
    assert made.summary == (
        "판 '3'의 케이스 1개(단계 4개)를 담았습니다. "
        "통과 2건, 실패 1건, 막힘 0건, 미실시 0건, 기록 없음 1건."
    )


def test_tells_the_last_verdict_and_the_ones_before_in_a_line_each(
    folder: Path, layout: Layout, drafted: Drafted
) -> None:
    Run(folder, layout).go("1").verdict(
        "실패", "목록이 빔", came="M-204", pictures=["old.png"]
    )
    run = Run(folder, layout, DAY + timedelta(days=1)).go("1")
    run.verdict("막힘", "잘못 누름").take_back().verdict("통과", "고쳐짐")

    text = drafted().text

    assert "| TS-01-01 | 주문 승인 | 통과 1 / 기록 없음 2~4 | 1: 고쳐짐 |" in text
    assert part(text, "#### TS-01-01 주문 승인") == [
        "- **1 통과** (2027-01-09 09:30)",
        "  - 사유: 고쳐짐",
        "  - 앞선 판정: 실패 (2027-01-08 09:30) · 목록이 빔 · 뜬 코드 M-204 · "
        "사진 `old.png`",
        "  - 거둔 판정: 막힘 (2027-01-09 09:30) · 잘못 누름",
        "- 기록 없음: 2~4",
    ]
    assert "(판 3, 2027-01-08~2027-01-09)" in text


def test_a_verdict_given_again_keeps_the_messages_from_before_it_was_taken_back(
    folder: Path, layout: Layout, drafted: Drafted
) -> None:
    run = Run(folder, layout).go("2")
    run.message("M-201", "승인되었습니다.", expected="M-201", picture="m.png")
    run.verdict("실패", came="M-201", check=record.AS_EXPECTED, expected="M-201")
    # Mistyped: put right without going through the step again.
    run.take_back().verdict(
        "통과", check=record.NOT_SHOWN, expected="M-201", missing="M-201"
    )

    text = drafted().text

    assert part(text, "#### TS-01-01 주문 승인")[:4] == [
        "- **2 통과** (2027-01-08 09:30)",
        "  - 코드 대조: 예상 코드 안 뜸 (예상 M-201, 뜬 것 없음)",
        "  - 메시지: 「승인되었습니다.」(M-201) (판정을 거두기 전)",
        "  - 거둔 판정: 실패 (2027-01-08 09:30) · 뜬 코드 M-201",
    ]
    assert (
        "| TS-01-01 | 2 | 통과 | 예상 코드 안 뜸 | M-201 | 없음 | "
        "M-201(판정을 거두기 전에는 뜸) |"
    ) in text


def test_tells_a_step_without_a_verdict_from_one_without_a_record(
    folder: Path, layout: Layout, drafted: Drafted
) -> None:
    run = Run(folder, layout).go("1").note("화면이 늦게 뜸")
    run.go("2").request()
    run.message("M-204", "목록에서 뺐습니다.", stands=record.OTHER, expected="M-201")
    run.go("3").verdict("미실시").go("4").verdict("통과").take_back()

    made = drafted()

    assert "| 미실시 3 / 판정 없음 1·2·4 |" in made.text
    assert "판정 없음 3건" in made.summary
    assert part(made.text, "#### TS-01-01 주문 승인") == [
        "- **1 판정 없음**",
        "  - 메모: 화면이 늦게 뜸 (2027-01-08 09:30)",
        "- **2 판정 없음**",
        "  - 메시지: 「목록에서 뺐습니다.」(M-204) - 예상과 다름",
        "  - 요청: 1건",
        "- **3 미실시** (2027-01-08 09:30)",
        "- **4 판정 없음**",
        "  - 거둔 판정: 통과 (2027-01-08 09:30)",
    ]
    # Left without a verdict, it has no check of its own to go by.
    assert "| TS-01-01 | 2 | 판정 없음 | 예상과 다름 | M-201 | M-204 |  |" in made.text


def test_counts_what_a_judged_step_was_left_with_later(
    folder: Path, layout: Layout, drafted: Drafted
) -> None:
    run = Run(folder, layout).go("1").verdict("통과")
    run.go("1").request().request().outside(3)
    run.message("M-204", "목록에서 뺐습니다.", stands=record.OTHER, expected="M-201")

    assert part(drafted().text, "#### TS-01-01 주문 승인")[1] == (
        "  - 판정 없이 남은 기록: 메시지 1건(예상과 다름 1건), 요청 2건, "
        "사이트 밖 요청 3건"
    )


def test_a_message_the_check_of_a_verdict_leaves_out_is_listed_as_well(
    folder: Path, layout: Layout, drafted: Drafted
) -> None:
    run = Run(folder, layout).go("2")
    # Gone from the step and come back to it: the check starts afresh then.
    run.message("M-204", "목록에서 뺐습니다.", stands=record.OTHER, expected="M-201")
    run.message("M-201", "승인되었습니다.", expected="M-201")
    run.verdict("통과", check=record.AS_EXPECTED, expected="M-201", came="M-201")

    assert (
        "| TS-01-01 | 2 | 통과 | 예상과 다름(판정의 대조에는 안 든 메시지) | "
        "M-201 | M-204 |  |"
    ) in drafted().text


def test_steps_whose_code_cannot_be_told_are_named_apart(
    folder: Path, layout: Layout, drafted: Drafted
) -> None:
    run = Run(folder, layout).go("2")
    run.message("M-201 M-208", "승인되었습니다.", stands=record.AMONG, expected="M-201")
    run.verdict("통과", check=record.AMONG, expected="M-201", came="M-201 M-208")

    text = drafted().text

    assert "  - 메시지: 「승인되었습니다.」(M-201 또는 M-208)" in text.splitlines()
    assert part(text, "## 예상 코드와 실제 코드가 다른 단계") == [
        "없음.",
        "예상 코드와 문구가 같은 다른 코드가 있어 화면만으로는 가릴 수 없는 단계: "
        "TS-01-01 2.",
    ]


def test_sums_up_messages_and_requests_that_repeat(
    folder: Path, layout: Layout, drafted: Drafted
) -> None:
    run = Run(folder, layout).go("1")
    for _ in range(3):
        run.message("M-201", "승인되었습니다.", stands=record.NONE_EXPECTED)
        run.request("/orders/save", "실패: net::ERR_CONNECTION_RESET")
    run.message(
        "M-205",
        "{0} 주문을 취소할까요?",
        kind="확인 창",
        stands=record.NONE_EXPECTED,
        answer="확인",
    )
    run.request("/orders/file", "200", "본문 못 읽음, 받다가 끊김")
    # Given up by the page itself, which is no failure.
    run.request("/orders/next", "취소됨").verdict("통과", answered="M-201")

    assert part(drafted().text, "#### TS-01-01 주문 승인")[1:4] == [
        "  - 응답의 메시지 코드: M-201",
        "  - 메시지: 「승인되었습니다.」(M-201) 3번, "
        "확인 창 「{0} 주문을 취소할까요?」(M-205) → 확인",
        "  - 요청: 5건(실패 4건: `POST /orders/save` net::ERR_CONNECTION_RESET 3번, "
        "`POST /orders/file` 200 받다가 끊김)",
    ]


def test_counts_but_does_not_quote_what_is_not_to_be_handed_around(
    folder: Path, layout: Layout, drafted: Drafted
) -> None:
    run = Run(folder, layout).go("2")
    run.note(f"'접수' 창: Runbot이 사이트 'shop'에 로그인했습니다(계정 {ALIAS}).")
    run.unknown().unknown().outside(2).outside(3)
    run.verdict("실패", check=record.NOT_SHOWN, expected="M-201", missing="M-201")
    # A case that has nothing but Runbot's own note was not worked on.
    run.go("1", "TS-01-02").note(
        "'접수' 창: 사이트 'shop'에서 로그아웃하지 못했습니다."
    )

    made = drafted()

    for kept_back in (VALUE, HOST, ALIAS):
        assert kept_back not in made.text
        assert kept_back not in " ".join([made.summary, *made.notices])
    lines = made.text.splitlines()
    assert "  - 메시지: 코드 못 찾은 문구 2건" in lines
    assert "  - 요청: 사이트 밖 5건" in lines
    assert "| 예상 코드 안 뜸 | M-201 | 코드 못 찾은 문구 2건 | M-201 |" in made.text
    assert "TS-01-02" not in made.text
    assert made.notices == [
        "Runbot이 로그인·로그아웃하며 남긴 메모는 옮기지 않음: 2건."
    ]


def test_says_what_was_left_out_and_what_could_not_be_read(
    folder: Path, layout: Layout, drafted: Drafted
) -> None:
    old = Run(folder, layout, edition="2").go("1").verdict("실패", "옛 판에서")
    old.request().request()
    with (folder / STEPS).open("ab") as file:
        file.write("2027-01-08 09:30:00,끊".encode())
    Run(folder, layout, DAY + timedelta(hours=1)).go("1").verdict("통과")
    (folder / PHOTOS / "stray.png").touch()

    made = drafted()

    assert made.notices == [
        "다른 판의 기록은 담지 않음: 판 '2'(단계 1줄·요청 2줄).",
        "끊기거나 모양이 달라 읽지 못한 줄: 단계.csv 1줄.",
        "사진 폴더에 있지만 기록의 어느 줄에도 적히지 않은 사진: 1장.",
    ]
    assert all(f"- {notice}" in made.text.splitlines() for notice in made.notices)
    assert "옛 판에서" not in made.text
    assert "실행 1번" in made.text


def test_needs_a_record_of_the_edition_it_is_given(
    folder: Path, layout: Layout, drafted: Drafted
) -> None:
    Run(folder, layout, edition="2").go("1").verdict("통과")

    with pytest.raises(RunbotError) as failure:
        drafted()

    assert "판 '3'의 기록이 없습니다" in str(failure.value)
    assert "판 '2'(단계 1줄)" in str(failure.value)


def test_does_not_guess_which_of_two_steps_with_one_number_a_row_is_about(
    folder: Path, layout: Layout, drafted: Drafted
) -> None:
    run = Run(folder, layout).go("1").verdict("통과")
    run.go("2").verdict("통과").verdict("실패", "두 번째 줄")

    made = drafted(
        {
            "TS-01": [
                Line(1, "주문을 연다", case="TS-01-01", name="주문 승인"),
                Line(2, "승인한다"),
                Line(2, "반려한다"),
            ]
        }
    )

    assert "| 통과 1 / 가릴 수 없음 2 |  |" in made.text
    assert part(made.text, "#### TS-01-01 주문 승인")[1:] == [
        "- **2 가릴 수 없음**",
        "  - 판정: 통과 (2027-01-08 09:30)",
        "  - 판정: 실패 (2027-01-08 09:30) · 두 번째 줄",
    ]
    (notice,) = made.notices
    assert "TS-01 / TS-01-01 / 2" in notice


def test_keeps_what_belongs_to_no_step_of_the_workbook(
    folder: Path, layout: Layout, drafted: Drafted
) -> None:
    run = Run(folder, layout).go("1").verdict("통과")
    run.go("9").verdict("막힘", "엑셀에서 빠진 단계")
    run.past_the_end().note("전체적으로 느림").request()

    made = drafted()

    assert part(made.text, "### 엑셀의 단계에 속하지 않는 기록") == [
        "- **TS-01 / TS-01-01 / 9 막힘** (2027-01-08 09:30)",
        "  - 사유: 엑셀에서 빠진 단계",
        "- **마지막 단계를 지난 뒤 판정 없음**",
        "  - 요청: 1건",
        "  - 메모: 전체적으로 느림 (2027-01-08 09:30)",
    ]
    (notice,) = made.notices
    assert "TS-01 / TS-01-01 / 9" in notice
    # The summary counts the workbook's steps only.
    assert "막힘 0건" in made.summary


def test_text_with_marks_of_markup_stands_as_it_was_typed(
    folder: Path, layout: Layout, drafted: Drafted
) -> None:
    reason = "a | b\n<b>굵게</b> `코드` *별* 1~3, 4~5 [글](주소) \\| snake_case &lt;"
    run = Run(folder, layout).go("1").request("/a`b|c", "404")
    run.message("M-203", "주문 {0} | `상태` <b>{1}</b>", stands=record.NONE_EXPECTED)
    run.verdict("실패", reason)

    text = drafted().text

    shown = (
        r"a \| b \<b>굵게\</b> \`코드\` \*별\* 1\~3, 4\~5 [글\](주소) "
        r"\\\| snake_case \&lt;"
    )
    # One row of the table still, with no more cells than its header has.
    row = f"| TS-01-01 | 주문 승인 | 실패 1 / 기록 없음 2~4 | 1: {shown} |"
    assert row in text.splitlines()
    assert f"  - 사유: {shown}" in text.splitlines()
    assert "  - 요청: 1건(실패 1건: ``POST /a`b|c`` 404)" in text.splitlines()
    wording = r"「주문 {0} \| \`상태\` \<b>{1}\</b>」(M-203)"
    assert f"  - 메시지: {wording}" in text.splitlines()


@pytest.mark.parametrize(
    ("steps", "named"),
    [
        (["1"], "1"),
        (["1", "2"], "1·2"),
        (["1", "2", "3", "5"], "1~3·5"),
        (["1", "2", "3", "5", "6", "7"], r"1\~3·5\~7"),
        (["01", "02", "03"], "01·02·03"),
        (["1-1", "1-2", "가", "9", "10", "11"], "1-1·1-2·가·9~11"),
    ],
)
def test_names_steps_that_follow_on_each_other_as_a_span(
    steps: list[str], named: str
) -> None:
    assert report._calm(report._plain_steps(steps)) == named
