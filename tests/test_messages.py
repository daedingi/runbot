"""The message index, read from made-up message files (see fake_words.py)."""

import dataclasses
import json
import os
import re
from datetime import datetime
from pathlib import Path

import pytest
from fake_words import ENGLISH, KOREAN, write_words

from runbot import messages, sweep
from runbot.errors import RunbotError
from runbot.messages import Index, Source, Wording, read_index
from runbot.scenario import Layout

WHERE = "사이트 'shop'"


def wording(text: str) -> Wording:
    """Make the wording of a made-up code, from a file that need not exist."""
    return Wording("M-000", text, Source(Path("ko.json"), datetime(2026, 1, 1)))


def test_reads_what_each_code_says_in_each_language(
    tmp_path: Path, layout: Layout
) -> None:
    korean, english = write_words(tmp_path)

    index = read_index([korean, english], layout, WHERE)

    (approved,) = index.said_by("M-201", 0)
    assert (approved.code, approved.text) == ("M-201", "승인되었습니다.")
    assert approved.source.path == korean
    assert [said.text for said in index.said_by("M-201", 1)] == ["Approved."]
    assert [[source.path for source in sources] for sources in index.sources] == [
        [korean],
        [english],
    ]
    assert index.said_by("M-999", 0) == ()


def test_keeps_only_the_keys_shaped_like_a_code(tmp_path: Path, layout: Layout) -> None:
    korean, english = write_words(
        tmp_path,
        korean={
            **KOREAN,
            "LBL_M-201": "라벨",
            "M-2010": "코드보다 긴 키",
            "M-301": 7,
            "M-302": None,
            "M-303": ["목록"],
        },
    )

    index = read_index([korean, english], layout, WHERE)

    assert sorted(index.wordings[0]) == sorted(
        key for key in KOREAN if key.startswith("M-")
    )


def test_reads_a_wording_on_one_line_without_the_spaces_around_it(
    tmp_path: Path, layout: Layout
) -> None:
    korean, english = write_words(
        tmp_path,
        korean={
            "M-401": "  저장되었습니다.  ",
            "M-402": "첫 줄입니다.\n둘째 줄입니다.",
            "M-403": "첫 줄입니다.<br>둘째 줄입니다.<BR />셋째 줄입니다.",
        },
    )

    index = read_index([korean, english], layout, WHERE)

    assert {code: said[0].text for code, said in index.wordings[0].items()} == {
        "M-401": "저장되었습니다.",
        "M-402": "첫 줄입니다. 둘째 줄입니다.",
        "M-403": "첫 줄입니다. 둘째 줄입니다. 셋째 줄입니다.",
    }
    # The made-up files have both: a space left at the end, and a line break.
    assert index.said_by("M-207", 1)[0].text == (
        "You don't have permission. Ask the administrator."
    )


def test_spells_a_key_the_way_a_sweep_does(tmp_path: Path, layout: Layout) -> None:
    labels = {
        "note": {"01": "첫 쪽지", "more": {"02": "둘째 쪽지"}},
        " M-204 ": "목록에서 뺐습니다.",
        "LBL_NAME": "이름",
    }
    korean, english = write_words(tmp_path, korean=labels)
    dotted = dataclasses.replace(
        layout, message_code=re.compile(r"note\.(?:more\.)?\d{2}|M-\d{3}")
    )

    index = read_index([korean, english], dotted, WHERE)

    assert sorted(index.wordings[0]) == ["M-204", "note.01", "note.more.02"]
    # Both read the same files, so they must agree on what a key is.
    assert {key for key, _ in messages._flat(labels, "")} == set(
        sweep._flat_keys(labels, "")
    )


def test_sorts_the_files_into_languages_by_their_names(
    tmp_path: Path, layout: Layout
) -> None:
    korean, english = write_words(tmp_path)
    # A site lists its other label files too; one of them is not even JSON.
    labels = tmp_path / "labels-ko.json"
    labels.write_text("{", encoding="utf-8")

    index = read_index([labels, english, korean], layout, WHERE)

    assert index.said_by("M-204", 0)[0].text == "목록에서 뺐습니다."
    assert index.said_by("M-204", 1)[0].text == "Taken off the list."


def test_names_the_language_that_has_no_file(tmp_path: Path, layout: Layout) -> None:
    korean, _english = write_words(tmp_path)

    with pytest.raises(RunbotError) as failure:
        read_index([korean], layout, WHERE)

    assert WHERE in str(failure.value)
    assert r"^en\.json$" in str(failure.value)


def test_names_the_file_it_cannot_read(tmp_path: Path, layout: Layout) -> None:
    korean, english = write_words(tmp_path)
    english.write_text('{"M-201": ', encoding="utf-8")

    with pytest.raises(RunbotError) as failure:
        read_index([korean, english], layout, WHERE)

    assert str(english) in str(failure.value)


