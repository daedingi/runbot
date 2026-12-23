"""Where a scenario quotes the app's messages, held against the message files.

A step's expected result names the message it expects by its code and writes
the wording out beside it, in quotation marks: 「승인되었습니다.(M-201)」. Wordings
change while a scenario is being written, and a code can be mistyped, so each
place a code stands is held against what the code says in the files now.

The table this makes is for a person to go through. It says what the files
say, not what the app shows: the files on this machine are as new as the last
time they were fetched.
"""

import re
import unicodedata
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass

from runbot.messages import Index, Wording
from runbot.scenario import Layout, Step

SAME, NEARLY, DIFFERENT = "같음", "띄어쓰기·문장부호만 다름", "다름"
MISSING, UNFOUND = "파일에 없음", "문구 못 찾음"
VERDICTS = (SAME, NEARLY, DIFFERENT, MISSING, UNFOUND)

# A mark that closes a quotation, and the mark that opens one it closes.
_OPENED_BY = {
    "」": "「",
    "』": "『",
    "\u201d": "\u201c",  # curly double quotation marks
    "\u2019": "\u2018",  # curly single quotation marks
    '"': '"',
    "'": "'",
}
# A bracket a code can stand in, and the bracket that closes it.
_CLOSED_BY = {
    "(": ")",
    "[": "]",
    "\uff08": "\uff09",  # full-width parentheses
}


@dataclass(frozen=True)
class Quote:
    """One place where a step names a message code, and how it stands."""

    verdict: str
    step: Step
    # Which of the workbook's languages the cell is in: 0 or 1.
    language: int
    code: str
    # The wording the cell gives beside the code. Empty when none was found.
    said: str
    # What the code says in the files, which `said` was held against. None
    # when no file has the code.
    wording: Wording | None


def check(steps: Sequence[Step], index: Index, layout: Layout) -> list[Quote]:
    """Hold every message the steps quote against what its code says now.

    Returns one quote for each place a code stands in an expected result, in
    the order of the steps. A cell is held against the files of its own
    language; a language the index has no files for is passed over.
    """
    shaped = layout.message_code
    if shaped is None:
        return []
    quotes: list[Quote] = []
    for step in steps:
        for language, cell in enumerate(step.expected[: len(index.sources)]):
            text = unicodedata.normalize("NFC", cell)
            # Where the text that belongs to the next code starts.
            floor = 0
            for found in shaped.finditer(text):
                quoted, lead, floor = _beside(text, floor, found)
                quotes.append(_held(step, language, found.group(), quoted, lead, index))
    return quotes


def table(quotes: Sequence[Quote], index: Index, layout: Layout) -> list[list[str]]:
    """Lay the quotes out as rows under a header, one row a quote."""
    rows = [
        [
            "판정",
            "코드",
            "칸",
            "적힌 문구",
            "지금 문구",
            "판",
            "시트",
            layout.case_id,
            layout.step,
            "포털",
            "메시지 파일",
            "파일 수정 시각",
        ]
    ]
    for quote in quotes:
        step, wording = quote.step, quote.wording
        # A code no file has was looked for in every file of its language.
        sources = (wording.source,) if wording else index.sources[quote.language]
        rows.append(
            [
                quote.verdict,
                quote.code,
                layout.expected[quote.language],
                quote.said,
                wording.text if wording else "",
                step.edition,
                step.sheet,
                step.case_id,
                step.step,
                step.portal,
                ", ".join(str(source.path) for source in sources),
                ", ".join(f"{source.changed:%Y-%m-%d %H:%M}" for source in sources),
            ]
        )
    return rows


def summary(quotes: Sequence[Quote]) -> str:
    """Say in one line how many quotes there are of each verdict."""
    counted = Counter(quote.verdict for quote in quotes)
    return ", ".join(f"{verdict} {counted[verdict]}건" for verdict in VERDICTS)


def _beside(text: str, floor: int, found: re.Match[str]) -> tuple[list[str], str, int]:
    """Read what a cell gives beside a code.

    Returns the wording the code is quoted with, as each way of reading the
    quotation marks gives it, likeliest first; then all the text that leads up
    to the code, from `floor` on; then where the text after the code starts.
    The readings are none when the code is not part of a quotation.
    """
    lead = text[floor : found.start()].rstrip()
    end = found.end()
    if lead[-1:] in _CLOSED_BY:
        if text[end : end + 1] == _CLOSED_BY[lead[-1]]:
            end += 1
        lead = lead[:-1].rstrip()
    mark = text[end : end + 1]
    if mark in _OPENED_BY:
        # 「wording (code)」: the code is inside the quotation marks.
        end += 1
    elif lead[-1:] in _OPENED_BY:
        # 「wording」 (code): the code comes right after them.
        mark, lead = lead[-1], lead[:-1]
    else:
        return [], lead, end
    opening = _OPENED_BY[mark]
    # The nearest opening mark is the likeliest. One further back is tried as
    # well, for a wording that has such a mark inside it.
    starts = [at for at, char in enumerate(lead) if char == opening]
    return [lead[at + 1 :].strip() for at in reversed(starts)], lead, end


def _held(
    step: Step,
    language: int,
    code: str,
    quoted: Sequence[str],
    lead: str,
    index: Index,
) -> Quote:
    """Return the quote of `code` in a cell, with its verdict."""
    known = index.said_by(code, language)
    said = quoted[0] if quoted else ""
    if not known:
        return Quote(MISSING, step, language, code, said, None)
    if said:
        for verdict, fits in ((SAME, Wording.fits), (NEARLY, Wording.nearly_fits)):
            for reading in quoted:
                for wording in known:
                    if fits(wording, reading):
                        return Quote(verdict, step, language, code, reading, wording)
        return Quote(DIFFERENT, step, language, code, said, known[0])
    # No quotation to go by. The wording can still stand right before the code;
    # if it does not, there is no telling where a wording would start.
    for verdict, tail in ((SAME, Wording.tail_of), (NEARLY, Wording.near_tail_of)):
        for wording in known:
            ending = tail(wording, lead)
            if ending is not None:
                return Quote(verdict, step, language, code, ending, wording)
    return Quote(UNFOUND, step, language, code, "", known[0])
