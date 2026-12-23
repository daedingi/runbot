"""What a request asked for and what came back, told without any of the values.

A request to an app carries what a person typed, and its answer carries the
app's data: names, numbers, sometimes a password. A record that gets handed
around has no place for those. What it can keep is the shape: which fields
were sent and whether each was empty, how many rows a list in the answer
holds, and which message the answer names.

Nothing here keeps a value. A field's name is taken to be no value, which is
wrong for a request that uses its values as names.
"""

import json
from collections.abc import Iterator, Sequence
from email import message_from_bytes
from email.policy import HTTP
from urllib.parse import parse_qsl

EMPTY = "빔"
# How deep the fields of a field of a field are followed.
_DEEP = 3
# How many names one request or one answer may add to a record.
_MOST = 40
# A name longer than this is more likely a value than a name.
_LONG = 60


def asked(query: str) -> list[str]:
    """Return the fields an address asks with, after its `?`, each marked if empty."""
    return _marked(parse_qsl(query, keep_blank_values=True))


def sent(body: bytes | None, kind: str) -> list[str]:
    """Return the fields a request's body sends, each marked if empty.

    `kind` is the content type the request gives its body. A body that is
    neither a form nor JSON is only said to be there.
    """
    if not body:
        return []
    # Looked at in lower case, but passed on as it is: the mark that divides
    # the parts of a form is spelled out in it.
    if "multipart/form-data" in kind.lower():
        return _marked(_parts(body, kind))
    text = body.decode("utf-8", errors="replace")
    if "x-www-form-urlencoded" in kind.lower():
        return _marked(parse_qsl(text, keep_blank_values=True))
    # An app often sends JSON without saying that it is JSON.
    try:
        data = json.loads(text)
    except ValueError:
        return ["(본문 있음)"]
    if isinstance(data, dict):
        return _capped(list(_fields(data, "", _DEEP)))
    if isinstance(data, list):
        return [f"(목록 {len(data)}건)"]
    return ["(값 하나)"]


def answer(body: bytes) -> object | None:
    """Return what an answer says, if it is JSON, and None if it is not."""
    try:
        data: object = json.loads(body.decode("utf-8-sig", errors="replace"))
    except ValueError:
        return None
    return data


def lists(data: object) -> list[str]:
    """Return each list in an answer by its field's name, with how many rows it has."""
    if isinstance(data, list):
        return [f"(목록) {len(data)}건"]
    return _capped([f"{name} {size}건" for name, size in _lists(data, "", _DEEP)])


def named(data: object, names: Sequence[str]) -> list[str]:
    """Return what the fields called one of `names` say, wherever they are in an answer.

    These are values. They are for the caller to look a message's code up by,
    not for the record.
    """
    return list(_named(data, frozenset(names), _DEEP + 1))


def _fields(data: dict[str, object], prefix: str, deep: int) -> Iterator[str]:
    for key, value in data.items():
        name = f"{prefix}{_name(key)}"
        if value is None or value == "" or value == [] or value == {}:
            yield f"{name}({EMPTY})"
        elif isinstance(value, list):
            yield f"{name}({len(value)}건)"
        elif isinstance(value, dict) and deep > 1:
            yield from _fields(value, f"{name}.", deep - 1)
        else:
            yield name


def _lists(data: object, prefix: str, deep: int) -> Iterator[tuple[str, int]]:
    if not isinstance(data, dict) or deep < 1:
        return
    for key, value in data.items():
        name = f"{prefix}{_name(key)}"
        if isinstance(value, list):
            yield name, len(value)
        else:
            yield from _lists(value, f"{name}.", deep - 1)


def _named(data: object, names: frozenset[str], deep: int) -> Iterator[str]:
    if not isinstance(data, dict) or deep < 1:
        return
    for key, value in data.items():
        if key in names and isinstance(value, str) and value.strip():
            yield value.strip()
        else:
            yield from _named(value, names, deep - 1)


def _parts(body: bytes, kind: str) -> list[tuple[str, str]]:
    """Return the fields of a multipart form, each with what stands for its value."""
    head = f"Content-Type: {kind}\r\n\r\n".encode()
    form = message_from_bytes(head + body, policy=HTTP)
    found: list[tuple[str, str]] = []
    for part in form.iter_parts():
        name = part.get_param("name", header="content-disposition")
        if not isinstance(name, str):
            continue
        content = part.get_payload(decode=True)
        filled = "x" if isinstance(content, bytes) and content.strip() else ""
        # A file's own name is a value, so only that it is a file is kept.
        found.append((f"{name}(파일)" if part.get_filename() else name, filled))
    return found


def _marked(pairs: Sequence[tuple[str, str]]) -> list[str]:
    """Return each field's name once, marked empty when none of its values is filled."""
    filled: dict[str, bool] = {}
    for key, value in pairs:
        name = _name(key)
        filled[name] = filled.get(name, False) or bool(value.strip())
    return _capped(
        [name if full else f"{name}({EMPTY})" for name, full in filled.items()]
    )


def _name(key: object) -> str:
    text = " ".join(str(key).split())
    return text if len(text) <= _LONG else f"{text[:_LONG]}…"


def _capped(names: list[str]) -> list[str]:
    if len(names) <= _MOST:
        return names
    return [*names[:_MOST], f"(그 밖 {len(names) - _MOST}개)"]
