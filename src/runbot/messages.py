"""The messages an app shows, by their code, as its label files word them now.

A label file gives each key a piece of text in one language. The keys shaped
like a message code are the app's messages: what it says in a notice or in a
window that asks to confirm. A wording can leave a place open for a value,
written `{0}`, `{1}` and so on.

The index read here says what a code stands for in each language, whether a
piece of text is that wording, and which codes a piece of text can be. Text
is held against a wording on one line, without the spaces around it, and a
place left open for a value takes any text.
"""

import json
import re
import unicodedata
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from functools import cache
from pathlib import Path

from runbot.errors import RunbotError
from runbot.scenario import Layout, settings_file

# A place a wording leaves open for a value.
_HOLDER = re.compile(r"\{\d+\}")
# A line break written into a wording. A page shows it as one, and whoever
# copies the wording down writes a space or nothing.
_BREAK = re.compile(r"<br\s*/?>", re.IGNORECASE)
# How many letters and digits of its own a wording with places for values
# needs before text can be told by it.
_OWN = 4


@dataclass(frozen=True)
class Source:
    """A label file, and when it was last changed."""

    path: Path
    changed: datetime


@dataclass(frozen=True)
class Wording:
    """What a code says in one language, as one label file has it."""

    code: str
    # On one line, with the places for values still open.
    text: str
    source: Source

    def fits(self, said: str) -> bool:
        """Say whether `said` is this wording, with any text where a value goes."""
        return _shape(self.text).fullmatch(said) is not None

    def nearly_fits(self, said: str) -> bool:
        """Say whether `said` is this wording but for its spacing and punctuation."""
        shape = _bare_shape(self.text)
        return shape is not None and shape.fullmatch(_bare(said)) is not None

    def tail_of(self, passage: str) -> str | None:
        """Return the end of `passage` that is this wording, if it ends with it."""
        if passage.endswith(self.text):
            # Copied out with its places for values still open: this much
            # is the wording, and what stands before it is not.
            return self.text
        found = _tail(_shape(self.text)).search(passage)
        return found.group().strip() if found else None

    def near_tail_of(self, passage: str) -> str | None:
        """Return the end of `passage` that is this wording but for its spacing
        and punctuation, if it ends with such a one."""
        shape = _bare_shape(self.text)
        if shape is None:
            return None
        # Where each letter and digit of the passage stands in it.
        kept = [at for at, mark in enumerate(passage) if mark.isalnum()]
        found = _tail(shape).search("".join(passage[at] for at in kept))
        if found is None:
            return None
        return passage[kept[found.start()] :].strip()


@dataclass(frozen=True)
class Index:
    """What every message code says, in each language the layout names files for.

    The languages keep the layout's order: the first is the language of the
    first column where a workbook gives a text in two.
    """

    # For each language, the files read for it.
    sources: tuple[tuple[Source, ...], ...]
    # For each language, what each code says. A code has more than one wording
    # only when the files of that language word it differently.
    wordings: tuple[Mapping[str, tuple[Wording, ...]], ...]

    def said_by(self, code: str, language: int) -> tuple[Wording, ...]:
        """Return what `code` says in a language: nothing when no file has it."""
        return self.wordings[language].get(code, ())

    def saying(self, said: str, *, nearly: bool = False) -> tuple[Wording, ...]:
        """Return the wordings a piece of text can be, in any language.

        `said` is text as a page shows it, with values where a wording leaves
        a place open. Several codes can share a wording, and text can fit more
        than one wording, so all that fit come back: the most literal first,
        the one that leaves the least to the values. With `nearly`, spacing
        and punctuation are not held against the text.

        A wording that is nearly all places for values would fit almost
        anything, and is passed over.
        """
        text = _one_line(said)
        # Stripped once here, not once for each of the thousands of wordings.
        bare = _bare(text)
        found = [
            wording
            for language in self.wordings
            for known in language.values()
            for wording in known
            if _tells(wording.text)
            and (
                _nearly(wording.text, bare)
                if nearly
                else _shape(wording.text).fullmatch(text) is not None
            )
        ]
        return tuple(sorted(found, key=lambda wording: _open(wording.text)))


