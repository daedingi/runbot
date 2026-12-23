"""What a person types while going through the steps of a scenario.

One line is one command: a verdict on the step in front, a note about it, a
move to another step, or the end of the run. The first word says which, and
the rest of the line is the reason, the note or the place to go to.

A Korean keyboard is often left switched to Korean, so each command also
answers to the letter its key types then, and to a digit or a Korean word,
which come out the same either way.
"""

import enum
import queue
import sys
import threading
from collections.abc import Sequence
from dataclasses import dataclass

from runbot.scenario import Step

PASSED, FAILED, BLOCKED, SKIPPED = "통과", "실패", "막힘", "미실시"
VERDICTS = (PASSED, FAILED, BLOCKED, SKIPPED)
# What a row about a step says when it is not a verdict on it.
NOTED, TAKEN_BACK = "메모", "되돌림"

LEGEND = (
    "1 통과 · 2 실패 · 3 막힘 · 4 미실시 · m 메모 · s 사진 · x 사진 끔 · "
    "u 되돌리기 · g 가기 · q 끝 · ? 도움말"
)
HELP = """\
1 통과 · 2 실패 · 3 막힘 · 4 미실시   이 단계를 판정하고 다음 단계로 갑니다.
                                     뒤에 사유를 적을 수 있습니다(예: 2 저장이 안 됨).
m <메모>     이 단계에 메모를 남깁니다.
s            열려 있는 화면의 사진을 지금 한 장씩 더 찍습니다.
x            이 단계의 사진을 끕니다. 한 번 더 치면 켭니다.
u            방금 판정한 단계로 되돌아가 그 판정을 거둡니다.
g <자리>     다른 단계로 갑니다. 자리는 목록의 번호, 케이스 번호, 케이스 번호와
             단계 번호, 또는 시트 이름입니다. g 만 치면 케이스 목록을 보여 줍니다.
Enter        지금 단계를 다시 보여 줍니다.
q            끝냅니다. 브라우저 창을 닫아도 끝납니다.
한글 자판 그대로 쳐도 됩니다(ㅔ ㄹ ㅠ ㅜ ㅡ ㄴ ㅌ ㅕ ㅎ ㅂ)."""
# The same, for a run that gives each of the scenario's people windows of
# their own: there a person can also ask for a seat's windows.
SEATED_LEGEND = LEGEND.replace(" · q 끝", " · w 창 · q 끝")
SEATED_HELP = (
    HELP.replace(
        "Enter        지금",
        "w <창>       그 창을 앞으로 가져옵니다(없으면 엽니다). 창 이름이나\n"
        "             수행하는 사람을 적습니다. w 만 치면 지금 단계의 창입니다.\n"
        "Enter        지금",
    )
    .replace(
        "q            끝냅니다. 브라우저 창을 닫아도 끝납니다.",
        "q            끝냅니다. Runbot이 로그인한 창은 로그아웃합니다. 브라우저 창을\n"
        "             모두 닫아도 끝납니다.",
    )
    .replace(
        "s            열려 있는 화면의 사진을 지금 한 장씩 더 찍습니다.",
        "s            이 단계를 수행하는 사람의 창과, 이 단계 동안 일이 있었던 창의\n"
        "             사진을 지금 한 장씩 더 찍습니다.",
    )
    .replace("ㅎ ㅂ)", "ㅎ ㅈ ㅂ)")
)


class Kind(enum.Enum):
    """What a typed line asks for."""

    VERDICT = enum.auto()
    NOTE = enum.auto()
    PHOTO = enum.auto()
    NO_PHOTO = enum.auto()
    BACK = enum.auto()
    GO = enum.auto()
    WINDOW = enum.auto()
    LOOK = enum.auto()
    HELP = enum.auto()
    QUIT = enum.auto()
    UNKNOWN = enum.auto()


@dataclass(frozen=True)
class Mark:
    """One typed line, read as a command."""

    kind: Kind
    # Which verdict, for a line that gives one.
    verdict: str = ""
    # What follows the command: a reason, a note, a place to go to, or a seat.
    words: str = ""


