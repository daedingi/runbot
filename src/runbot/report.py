"""A draft of the document that tells how a test went, made from its record.

The draft has the shape of the documents a team writes by hand: a table that
sums up each case, then what was recorded at each step, then the steps whose
messages were not the ones expected, and room for what only a person can
write. It says what the record says and draws no conclusions: a verdict is
the one a person typed, and no verdict is made for a case as a whole.

A draft gets handed around more widely than a record does. What the record
keeps word for word because no message code was found for it, the hosts
outside the sites, and the names of accounts are counted here, not quoted.
"""

import re
from collections import Counter, defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from itertools import groupby

from runbot import marks, record
from runbot.errors import RunbotError
from runbot.history import History, Record, Row, Told, Verdict, Where, gather
from runbot.scenario import Step

# How a step stands that has no verdict: something was recorded at it, or
# nothing was. Neither is the verdict 미실시, which a person gives.
UNJUDGED, UNRECORDED = "판정 없음", "기록 없음"
# How a step stands whose number its case has twice: the record tells steps
# apart by their number, so there is no saying which of them a row is about.
UNCLEAR = "가릴 수 없음"
_STANDINGS = (*marks.VERDICTS, UNCLEAR, UNJUDGED, UNRECORDED)

_BY_HAND = "(직접 적습니다.)"
_OUTSIDE = re.compile(r"사이트 밖 (\d+)건")
# The marks that would turn text into markup, where they would. Underscores
# and brackets are common in what people type, and mostly harmless.
_MARKUP = re.compile(
    r"[`*|<~]"
    r"|\\(?=[!-/:-@\[-`{-~]|$)"
    r"|(?<![^\W_])_|_(?![^\W_])"
    r"|\](?=[(\[:])"
    r"|&(?=#?\w+;)"
)


@dataclass(frozen=True)
class Draft:
    """A draft, and what the person who asked for it should know."""

    text: str
    # What went into it, in one line.
    summary: str
    # What is in the record and not in the draft, or could not be told.
    notices: list[str]


@dataclass(frozen=True)
class _Case:
    """A case of the workbook, with its steps in order."""

    sheet: str
    scenario: str
    case_id: str
    name: str
    steps: tuple[Where, ...]


def draft(steps: Sequence[Step], kept: Record, *, workbook: str, folder: str) -> Draft:
    """Write the draft of the workbook's edition from a record.

    `steps` are all the steps of the workbook. `workbook` and `folder` are
    the names the draft calls the workbook and the record by.
    """
    edition = steps[0].edition
    history = gather(kept, edition)
    others = _other_editions(kept, edition)
    if not history.told:
        raise RunbotError(
            f"{folder}: 판 '{edition}'의 기록이 없습니다."
            + (f" 있는 기록: {', '.join(others)}." if others else "")
        )
    cases = _cases(steps)
    recorded = [case for case in cases if any(at in history.told for at in case.steps)]
    known = {at for case in cases for at in case.steps}
    adrift = [at for at in history.told if at not in known]
    # A step number a case has more than once.
    counted = Counter(_where(step) for step in steps)
    twice = [at for at in history.told if counted[at] > 1]

    standing = {
        at: _standing(history.told.get(at), at in twice)
        for case in recorded
        for at in case.steps
    }
    notices = _notices(kept, others, twice, adrift, history)
    days = sorted({run[:10] for run in history.runs})
    span = days[0] if len(days) == 1 else f"{days[0]}~{days[-1]}"
    lines = [
        f"# 통합테스트 실측 결과 초안 (판 {_plain(edition)}, {span})",
        "",
        f"- 시나리오: {_code(workbook)} 중 기록이 있는 케이스 {len(recorded)}개. "
        f"기록이 없는 케이스 {len(cases) - len(recorded)}개는 담지 않음.",
        f"- 기록: {_code(folder)} · 실행 {len(history.runs)}번"
        f"(처음 {history.runs[0][:16]}, 마지막 {history.runs[-1][:16]} 시작).",
        f"- 표기: {' / '.join(marks.VERDICTS)}는 사람이 내린 판정. {UNJUDGED}은 "
        f"메시지나 요청 같은 기록만 있고 판정이 없는 단계, {UNRECORDED}은 기록이 "
        "하나도 없는 단계.",
        "- 코드를 못 찾은 문구와 사이트 밖 호스트는 옮기지 않고 건수만 적음. "
        "문구는 기록 폴더의 메시지.csv에 있음.",
        *(f"- {_plain(notice)}" for notice in notices),
        "",
        "## 결과 요약",
        "",
        *_table(
            ("ID", "이름", "결과", "메모"),
            [_summed_up(case, history, standing) for case in recorded],
        ),
        "",
        "## 케이스별 기록",
        "",
    ]
    for (sheet, scenario), group in groupby(
        recorded, key=lambda case: (case.sheet, case.scenario)
    ):
        lines += [f"### {_plain(f'{sheet} {scenario}'.strip())}", ""]
        for case in group:
            lines += [f"#### {_plain(f'{case.case_id} {case.name}'.strip())}", ""]
            for at in case.steps:
                if at in history.told:
                    lines += _entry(at.step, history.told[at], unclear=at in twice)
            bare = [at.step for at in case.steps if standing[at] == UNRECORDED]
            if bare:
                lines.append(f"- {UNRECORDED}: {_calm(_plain_steps(bare))}")
            lines.append("")
    if adrift:
        lines += ["### 엑셀의 단계에 속하지 않는 기록", ""]
        for at in adrift:
            told = " / ".join(filter(None, at)) or "마지막 단계를 지난 뒤"
            lines += _entry(told, history.told[at], unclear=False)
        lines.append("")
    lines += _differing(recorded, history, twice)
    for title in ("결함·문서 불일치 메모", "DB에 만들거나 바꾼 것", "시험 계정·데이터"):
        lines += [f"## {title}", "", _BY_HAND, ""]

    tally = Counter(standing.values())
    summed = ", ".join(
        f"{name} {tally[name]}건"
        for name in _STANDINGS
        if tally[name] or name in marks.VERDICTS
    )
    return Draft(
        text="\n".join(lines).rstrip("\n") + "\n",
        summary=(
            f"판 '{edition}'의 케이스 {len(recorded)}개(단계 {len(standing)}개)를 "
            f"담았습니다. {summed}."
        ),
        notices=notices,
    )