@pytest.mark.parametrize("unset", ["message_code", "message_files"])
def test_needs_the_layout_to_say_what_codes_and_message_files_look_like(
    tmp_path: Path, layout: Layout, unset: str
) -> None:
    files = write_words(tmp_path)
    lacking = (
        dataclasses.replace(layout, message_code=None)
        if unset == "message_code"
        else dataclasses.replace(layout, message_files=())
    )

    with pytest.raises(RunbotError) as failure:
        read_index(files, lacking, WHERE)

    assert unset in str(failure.value)


def test_says_when_each_file_was_last_changed(tmp_path: Path, layout: Layout) -> None:
    korean, english = write_words(tmp_path)
    fetched = datetime(2026, 11, 3, 9, 41)
    os.utime(korean, (fetched.timestamp(), fetched.timestamp()))

    index = read_index([korean, english], layout, WHERE)

    assert index.sources[0][0].changed == fetched
    assert index.said_by("M-201", 0)[0].source.changed == fetched
    assert index.sources[1][0].changed != fetched


def test_keeps_every_wording_when_the_files_of_a_language_disagree(
    tmp_path: Path, layout: Layout
) -> None:
    korean, english = write_words(tmp_path)
    newer = tmp_path / "newer-ko.json"
    newer.write_text(
        json.dumps({"M-201": "승인 처리되었습니다.", "M-204": "목록에서 뺐습니다."}),
        encoding="utf-8",
    )
    loose = dataclasses.replace(
        layout, message_files=(re.compile(r"ko\.json$"), re.compile(r"en\.json$"))
    )

    index = read_index([korean, newer, english], loose, WHERE)

    assert [(said.text, said.source.path) for said in index.said_by("M-201", 0)] == [
        ("승인되었습니다.", korean),
        ("승인 처리되었습니다.", newer),
    ]
    # Worded the same in both: once is enough.
    assert [said.source.path for said in index.said_by("M-204", 0)] == [korean]
    assert [source.path for source in index.sources[0]] == [korean, newer]


@pytest.mark.parametrize(
    ("text", "said", "fits"),
    [
        ("승인되었습니다.", "승인되었습니다.", True),
        ("승인되었습니다.", "승인되었습니다", False),
        ("승인되었습니다.", "주문이 승인되었습니다.", False),
        ("승인되었습니다.", "승인되었습니다. 감사합니다.", False),
        ("{0}건을 삭제하시겠습니까?", "3건을 삭제하시겠습니까?", True),
        ("{0}건을 삭제하시겠습니까?", "N건을 삭제하시겠습니까?", True),
        ("{0}건을 삭제하시겠습니까?", "{0}건을 삭제하시겠습니까?", True),
        ("{0}건을 삭제하시겠습니까?", "건을 삭제하시겠습니까?", True),
        ("{0}건을 삭제하시겠습니까?", "3건을 삭제할까요?", False),
        (
            "주문 {0}의 상태가 {1}(으)로 바뀌었습니다.",
            "주문 A-17의 상태가 배송 중(으)로 바뀌었습니다.",
            True,
        ),
        (
            "주문 {0}의 상태가 {1}(으)로 바뀌었습니다.",
            "주문 A-17의 상태가 배송 중으로 바뀌었습니다.",
            False,
        ),
        # What looks like a pattern is plain text in a wording.
        ("정말입니까? (예/아니오)", "정말입니까? (예/아니오)", True),
        ("정말입니까? (예/아니오)", "정말입니까 (예/아니오)", False),
        ("a.c", "abc", False),
    ],
)
def test_text_fits_a_wording_with_any_text_where_a_value_goes(
    text: str, said: str, fits: bool
) -> None:
    assert wording(text).fits(said) is fits


@pytest.mark.parametrize(
    ("text", "said", "fits"),
    [
        ("승인되었습니다.", "승인 되었습니다", True),
        ("승인되었습니다.", "승인되었습니다!", True),
        ("{0}건을 삭제하시겠습니까?", "3 건을 삭제 하시겠습니까", True),
        ("Cancel {0} order(s)? (Yes/No)", "Cancel 2 orders (Yes/No)?", True),
        ("승인되었습니다.", "승인되었읍니다.", False),
        ("Approved.", "approved.", False),
        # A wording with no letters of its own would be nearly anything.
        ("{0}", "아무 말", False),
        ("?!", "?", False),
    ],
)
def test_text_nearly_fits_a_wording_when_only_spacing_and_punctuation_differ(
    text: str, said: str, fits: bool
) -> None:
    assert wording(text).nearly_fits(said) is fits


