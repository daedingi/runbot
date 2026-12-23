"""Messages a scenario quotes, held against made-up files (see fake_words.py)."""

import dataclasses
import json
import os
import re
import unicodedata
from datetime import datetime
from pathlib import Path

import pytest
from fake_words import ENGLISH, KOREAN, write_words

from runbot.messages import Index, read_index
from runbot.quotes import (
    DIFFERENT,
    MISSING,
    NEARLY,
    SAME,
    UNFOUND,
    Quote,
    check,
    summary,
    table,
)
from runbot.scenario import Layout, Step, Words

FETCHED = datetime(2026, 11, 3, 9, 41)


@pytest.fixture
def files(tmp_path: Path) -> tuple[Path, Path]:
    """The made-up message files, both last changed at FETCHED."""
    files = write_words(tmp_path / "i18n")
    for path in files:
        os.utime(path, (FETCHED.timestamp(), FETCHED.timestamp()))
    return files


@pytest.fixture
def index(files: tuple[Path, Path], layout: Layout) -> Index:
    return read_index(files, layout, "사이트 'shop'")


def step(korean: str, english: str = "", *, number: int = 1) -> Step:
    """Make a step that expects `korean`, and `english` in the column beside it."""
    return Step(
        edition="7",
        sheet="TS-01",
        row=6 + number,
        scenario=Words(),
        case_id="TS-01-02",
        case_name=Words(),
        step=str(number),
        actor=Words(),
        portal="창구",
        description=Words("[승인]을 누른다", "Click [Approve]"),
        screen=Words(),
        expected=Words(korean, english),
        codes=(),
    )


def said(quotes: list[Quote]) -> list[tuple[str, str, str]]:
    """What each quote comes to: its verdict, its code and the wording beside it."""
    return [(quote.verdict, quote.code, quote.said) for quote in quotes]


def test_a_wording_quoted_as_the_files_have_it_is_the_same(
    index: Index, layout: Layout
) -> None:
    approve = step(
        "「승인되었습니다.(M-201)」 메시지가 표시되고 상태가 승인으로 바뀐다",
        'The message "Approved. (M-201)" is displayed and the status changes',
    )

    korean, english = check([approve], index, layout)

    assert (korean.verdict, korean.language, korean.code) == (SAME, 0, "M-201")
    assert (korean.said, korean.step) == ("승인되었습니다.", approve)
    assert korean.wording == index.said_by("M-201", 0)[0]
    assert (english.verdict, english.language, english.said) == (SAME, 1, "Approved.")
    assert english.wording == index.said_by("M-201", 1)[0]


@pytest.mark.parametrize(
    ("korean", "verdict", "wording"),
    [
        # A value written where the wording leaves a place for one.
        ("「3건을 삭제하시겠습니까?(M-202)」", SAME, "3건을 삭제하시겠습니까?"),
        ("「N건을 삭제하시겠습니까? (M-202)」", SAME, "N건을 삭제하시겠습니까?"),
        (
            "「주문 A-17의 상태가 배송 중(으)로 바뀌었습니다.(M-203)」",
            SAME,
            "주문 A-17의 상태가 배송 중(으)로 바뀌었습니다.",
        ),
        # Any text goes where a value does, so words in front pass as one.
        (
            "「정말로 오늘 주문을 취소할까요?(M-205)」",
            SAME,
            "정말로 오늘 주문을 취소할까요?",
        ),
        ("「승인 되었습니다(M-201)」", NEARLY, "승인 되었습니다"),
        ("「3 건을 삭제 하시겠습니까(M-202)」", NEARLY, "3 건을 삭제 하시겠습니까"),
        ("「승인 처리되었습니다.(M-201)」", DIFFERENT, "승인 처리되었습니다."),
        # Words in front of a wording that leaves no place for them.
        ("「주문이 승인되었습니다.(M-201)」", DIFFERENT, "주문이 승인되었습니다."),
        ("「목록에서 뺐습니다.(M-201)」", DIFFERENT, "목록에서 뺐습니다."),
        ("「없는 메시지입니다.(M-999)」", MISSING, "없는 메시지입니다."),
        # Other marks, and a code in other brackets or in none.
        ("『승인되었습니다.(M-201)』", SAME, "승인되었습니다."),
        ("\u201c승인되었습니다.(M-201)\u201d", SAME, "승인되었습니다."),
        ("'승인되었습니다.[M-201]'", SAME, "승인되었습니다."),
        ("「승인되었습니다. M-201」", SAME, "승인되었습니다."),
        # The quotation closed before the code.
        ("「승인되었습니다.」(M-201)", SAME, "승인되었습니다."),
        ("「승인 처리되었습니다.」 (M-201)", DIFFERENT, "승인 처리되었습니다."),
    ],
)
def test_holds_the_wording_in_the_quotation_marks_against_the_files(
    index: Index, layout: Layout, korean: str, verdict: str, wording: str
) -> None:
    quotes = check([step(f"{korean} 메시지가 표시된다")], index, layout)

    assert [(quote.verdict, quote.said) for quote in quotes] == [(verdict, wording)]