def _where(step: Step) -> Where:
    return Where(step.sheet, step.case_id, step.step)


def _cases(steps: Sequence[Step]) -> list[_Case]:
    """Return the cases of the workbook in its order, each step of them once."""
    grouped: defaultdict[tuple[str, str], list[Step]] = defaultdict(list)
    for step in steps:
        grouped[step.sheet, step.case_id].append(step)
    return [
        _Case(
            sheet,
            of[0].scenario.first or of[0].scenario.second,
            case_id,
            of[0].case_name.first or of[0].case_name.second,
            tuple(dict.fromkeys(_where(step) for step in of)),
        )
        for (sheet, case_id), of in grouped.items()
    ]


def _standing(told: Told | None, unclear: bool) -> str:
    if told is None:
        return UNRECORDED
    if unclear:
        return UNCLEAR
    return told.standing[-1].name if told.standing else UNJUDGED


# What is left out, and what could not be told.


def _other_editions(kept: Record, edition: str) -> list[str]:
    """Say how many rows there are of each edition but this one."""
    tables = (("단계", kept.steps), ("요청", kept.requests), ("메시지", kept.messages))
    counted: defaultdict[str, list[str]] = defaultdict(list)
    for name, rows in tables:
        for other, count in Counter(row.edition for row in rows).items():
            if other != edition:
                counted[other].append(f"{name} {count}줄")
    return [f"판 '{other}'({'·'.join(counted[other])})" for other in sorted(counted)]


def _notices(
    kept: Record,
    others: Sequence[str],
    twice: Iterable[Where],
    adrift: Sequence[Where],
    history: History,
) -> list[str]:
    notices: list[str] = []
    if others:
        notices.append(f"다른 판의 기록은 담지 않음: {', '.join(others)}.")
    if kept.damaged:
        files = ", ".join(f"{name} {n}줄" for name, n in sorted(kept.damaged.items()))
        notices.append(f"끊기거나 모양이 달라 읽지 못한 줄: {files}.")
    if twice:
        listed = ", ".join(" / ".join(at) for at in twice)
        notices.append(
            "엑셀의 한 케이스에 같은 단계 번호가 두 번 이상 있어, 어느 쪽의 기록인지 "
            f"가릴 수 없는 단계: {listed}."
        )
    astray = [" / ".join(at) for at in adrift if any(at)]
    if astray:
        notices.append(
            "엑셀에 없는 단계의 기록은 요약 표에 들지 않고 케이스별 기록 끝에 있음: "
            f"{', '.join(astray)}."
        )
    if history.own_notes:
        notices.append(
            "Runbot이 로그인·로그아웃하며 남긴 메모는 옮기지 않음: "
            f"{history.own_notes}건."
        )
    if kept.unnamed:
        notices.append(
            "사진 폴더에 있지만 기록의 어느 줄에도 적히지 않은 사진: "
            f"{len(kept.unnamed)}장."
        )
    return notices