def test_finds_a_wording_at_the_end_of_a_passage() -> None:
    approved = wording("승인되었습니다.")
    asked = wording("{0}건을 삭제하시겠습니까?")

    assert approved.tail_of("[승인]을 누르면 승인되었습니다.") == "승인되었습니다."
    assert approved.tail_of("승인되었습니다. 라는 알림") is None
    assert approved.tail_of("[승인]을 누르면 승인 되었습니다") is None
    assert asked.tail_of("확인 창에 {0}건을 삭제하시겠습니까?") == asked.text
    # Where a value goes there is no telling where the wording starts.
    assert asked.tail_of("확인 창에 3건을 삭제하시겠습니까?") == (
        "확인 창에 3건을 삭제하시겠습니까?"
    )


def test_finds_a_wording_at_the_end_of_a_passage_but_for_its_spacing() -> None:
    approved = wording("승인되었습니다.")

    assert (
        approved.near_tail_of("[승인]을 누르면 승인 되었습니다 ") == "승인 되었습니다"
    )
    assert approved.near_tail_of("[승인]을 누르면 승인되었습니다!") == "승인되었습니다!"
    assert approved.near_tail_of("[승인]을 누르면 반려되었습니다.") is None
    assert wording("{0}").near_tail_of("아무 말") is None


def test_the_made_up_files_word_every_code_in_both_languages() -> None:
    assert sorted(KOREAN) == sorted(ENGLISH)


def told(index: Index, said: str, *, nearly: bool = False) -> list[str]:
    """The codes a piece of text can be, likeliest first."""
    return [wording.code for wording in index.saying(said, nearly=nearly)]


def test_tells_the_code_of_a_message_by_what_a_screen_shows(
    tmp_path: Path, layout: Layout
) -> None:
    index = read_index(write_words(tmp_path), layout, WHERE)

    # In whichever language the screen is showing.
    assert told(index, "승인되었습니다.") == ["M-201"]
    assert told(index, "Approved.") == ["M-201"]
    # With values where the wording leaves a place open.
    assert told(index, "3건을 삭제하시겠습니까?") == ["M-202"]
    assert told(index, "주문 A-17의 상태가 배송 중(으)로 바뀌었습니다.") == ["M-203"]
    # On the lines a screen breaks it into, and with the spaces around it.
    assert told(index, "  권한이 없습니다.\n관리자에게 문의하세요. ") == ["M-207"]
    assert told(index, "처음 보는 문구입니다.") == []
    assert told(index, "") == []
    (wording,) = index.saying("3건을 삭제하시겠습니까?")
    assert wording.text == "{0}건을 삭제하시겠습니까?"


def test_tells_every_code_that_shares_a_wording(tmp_path: Path, layout: Layout) -> None:
    korean, english = write_words(
        tmp_path,
        korean={**KOREAN, "M-208": KOREAN["M-204"], "M-209": f" {KOREAN['M-204']}  "},
        english={**ENGLISH, "M-208": "Removed.", "M-209": ENGLISH["M-204"]},
    )
    index = read_index([korean, english], layout, WHERE)

    assert told(index, KOREAN["M-204"]) == ["M-204", "M-208", "M-209"]
    assert told(index, ENGLISH["M-204"]) == ["M-204", "M-209"]
    assert told(index, "Removed.") == ["M-208"]


def test_the_most_literal_wording_comes_first(tmp_path: Path, layout: Layout) -> None:
    korean, english = write_words(
        tmp_path,
        korean={
            "M-301": "{0}",
            "M-302": "{0}시겠습니까?",
            "M-303": "{0}건을 삭제하시겠습니까?",
            "M-304": "3건을 삭제하시겠습니까?",
            "M-305": "{0}건{1}",
            "M-306": "예",
        },
        english={},
    )
    index = read_index([korean, english], layout, WHERE)

    # The one that says it outright, then the ones that leave less and less
    # of it to the values. Two are passed over: nearly all of them is a place
    # for a value, and they would fit almost anything.
    assert told(index, "3건을 삭제하시겠습니까?") == ["M-304", "M-303", "M-302"]
    assert told(index, "아무 말") == []
    # A wording with no place for a value is told however short it is.
    assert told(index, "예") == ["M-306"]


def test_tells_a_code_by_a_wording_that_differs_in_spacing_only_when_asked(
    tmp_path: Path, layout: Layout
) -> None:
    index = read_index(write_words(tmp_path), layout, WHERE)

    assert told(index, "승인 되었습니다") == []
    assert told(index, "승인 되었습니다", nearly=True) == ["M-201"]
    assert told(index, "3 건을 삭제 하시겠습니까", nearly=True) == ["M-202"]
    assert told(index, "반려되었습니다.", nearly=True) == []
