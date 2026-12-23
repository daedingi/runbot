"""The shape of a request and of its answer, told without their values."""

import json

import pytest

from runbot.traffic import answer, asked, lists, named, sent

# What a person might have typed: none of it may come back out.
VALUES = ("홍길동", "S3cret", "비밀.txt", "2026-01-01")


@pytest.mark.parametrize(
    ("query", "fields"),
    [
        ("", []),
        ("page=1&size=", ["page", "size(빔)"]),
        # A field given several times is one field, empty only if all of it is.
        ("id=3&id=4&id=", ["id"]),
        ("flag", ["flag(빔)"]),
        ("q=%20", ["q(빔)"]),
        ("name=%ED%99%8D%EA%B8%B8%EB%8F%99", ["name"]),
    ],
)
def test_names_the_fields_an_address_asks_with(query: str, fields: list[str]) -> None:
    assert asked(query) == fields


def test_names_the_fields_of_a_json_body_and_marks_the_empty_ones() -> None:
    body = {
        "name": "홍길동",
        "memo": "",
        "age": 0,
        "agreed": False,
        "tags": [],
        "rows": [{"password": "S3cret"}, {"password": ""}],
        "extra": None,
        "period": {"from": "2026-01-01", "to": "", "more": {"deep": {"deeper": 1}}},
        "nothing": {},
    }

    fields = sent(json.dumps(body).encode(), "application/json")

    assert fields == [
        "name",
        "memo(빔)",
        # Nought and no are answers, not blanks.
        "age",
        "agreed",
        "tags(빔)",
        # A list is counted, and what its rows hold is left alone.
        "rows(2건)",
        "extra(빔)",
        "period.from",
        "period.to(빔)",
        "period.more.deep",
        "nothing(빔)",
    ]
    assert not any(value in " ".join(fields) for value in VALUES)


@pytest.mark.parametrize(
    ("body", "kind", "fields"),
    [
        (None, "application/json", []),
        (b"", "application/json", []),
        # Sent as JSON without saying so, as a page's own script often does.
        (b'{"id": 7, "memo": ""}', "text/plain;charset=UTF-8", ["id", "memo(빔)"]),
        (b"[1, 2, 3]", "application/json", ["(목록 3건)"]),
        (b'"S3cret"', "application/json", ["(값 하나)"]),
        (b"<order>S3cret</order>", "application/xml", ["(본문 있음)"]),
        (
            b"user=tester&password=&remember=on",
            "application/x-www-form-urlencoded; charset=UTF-8",
            ["user", "password(빔)", "remember"],
        ),
    ],
)
def test_names_the_fields_a_body_sends(
    body: bytes | None, kind: str, fields: list[str]
) -> None:
    assert sent(body, kind) == fields


def test_names_the_fields_of_a_form_sent_in_parts() -> None:
    mark = "----RunbotFormBoundaryX7Yz"
    parts = [
        'Content-Disposition: form-data; name="title"\r\n\r\n홍길동',
        'Content-Disposition: form-data; name="memo"\r\n\r\n',
        'Content-Disposition: form-data; name="file"; filename="비밀.txt"\r\n'
        "Content-Type: text/plain\r\n\r\nS3cret",
    ]
    body = "".join(f"--{mark}\r\n{part}\r\n" for part in parts) + f"--{mark}--\r\n"

    fields = sent(body.encode(), f"multipart/form-data; boundary={mark}")

    # Of a file, only that it is one: its own name is a value too.
    assert fields == ["title", "memo(빔)", "file(파일)"]


def test_keeps_a_request_with_endless_fields_short() -> None:
    many = {f"field{number}": number for number in range(55)}
    long = {"가" * 200: 1}

    fields = sent(json.dumps(many).encode(), "application/json")

    assert len(fields) == 41
    assert fields[-1] == "(그 밖 15개)"
    assert sent(json.dumps(long).encode(), "application/json") == ["가" * 60 + "…"]


def test_counts_the_rows_of_each_list_in_an_answer() -> None:
    data = {
        "rows": [{"buyer": "홍길동"}, {"buyer": "S3cret"}, {"buyer": ""}],
        "paging": {"sizes": [10, 20], "deep": {"deeper": {"deepest": [1]}}},
        "total": 3,
        "none": [],
    }

    assert lists(data) == ["rows 3건", "paging.sizes 2건", "none 0건"]
    assert lists([1, 2]) == ["(목록) 2건"]
    assert lists("S3cret") == []


def test_reads_an_answer_only_if_it_is_json() -> None:
    assert answer(b'\xef\xbb\xbf{"rows": []}') == {"rows": []}
    assert answer(b"<html>S3cret</html>") is None
    assert answer(b"") is None


def test_finds_what_the_named_fields_of_an_answer_say() -> None:
    data = {
        "result": {"messageCode": " M-201 ", "detail": {"messageCode": "M-204"}},
        # A row's own field of that name is data, not the answer's message.
        "rows": [{"messageCode": "M-999"}],
        "messageCode": 7,
        "message": "M-207",
        "blank": {"messageCode": "  "},
    }

    assert named(data, ["messageCode"]) == ["M-201", "M-204"]
    assert named(data, ["message", "messageCode"]) == ["M-201", "M-204", "M-207"]
    assert named(data, []) == []
    assert named(["M-201"], ["messageCode"]) == []