# The table that sums up the cases.


def _summed_up(
    case: _Case, history: History, standing: dict[Where, str]
) -> tuple[str, ...]:
    by_standing: defaultdict[str, list[str]] = defaultdict(list)
    reasons: list[str] = []
    for at in case.steps:
        by_standing[standing[at]].append(at.step)
        if standing[at] in marks.VERDICTS:
            reason = history.told[at].standing[-1].row.cells["사유·메모"]
            if reason:
                reasons.append(f"{_plain(at.step)}: {_plain(reason)}")
    result = " / ".join(
        f"{name} {_plain_steps(by_standing[name])}"
        for name in _STANDINGS
        if by_standing[name]
    )
    return _plain(case.case_id), _plain(case.name), _calm(result), " · ".join(reasons)


def _plain_steps(steps: Sequence[str]) -> str:
    """Name steps in a row, three or more that follow on each other as a span."""
    spans: list[list[str]] = []
    for step in steps:
        if spans and _follows(spans[-1][-1], step):
            spans[-1].append(step)
        else:
            spans.append([step])
    return "·".join(
        f"{span[0]}~{span[-1]}"
        if len(span) > 2
        else "·".join(_plain(step) for step in span)
        for span in spans
    )


def _follows(before: str, step: str) -> bool:
    return (
        before.isdecimal()
        and step.isdecimal()
        and step == str(int(before) + 1)
        and before == str(int(before))
    )


# What was recorded at each step.


def _entry(label: str, told: Told, *, unclear: bool) -> list[str]:
    """Tell a step's record: its verdict, and under it what led to that."""
    last = told.standing[-1] if told.standing and not unclear else None
    if last is None:
        heading = f"- **{_plain(label)} {UNCLEAR if unclear else UNJUDGED}**"
        messages, requests = _by_time(told.messages), _by_time(told.requests)
        pictures: list[str] = []
        before = ""
    else:
        heading = f"- **{_plain(label)} {last.name}** ({_minute(last.row)})"
        messages = told.leading_to(told.messages, last)
        requests = told.leading_to(told.requests, last)
        pictures = _listed(last.row)
        before = _taken_back_at(told, last)
    # A message has a picture of its own, which a verdict's row names as well.
    # One from before a verdict was taken back is named with that verdict.
    pictures += [name for row in messages if row.at > before for name in _listed(row)]

    lines = [heading]
    if last is not None:
        cells = last.row.cells
        lines += _said("사유", _plain(cells["사유·메모"]))
        lines += _said("코드 대조", _checked(last))
        lines += _said("응답의 메시지 코드", _plain(cells["응답의 코드"]))
    lines += _said("메시지", _messages(messages, before))
    lines += _said("요청", _requests(requests))
    lines += _said("사진", _pictures(pictures))
    for note in told.notes:
        words = _plain(note.cells["사유·메모"])
        lines += _said("메모", f"{words} ({_minute(note)})")
    for verdict in told.verdicts:
        if verdict is not last:
            kind = "거둔 판정" if verdict.taken_back else "앞선 판정"
            if unclear and not verdict.taken_back:
                kind = "판정"
            lines += _said(kind, _earlier(verdict))
    if last is not None:
        left = told.unjudged(told.messages)
        lines += _said("판정 없이 남은 기록", _left(left, told.unjudged(told.requests)))
    return lines


def _said(label: str, words: str) -> list[str]:
    """Return a line under a step, or none when there is nothing to say."""
    return [f"  - {label}: {words}"] if words else []


def _by_time(rows: Iterable[Row]) -> list[Row]:
    return sorted(rows, key=lambda row: row.at)


def _minute(row: Row) -> str:
    return row.at[:16]


def _listed(row: Row) -> list[str]:
    """Return the pictures a row names, and in brackets why there is none."""
    return [name for name in row.cells["사진"].split("; ") if name]


def _taken_back_at(told: Told, last: Verdict) -> str:
    """Return when the latest verdict was given of those taken back on the way.

    What happened until then belongs to the verdict that stands, but it was
    seen before the step was gone back to.
    """
    began, ended = told.since(last), last.row.at
    return max(
        (
            one.row.at
            for one in told.verdicts
            if one.taken_back
            and one.row.run == last.row.run
            and began < one.row.at < ended
        ),
        default="",
    )


def _checked(verdict: Verdict) -> str:
    cells = verdict.row.cells
    check = cells["코드 대조"]
    if not check:
        return ""
    came = "" if check == record.AS_EXPECTED else f", 뜬 것 {_came(verdict) or '없음'}"
    return f"{check} (예상 {_plain(cells['예상 코드'])}{came})"