def test_each_code_of_a_cell_goes_with_its_own_quotation(
    index: Index, layout: Layout
) -> None:
    remove = step(
        "확인 창 「3건을 삭제하시겠습니까?(M-202)」에서 확인하면 "
        "「목록 에서 뺐습니다.(M-204)」가 표시되고, 「승인되었습니다.(M-201)」는 "
        "표시되지 않는다. 다시 누르면 「어제 주문을 취소할까요?(M-205)」가 표시된다"
    )

    quotes = check([remove], index, layout)

    assert said(quotes) == [
        (SAME, "M-202", "3건을 삭제하시겠습니까?"),
        (NEARLY, "M-204", "목록 에서 뺐습니다."),
        (SAME, "M-201", "승인되었습니다."),
        # Any text goes where a value does, but not text from before the marks.
        (SAME, "M-205", "어제 주문을 취소할까요?"),
    ]


def test_a_wording_can_have_brackets_and_quotation_marks_of_its_own(
    index: Index, layout: Layout
) -> None:
    saving = step(
        '「"이름"을 먼저 입력하세요.(M-206)」가 표시된다',
        'The "Cancel" button shows "Cancel 2 order(s)? (Yes/No) (M-205)", and '
        'saving shows "Enter "name" first. (M-206)" or '
        '"You don\'t have permission. Ask the administrator. (M-207)"',
    )

    quotes = check([saving], index, layout)

    assert said(quotes) == [
        (SAME, "M-206", '"이름"을 먼저 입력하세요.'),
        (SAME, "M-205", "Cancel 2 order(s)? (Yes/No)"),
        (SAME, "M-206", 'Enter "name" first.'),
        (SAME, "M-207", "You don't have permission. Ask the administrator."),
    ]


def test_a_wording_that_differs_is_shown_from_the_nearest_mark(
    index: Index, layout: Layout
) -> None:
    saving = step("", 'Saving shows "Type the "name" first. (M-206)"')

    quotes = check([saving], index, layout)

    # Which mark opened the quotation cannot be told; the nearest is the guess.
    assert said(quotes) == [(DIFFERENT, "M-206", "first.")]
    assert quotes[0].wording == index.said_by("M-206", 1)[0]


@pytest.mark.parametrize(
    ("korean", "verdict", "wording"),
    [
        ("[승인]을 누르면 승인되었습니다.(M-201) 가 표시된다", SAME, "승인되었습니다."),
        ("승인되었습니다. (M-201)", SAME, "승인되었습니다."),
        ("알림: 승인 되었습니다 [M-201]", NEARLY, "승인 되었습니다"),
        ("승인 처리되었습니다.(M-201) 가 표시된다", UNFOUND, ""),
        ("오류 코드 M-201 이 표시된다", UNFOUND, ""),
        ("M-201", UNFOUND, ""),
        # Marks around the code alone quote no wording.
        ("「(M-201)」가 표시된다", UNFOUND, ""),
        ("없는 코드(M-999)가 표시된다", MISSING, ""),
    ],
)
def test_without_quotation_marks_the_wording_is_looked_for_before_the_code(
    index: Index, layout: Layout, korean: str, verdict: str, wording: str
) -> None:
    quotes = check([step(korean)], index, layout)

    assert [(quote.verdict, quote.said) for quote in quotes] == [(verdict, wording)]


def test_a_wording_is_not_pieced_together_across_an_earlier_code(
    index: Index, layout: Layout
) -> None:
    moved = step(
        "「주문 A-17의 상태가 접수(M-201)」 다음에 "
        "「상태가 배송 중(으)로 바뀌었습니다.(M-203)」가 표시된다"
    )

    quotes = check([moved], index, layout)

    # Read from the first mark, the cell would fit what M-203 says: an order,
    # its status, and any text where the values go.
    assert said(quotes) == [
        (DIFFERENT, "M-201", "주문 A-17의 상태가 접수"),
        (DIFFERENT, "M-203", "상태가 배송 중(으)로 바뀌었습니다."),
    ]


def test_a_cell_is_held_against_the_files_of_its_own_language(
    index: Index, layout: Layout
) -> None:
    mixed = step(
        'The message "Approved. (M-201)" is displayed',
        "「승인되었습니다.(M-201)」 메시지가 표시된다",
    )

    quotes = check([mixed], index, layout)

    assert said(quotes) == [
        (DIFFERENT, "M-201", "Approved."),
        (DIFFERENT, "M-201", "승인되었습니다."),
    ]
    assert [quote.wording.text for quote in quotes if quote.wording] == [
        KOREAN["M-201"],
        ENGLISH["M-201"],
    ]