def read_index(files: Sequence[Path], layout: Layout, where: str) -> Index:
    """Read the messages in `files`, sorted into the languages of the layout.

    A file belongs to the language whose pattern its name fits, and of a file
    only the keys shaped like a message code are kept. `where` says whose
    files these are, for the errors. Nothing is written.
    """
    code = layout.message_code
    unset = "message_code" if code is None else "message_files"
    if code is None or not layout.message_files:
        raise RunbotError(
            f"양식 설정({settings_file()})에 {unset}가 없습니다. "
            "메시지 코드의 모양과 메시지 파일 이름의 모양을 적어야 "
            "메시지를 견줄 수 있습니다."
        )

    sources: list[tuple[Source, ...]] = []
    wordings: list[dict[str, tuple[Wording, ...]]] = []
    for named in layout.message_files:
        chosen = [path for path in files if named.search(path.name)]
        if not chosen:
            raise RunbotError(
                f"{where}: label_files에 이름이 '{named.pattern}'에 맞는 파일이 "
                f"없습니다. 양식 설정({settings_file()})의 message_files를 확인하세요."
            )
        read: list[Source] = []
        said: dict[str, tuple[Wording, ...]] = {}
        for path in chosen:
            source, entries = _read(path)
            read.append(source)
            for key, text in entries:
                known = said.get(key, ())
                if code.fullmatch(key) and all(text != one.text for one in known):
                    said[key] = (*known, Wording(key, text, source))
        sources.append(tuple(read))
        wordings.append(said)
    return Index(tuple(sources), tuple(wordings))


def _read(path: Path) -> tuple[Source, list[tuple[str, str]]]:
    """Read one label file: when it was changed, and each key with its text."""
    try:
        changed = datetime.fromtimestamp(path.stat().st_mtime)
        labels = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as error:
        raise RunbotError(f"{path}: 메시지 파일을 읽을 수 없습니다.") from error
    entries = [
        (key, _one_line(value))
        for key, value in _flat(labels, "")
        if isinstance(value, str)
    ]
    return Source(path, changed), entries


def _flat(labels: object, prefix: str) -> Iterator[tuple[str, object]]:
    """Yield every key of a label file with what it stands for.

    A key is spelled the way a sweep spells it (see `sweep._flat_keys`): nested
    keys joined by a dot, without the spaces around.
    """
    if isinstance(labels, dict):
        for key, value in labels.items():
            if isinstance(value, dict):
                yield from _flat(value, f"{prefix}{key}.")
            else:
                yield f"{prefix}{key}".strip(), value


def _one_line(text: str) -> str:
    """Return a wording the way a cell of a workbook is read: on one line."""
    return " ".join(_BREAK.sub(" ", unicodedata.normalize("NFC", text)).split())


def _bare(text: str) -> str:
    """Return the letters and digits of `text`, dropping all that is between."""
    return "".join(mark for mark in text if mark.isalnum())


@cache
def _open(text: str) -> tuple[int, int]:
    """Return how much a wording leaves open, to sort the most literal first:
    how many places for values it has, and (negated) how many letters and
    digits are its own."""
    parts = _HOLDER.split(text)
    return len(parts) - 1, -sum(len(_bare(part)) for part in parts)


def _tells(text: str) -> bool:
    """Say whether a wording has enough of its own to tell a piece of text by."""
    places, own = _open(text)
    return places == 0 or -own >= _OWN


def _nearly(text: str, bare: str) -> bool:
    """Say whether letters and digits are those of a wording, values aside."""
    shape = _bare_shape(text)
    return shape is not None and shape.fullmatch(bare) is not None


@cache
def _shape(text: str) -> re.Pattern[str]:
    """Return a wording as a pattern: its own text, and any text for a value."""
    parts = (re.escape(part) for part in _HOLDER.split(text))
    return re.compile(".*?".join(parts), re.DOTALL)


@cache
def _bare_shape(text: str) -> re.Pattern[str] | None:
    """Return a wording as a pattern of its letters and digits alone.

    None for a wording that has none of its own, which would fit anything.
    """
    parts = [_bare(part) for part in _HOLDER.split(text)]
    if not any(parts):
        return None
    return re.compile(".*?".join(parts), re.DOTALL)


@cache
def _tail(shape: re.Pattern[str]) -> re.Pattern[str]:
    """Return the pattern that finds `shape` at the end of a passage."""
    return re.compile(f"(?:{shape.pattern})\\Z", re.DOTALL)