def _came(verdict: Verdict) -> str:
    """Return the codes that came up at a verdict, on screen or in an answer."""
    cells = verdict.row.cells
    codes = [*cells["화면의 코드"].split(), *cells["응답의 코드"].split()]
    return _plain(" ".join(dict.fromkeys(codes)))


def _messages(rows: Sequence[Row], before: str) -> str:
    """Tell the messages by the wording the app's files have, and their code."""
    told: list[str] = []
    for row in rows:
        cells = row.cells
        if not cells["코드"]:
            # What stands in the cell then is what the screen said, values
            # and all.
            continue
        kind = "" if cells["종류"] == record.ON_SCREEN else f"{_plain(cells['종류'])} "
        codes = " 또는 ".join(_plain(code) for code in cells["코드"].split())
        words = f"{kind}「{_plain(cells['문구'])}」({codes})"
        if cells["누른 답"]:
            words += f" → {_plain(cells['누른 답'])}"
        if cells["대조"] == record.OTHER:
            words += " - 예상과 다름"
        if row.at <= before:
            words += " (판정을 거두기 전)"
        told.append(words)
    listed = _repeated(told)
    unknown = _without_code(rows)
    if unknown:
        listed.append(f"코드 못 찾은 문구 {unknown}건")
    return ", ".join(listed)


def _without_code(rows: Iterable[Row]) -> int:
    return sum(not row.cells["코드"] for row in rows)


def _requests(rows: Sequence[Row]) -> str:
    """Sum up the requests: how many, and where those went that failed."""
    own = [row for row in rows if row.cells["방식"]]
    failed = _repeated(
        f"{_code(f'{row.cells["방식"]} {row.cells["경로"]}')} {_outcome(row)}"
        for row in own
        if _failed(row)
    )
    count = sum(_failed(row) for row in own)
    told: list[str] = []
    if own:
        detail = f"(실패 {count}건: {', '.join(failed)})" if failed else ""
        told.append(f"{len(own)}건{detail}")
    outside = _outside(rows)
    if outside:
        told.append(f"사이트 밖 {outside}건")
    return ", ".join(told)


def _failed(row: Row) -> bool:
    """Say whether a request failed, by the measure the recording counts by."""
    status = row.cells["상태"]
    return (
        status.startswith("실패")
        or "받다가 끊김" in row.cells["비고"]
        or (status.isdecimal() and int(status) >= 400)
    )


def _outcome(row: Row) -> str:
    cut = " 받다가 끊김" if "받다가 끊김" in row.cells["비고"] else ""
    return _plain(row.cells["상태"].removeprefix("실패: ")) + cut


def _outside(rows: Iterable[Row]) -> int:
    """Count the requests that went outside the sites, of which a row holds many."""
    found = (_OUTSIDE.search(row.cells["비고"]) for row in rows)
    return sum(int(one.group(1)) for one in found if one)


def _pictures(names: Iterable[str]) -> str:
    once = list(dict.fromkeys(names))
    taken = [_code(name) for name in once if not name.startswith("(")]
    why = [_plain(name.strip("()")) for name in once if name.startswith("(")]
    if not why:
        return ", ".join(taken)
    return f"{', '.join(taken)} (안 찍은 까닭: {', '.join(why)})".strip()


def _earlier(verdict: Verdict) -> str:
    """Tell in one line a verdict that is not the one its step ended with."""
    cells = verdict.row.cells
    told = [f"{verdict.name} ({_minute(verdict.row)})"]
    if cells["사유·메모"]:
        told.append(_plain(cells["사유·메모"]))
    came = _came(verdict)
    if came:
        told.append(f"뜬 코드 {came}")
    pictures = _pictures(_listed(verdict.row))
    if pictures:
        told.append(f"사진 {pictures}")
    return " · ".join(told)


def _left(messages: Sequence[Row], requests: Sequence[Row]) -> str:
    """Count what a step was left with that led to no verdict."""
    told: list[str] = []
    if messages:
        other = sum(row.cells["대조"] == record.OTHER for row in messages)
        detail = f"(예상과 다름 {other}건)" if other else ""
        told.append(f"메시지 {len(messages)}건{detail}")
    own = sum(bool(row.cells["방식"]) for row in requests)
    if own:
        told.append(f"요청 {own}건")
    outside = _outside(requests)
    if outside:
        told.append(f"사이트 밖 요청 {outside}건")
    return ", ".join(told)


# The steps whose messages were not the ones expected.