def test_a_code_in_one_cell_only_is_one_quote(index: Index, layout: Layout) -> None:
    approve = step("「승인되었습니다.(M-201)」가 표시된다", "A message is displayed")
    plain = step("목록이 표시된다", "The list is displayed", number=2)

    quotes = check([approve, plain], index, layout)

    assert [(quote.language, quote.step) for quote in quotes] == [(0, approve)]


def test_a_language_without_message_files_is_passed_over(
    files: tuple[Path, Path], layout: Layout
) -> None:
    korean_only = dataclasses.replace(layout, message_files=layout.message_files[:1])
    index = read_index(files, korean_only, "사이트 'shop'")
    approve = step("「승인되었습니다.(M-201)」", '"Approved. (M-201)"')

    quotes = check([approve], index, korean_only)

    assert [(quote.language, quote.verdict) for quote in quotes] == [(0, SAME)]


def test_a_wording_any_file_of_the_language_has_is_the_same(
    files: tuple[Path, Path], layout: Layout
) -> None:
    newer = files[0].with_name("newer-ko.json")
    newer.write_text(json.dumps({"M-201": "승인 처리되었습니다."}), encoding="utf-8")
    loose = dataclasses.replace(
        layout, message_files=(re.compile(r"ko\.json$"), re.compile(r"en\.json$"))
    )
    index = read_index([*files, newer], loose, "사이트 'shop'")
    approve = step(
        "「승인 처리되었습니다.(M-201)」 또는 「승인이 처리되었습니다.(M-201)」"
    )

    quotes = check([approve], index, loose)

    assert [quote.verdict for quote in quotes] == [SAME, DIFFERENT]
    assert [quote.wording.source.path for quote in quotes if quote.wording] == [
        newer,
        files[0],
    ]


def test_letters_written_as_separate_strokes_read_the_same(
    index: Index, layout: Layout
) -> None:
    # The same Korean text, stored stroke by stroke as some programs save it.
    strokes = unicodedata.normalize("NFD", "「승인되었습니다.(M-201)」가 표시된다")
    assert strokes != "「승인되었습니다.(M-201)」가 표시된다"

    quotes = check([step(strokes)], index, layout)

    assert said(quotes) == [(SAME, "M-201", "승인되었습니다.")]


def test_a_layout_without_a_code_shape_quotes_nothing(
    index: Index, layout: Layout
) -> None:
    shapeless = dataclasses.replace(layout, message_code=None)

    assert check([step("「승인되었습니다.(M-201)」")], index, shapeless) == []


def test_the_table_says_where_each_quote_is_and_what_it_was_held_against(
    files: tuple[Path, Path], index: Index, layout: Layout
) -> None:
    approve = step(
        "「승인 처리되었습니다.(M-201)」가 표시된다",
        'The message "Approved. (M-201)" is displayed',
    )
    unknown = step("「없는 메시지입니다.(M-999)」가 표시된다", number=2)
    quotes = check([approve, unknown], index, layout)

    rows = table(quotes, index, layout)

    korean, english = (str(path) for path in files)
    assert rows == [
        [
            "판정",
            "코드",
            "칸",
            "적힌 문구",
            "지금 문구",
            "판",
            "시트",
            "Case No",
            "No",
            "포털",
            "메시지 파일",
            "파일 수정 시각",
        ],
        [
            DIFFERENT,
            "M-201",
            "기대 결과",
            "승인 처리되었습니다.",
            "승인되었습니다.",
            "7",
            "TS-01",
            "TS-01-02",
            "1",
            "창구",
            korean,
            "2026-11-03 09:41",
        ],
        [
            SAME,
            "M-201",
            "Expected",
            "Approved.",
            "Approved.",
            "7",
            "TS-01",
            "TS-01-02",
            "1",
            "창구",
            english,
            "2026-11-03 09:41",
        ],
        # No file has the code: the file named is the one it was looked for in.
        [
            MISSING,
            "M-999",
            "기대 결과",
            "없는 메시지입니다.",
            "",
            "7",
            "TS-01",
            "TS-01-02",
            "2",
            "창구",
            korean,
            "2026-11-03 09:41",
        ],
    ]
    assert summary(quotes) == (
        "같음 1건, 띄어쓰기·문장부호만 다름 0건, 다름 1건, 파일에 없음 1건, "
        "문구 못 찾음 0건"
    )


def test_the_table_keeps_a_wording_s_places_for_values_open(
    index: Index, layout: Layout
) -> None:
    quotes = check([step("「3건을 삭제하시겠습니까?(M-202)」")], index, layout)

    (row,) = table(quotes, index, layout)[1:]

    assert row[3:5] == ["3건을 삭제하시겠습니까?", "{0}건을 삭제하시겠습니까?"]