# Every spelling a command answers to: its key as typed in English and in
# Korean, and a word for it.
_SPELLED: dict[str, tuple[Kind, str]] = {
    **dict.fromkeys(("1", "p", "ㅔ", PASSED), (Kind.VERDICT, PASSED)),
    **dict.fromkeys(("2", "f", "ㄹ", FAILED), (Kind.VERDICT, FAILED)),
    **dict.fromkeys(("3", "b", "ㅠ", BLOCKED), (Kind.VERDICT, BLOCKED)),
    **dict.fromkeys(("4", "n", "ㅜ", SKIPPED), (Kind.VERDICT, SKIPPED)),
    **dict.fromkeys(("m", "ㅡ", "메모"), (Kind.NOTE, "")),
    **dict.fromkeys(("s", "ㄴ", "사진"), (Kind.PHOTO, "")),
    **dict.fromkeys(("x", "ㅌ"), (Kind.NO_PHOTO, "")),
    **dict.fromkeys(("u", "ㅕ", "되돌리기"), (Kind.BACK, "")),
    **dict.fromkeys(("g", "ㅎ", "가기"), (Kind.GO, "")),
    **dict.fromkeys(("w", "ㅈ", "창"), (Kind.WINDOW, "")),
    **dict.fromkeys(("q", "ㅂ", "끝"), (Kind.QUIT, "")),
    **dict.fromkeys(("?", "h", "ㅗ", "도움말"), (Kind.HELP, "")),
}


def read(line: str) -> Mark:
    """Read a typed line as a command."""
    first, _, rest = line.strip().partition(" ")
    if not first:
        return Mark(Kind.LOOK)
    kind, verdict = _SPELLED.get(first.lower(), (Kind.UNKNOWN, ""))
    return Mark(kind, verdict, " ".join(rest.split()))


class Walk:
    """Where a person is among the steps of a run, and the way back."""

    def __init__(self, steps: Sequence[Step]) -> None:
        self.steps = list(steps)
        # The step in front. One past the last when every step is behind.
        self.at = 0
        self._judged: list[int] = []

    @property
    def step(self) -> Step | None:
        """The step in front, or None after the last one."""
        return self.steps[self.at] if self.at < len(self.steps) else None

    def judged(self) -> None:
        """Move on from the step in front, which has just been given a verdict."""
        if self.step is not None:
            self._judged.append(self.at)
            self.at += 1

    def back(self) -> Step | None:
        """Return to the step given a verdict last, or None if there is none."""
        if not self._judged:
            return None
        self.at = self._judged.pop()
        return self.steps[self.at]

    def go(self, where: str) -> bool:
        """Move to the place a person names, and say whether there is such a place.

        A place is a number in the list, a case, a case and a step of it, or
        a sheet.
        """
        words = where.split()
        if not words:
            return False
        if len(words) == 1 and words[0].isdecimal():
            number = int(words[0])
            if 1 <= number <= len(self.steps):
                self.at = number - 1
                return True
        named = words[0].casefold()
        step = words[1] if len(words) > 1 else None
        for group in ("case_id", "sheet"):
            for index, one in enumerate(self.steps):
                if getattr(one, group).casefold() == named and step in (None, one.step):
                    self.at = index
                    return True
        return False

    def cases(self) -> list[str]:
        """List the cases of the run, each with the number its first step has."""
        listed: list[str] = []
        seen: tuple[str, str] | None = None
        for index, one in enumerate(self.steps):
            if (one.sheet, one.case_id) != seen:
                seen = (one.sheet, one.case_id)
                name = one.case_name.first or one.case_name.second
                listed.append(
                    f"{index + 1:>4}  {one.sheet} · {one.case_id} {name}".rstrip()
                )
        return listed


class Keyboard:
    """The lines typed at the terminal, handed over without keeping anyone waiting.

    A thread of its own waits at the keyboard. Whoever wants a line asks
    whether one is there, and is free to do something else until it is.
    """

    def __init__(self) -> None:
        self._typed: queue.SimpleQueue[str | None] = queue.SimpleQueue()
        self._gone = False
        # A daemon, so that a run can end while it still waits for a key.
        threading.Thread(target=self._wait, daemon=True).start()

    def line(self) -> str | None:
        """Return a line typed since the last call, or None if there is none yet.

        Raises EOFError once the keyboard is gone and no line will come.
        """
        if not self._gone:
            try:
                line = self._typed.get_nowait()
            except queue.Empty:
                return None
            if line is not None:
                return line
            self._gone = True
        raise EOFError

    def _wait(self) -> None:
        try:
            for line in iter(sys.stdin.readline, ""):
                self._typed.put(line.rstrip("\r\n"))
        except OSError, ValueError:
            # The keyboard was taken away in the middle of a line.
            pass
        self._typed.put(None)