def _differing(
    cases: Sequence[_Case], history: History, twice: Iterable[Where]
) -> list[str]:
    rows: list[tuple[str, ...]] = []
    among: list[str] = []
    for case in cases:
        for at in case.steps:
            told = history.told.get(at)
            if told is None:
                continue
            last = told.standing[-1] if told.standing and at not in twice else None
            if last and last.row.cells["코드 대조"] == record.AMONG:
                among.append(_plain(f"{at.case_id} {at.step}"))
            row = _differs(told, last)
            if row:
                standing = _standing(told, at in twice)
                rows.append((_plain(at.case_id), _plain(at.step), standing, *row))
    lines = ["## 예상 코드와 실제 코드가 다른 단계", ""]
    if rows:
        lines += [
            "되돌리거나 다른 단계에 다녀온 뒤 메시지를 다시 띄우지 않고 판정만 고친 "
            f"단계도 「{record.NOT_SHOWN}」으로 적힘.",
            "",
            *_table(
                (
                    "케이스",
                    "단계",
                    "판정",
                    "코드 대조",
                    "예상 코드",
                    "뜬 코드",
                    "안 뜬 예상 코드",
                ),
                rows,
            ),
        ]
    else:
        lines.append("없음.")
    if among:
        lines += [
            "",
            "예상 코드와 문구가 같은 다른 코드가 있어 화면만으로는 가릴 수 없는 단계: "
            f"{', '.join(among)}.",
        ]
    return [*lines, ""]


def _differs(told: Told, last: Verdict | None) -> tuple[str, ...] | None:
    """Return how a step's codes differ from those expected, if they do."""
    if last is None:
        # Nobody gave a verdict, so only the messages themselves say it.
        return _otherwise(_by_time(told.messages), record.OTHER)
    cells = last.row.cells
    check = cells["코드 대조"]
    messages = told.leading_to(told.messages, last)
    before = _taken_back_at(told, last)
    if check in (record.OTHER, record.NOT_SHOWN):
        came = _came(last)
        unknown = _without_code(row for row in messages if row.at > before)
        if unknown:
            came = f"{came} 코드 못 찾은 문구 {unknown}건".strip()
        seen = {
            code
            for row in messages
            if row.at <= before
            for code in row.cells["코드"].split()
        }
        missing = ", ".join(
            _plain(code) + ("(판정을 거두기 전에는 뜸)" if code in seen else "")
            for code in cells["안 뜬 예상 코드"].split()
        )
        return check, _plain(cells["예상 코드"]), came or "없음", missing
    if last.name == marks.SKIPPED:
        return None
    # The verdict counts the messages since the step was last come to. One
    # from before, when it was left without a verdict, is not in its check.
    return _otherwise(
        [row for row in messages if row.at > before],
        f"{record.OTHER}(판정의 대조에는 안 든 메시지)",
    )


def _otherwise(messages: Sequence[Row], check: str) -> tuple[str, ...] | None:
    other = [row for row in messages if row.cells["대조"] == record.OTHER]
    if not other:
        return None
    codes = dict.fromkeys(code for row in other for code in row.cells["코드"].split())
    return check, _plain(other[-1].cells["예상 코드"]), _plain(" ".join(codes)), ""


# Markdown.


def _table(header: Sequence[str], rows: Sequence[Sequence[str]]) -> list[str]:
    return [
        f"| {' | '.join(header)} |",
        "|" + "---|" * len(header),
        *(f"| {' | '.join(row)} |" for row in rows),
    ]


def _repeated(told: Iterable[str]) -> list[str]:
    """Return each piece once where it stands several times in a row, counted."""
    counted = [(words, len(list(same))) for words, same in groupby(told)]
    return [f"{words} {count}번" if count > 1 else words for words, count in counted]


def _plain(text: str) -> str:
    """Return text on one line, to be shown as it is wherever it stands."""
    return _MARKUP.sub(lambda mark: f"\\{mark.group()}", " ".join(text.split()))


def _calm(text: str) -> str:
    """Return steps named as spans so that no two of them strike out what is between.

    One tilde alone is harmless, and reads better as it is.
    """
    return re.sub(r"(?<!\\)~", r"\\~", text) if text.count("~") > 1 else text


def _code(text: str) -> str:
    """Return text as a piece of code, which nothing in it can end."""
    line = " ".join(text.split())
    longest = max((len(run) for run in re.findall("`+", line)), default=0)
    fence = "`" * (longest + 1)
    room = " " if line.startswith("`") or line.endswith("`") else ""
    return f"{fence}{room}{line}{room}{fence}"
