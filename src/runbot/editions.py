"""Two editions of a scenario workbook, paired step by step by their wording.

From one edition to the next, scenarios are merged and renumbered, so where a
step went cannot be told from its number. It can from what the step says:
each step is paired with the step of the other edition that reads most like
it. Several steps may pair with the same one, as when two scenarios became
one.

What comes out is a table for a person to check, with how alike each pair
reads. No verdict a step was given under the old edition is carried over.
"""

import heapq
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from difflib import SequenceMatcher

from runbot.scenario import Layout, Step, Words

SAME, NEW, GONE = "그대로", "새로 생김", "없어짐"
_DESCRIPTION, _EXPECTED = "설명 바뀜", "예상 결과 바뀜"
_BOTH, _OTHER = "설명·예상 결과 바뀜", "그 밖의 칸 바뀜"
# Every verdict a row can carry, in the order a summary lists them.
VERDICTS = (SAME, _DESCRIPTION, _EXPECTED, _BOTH, _OTHER, NEW, GONE)
MUTUAL, NEW_ONLY, OLD_ONLY = "서로", "새 단계만", "옛 단계만"
# Two steps that read less alike than this, out of 100, are not taken for one.
CUTOFF = 60
# How many wordings of the other edition a step is set against letter by letter,
# at most, and how much of the letter pairs the likeliest of them shares with
# the step another has to share to be one of them.
_SHORTLIST = 16
_WITHIN = 0.5

# What a step says: its description and its expected result, in each language.
_Wording = tuple[str, ...]


@dataclass(frozen=True)
class Pair:
    """A step of the new edition beside the step of the old one it pairs with.

    A step that is new has no `old`, and one that is gone has no `new`. For
    those, `nearest` is the step of the other edition that reads most like
    it, though not alike enough to pair, and `likeness` says how much.
    """

    verdict: str
    new: Step | None = None
    old: Step | None = None
    # How alike the two read, from 0 to 100.
    likeness: int | None = None
    # Which of the two picked the other as the one most like itself.
    chosen_by: str = ""
    # The headers of the columns that differ.
    changed: tuple[str, ...] = ()
    nearest: Step | None = None


@dataclass(frozen=True)
class _Side:
    """One edition's steps, with what pairing them takes worked out once."""

    steps: Sequence[Step]
    wordings: list[_Wording]
    grams: list[frozenset[str]]
    # The steps of each case, and for each step its case and its place in it.
    cases: list[list[int]]
    case: list[int]
    place: list[int]


class _Likeness:
    """How alike steps of the two editions read, worked out once a wording."""

    def __init__(self, new: _Side, old: _Side) -> None:
        self._new, self._old = new.wordings, old.wordings
        self._known: dict[tuple[_Wording, _Wording], int] = {}

    def __call__(self, new: int, old: int) -> int:
        key = (self._new[new], self._old[old])
        if key not in self._known:
            self._known[key] = _alike(*key)
        return self._known[key]


def compare(
    old: Sequence[Step], new: Sequence[Step], layout: Layout, *, cutoff: int = CUTOFF
) -> list[Pair]:
    """Pair the steps of an old and a new edition, and say how each pair differs.

    A step is paired with the step of the other edition that reads most like
    it, if the two are at least `cutoff` alike out of 100. Both editions get
    to choose, so a step can be in several pairs: steps that were merged into
    one all pair with it. The pairs come in the order of the new edition,
    and the steps that are gone come after them.
    """
    ours, theirs = _side(new), _side(old)
    alike = _Likeness(ours, theirs)
    for_new = _closest(ours, theirs, alike, lambda mine, other: False, cutoff)
    for_old = _closest(
        theirs,
        ours,
        lambda mine, other: alike(other, mine),
        lambda mine, other: for_new[other] == mine,
        cutoff,
    )

    chosen: dict[tuple[int, int], str] = {}
    for index, choice in enumerate(for_new):
        if choice is not None and alike(index, choice) >= cutoff:
            chosen[index, choice] = NEW_ONLY
    for index, choice in enumerate(for_old):
        if choice is not None and alike(choice, index) >= cutoff:
            chosen[choice, index] = MUTUAL if (choice, index) in chosen else OLD_ONLY
    partners: dict[int, list[int]] = {}
    for mine, other in sorted(chosen):
        partners.setdefault(mine, []).append(other)

    pairs: list[Pair] = []
    for index, step in enumerate(new):
        for other in partners.get(index, []):
            verdict, changed = _difference(step, old[other], layout)
            pairs.append(
                Pair(
                    verdict,
                    new=step,
                    old=old[other],
                    likeness=alike(index, other),
                    chosen_by=chosen[index, other],
                    changed=changed,
                )
            )
        if index not in partners:
            near = for_new[index]
            pairs.append(
                Pair(
                    NEW,
                    new=step,
                    likeness=None if near is None else alike(index, near),
                    nearest=None if near is None else old[near],
                )
            )
    paired = {other for _mine, other in chosen}
    for index, step in enumerate(old):
        if index not in paired:
            near = for_old[index]
            pairs.append(
                Pair(
                    GONE,
                    old=step,
                    likeness=None if near is None else alike(near, index),
                    nearest=None if near is None else new[near],
                )
            )
    return pairs


def table(pairs: Sequence[Pair], layout: Layout) -> list[list[str]]:
    """Lay pairs out as the rows of a spreadsheet, header row first.

    The columns of the workbook are shown under their own headers, each one
    twice: as the new edition has it, then as the old one does. A workbook's
    first language comes before its second.
    """
    shown = [
        (headers[language], field, language)
        for language in (0, 1)
        for field, headers in (
            ("actor", layout.actor),
            ("screen", layout.screen),
            ("description", layout.description),
            ("expected", layout.expected),
        )
        if headers[language]
    ]
    rows = [
        [
            "판정",
            "닮은 정도",
            "고른 쪽",
            "바뀐 칸",
            *(f"새 {name}" for name in ("판", "시트", layout.case_id, layout.step)),
            *(f"옛 {name}" for name in ("판", "시트", layout.case_id, layout.step)),
            *(f"{side} {header}" for header, _, _ in shown for side in ("새", "옛")),
            "가까운 후보",
        ]
    ]
    for pair in pairs:
        near = pair.nearest
        rows.append(
            [
                pair.verdict,
                "" if pair.likeness is None else str(pair.likeness),
                pair.chosen_by,
                ", ".join(pair.changed),
                *_number(pair.new),
                *_number(pair.old),
                *(
                    _said(step, field, language)
                    for _, field, language in shown
                    for step in (pair.new, pair.old)
                ),
                " / ".join(_number(near)[1:]) if near else "",
            ]
        )
    return rows


def summary(pairs: Sequence[Pair]) -> str:
    """Count the rows each verdict got, as one line."""
    counts = Counter(pair.verdict for pair in pairs)
    return ", ".join(f"{verdict} {counts[verdict]}건" for verdict in VERDICTS)


def _side(steps: Sequence[Step]) -> _Side:
    wordings: list[_Wording] = [(*step.description, *step.expected) for step in steps]
    numbers: dict[tuple[str, str], int] = {}
    cases: list[list[int]] = []
    case: list[int] = []
    place: list[int] = []
    for index, step in enumerate(steps):
        number = numbers.setdefault((step.sheet, step.case_id), len(cases))
        if number == len(cases):
            cases.append([])
        case.append(number)
        place.append(len(cases[number]))
        cases[number].append(index)
    grams = [_grams(wording) for wording in wordings]
    return _Side(steps, wordings, grams, cases, case, place)


def _closest(
    mine: _Side,
    theirs: _Side,
    alike: Callable[[int, int], int],
    picked: Callable[[int, int], bool],
    cutoff: int,
) -> list[int | None]:
    """Return, for each step of `mine`, the step of `theirs` that reads most like it.

    `alike(a, b)` says how alike step `a` of mine and step `b` of theirs read,
    and `picked(a, b)` whether `b` has already picked `a` as its own closest.
    The closest step is returned even when it is less than `cutoff` alike.
    """
    by_wording: dict[_Wording, list[int]] = {}
    for index, wording in enumerate(theirs.wordings):
        by_wording.setdefault(wording, []).append(index)
    wordings = list(by_wording)
    grams = [theirs.grams[by_wording[wording][0]] for wording in wordings]
    places = _places(grams)
    kinship: dict[tuple[int, int], float] = {}
    taken: set[int] = set()
    closest: list[int | None] = []
    for index, wording in enumerate(mine.wordings):
        if wording in by_wording:
            tied = by_wording[wording]
        else:
            # Setting two texts against each other letter by letter is slow, so
            # only the wordings that share the most letter pairs get that far.
            near = _shortlist(mine.grams[index], grams, places)
            scores = [alike(index, by_wording[wordings[at]][0]) for at in near]
            best = max(scores, default=0)
            tied = [
                step
                for at, score in zip(near, scores, strict=True)
                if best and score == best
                for step in by_wording[wordings[at]]
            ]
        choice = (
            _pick(index, tied, mine, theirs, picked, taken, kinship) if tied else None
        )
        if choice is not None and alike(index, choice) >= cutoff:
            # Only a step that will pair with its choice keeps others off it.
            taken.add(choice)
        closest.append(choice)
    return closest


def _pick(
    index: int,
    tied: Sequence[int],
    mine: _Side,
    theirs: _Side,
    picked: Callable[[int, int], bool],
    taken: set[int],
    kinship: dict[tuple[int, int], float],
) -> int:
    """Choose among steps that read equally like the one at `index`.

    Wording alone cannot place a step that is repeated, such as a sign-in
    that opens several cases. What is around it can. The step whose case
    reads most like this step's case comes first; then the one that has
    picked this step itself; then the one with the same number; then the one
    nearest to the same place in its case; then one no other step has taken.
    """
    if len(tied) == 1:
        return tied[0]
    step = mine.steps[index]
    number = (step.sheet, step.case_id, step.step)

    def rank(candidate: int) -> tuple[float, bool, bool, int, bool, int]:
        other = theirs.steps[candidate]
        return (
            -_kinship(mine, theirs, mine.case[index], theirs.case[candidate], kinship),
            not picked(index, candidate),
            (other.sheet, other.case_id, other.step) != number,
            abs(mine.place[index] - theirs.place[candidate]),
            candidate in taken,
            candidate,
        )

    return min(tied, key=rank)


def _kinship(
    mine: _Side,
    theirs: _Side,
    case: int,
    other: int,
    known: dict[tuple[int, int], float],
) -> float:
    """Say how much of one case can be found in another, from 0 to 1."""
    if (case, other) not in known:
        steps, others = mine.cases[case], theirs.cases[other]
        known[case, other] = sum(
            max(_overlap(mine.grams[step], theirs.grams[one]) for one in others)
            for step in steps
        ) / len(steps)
    return known[case, other]


def _places(grams: Sequence[frozenset[str]]) -> dict[str, list[int]]:
    """Return which of the given wordings each letter pair is in."""
    places: dict[str, list[int]] = {}
    for at, pairs in enumerate(grams):
        for pair in pairs:
            places.setdefault(pair, []).append(at)
    return places


def _shortlist(
    grams: frozenset[str],
    others: Sequence[frozenset[str]],
    places: dict[str, list[int]],
) -> list[int]:
    """Return which of `others` share the most letter pairs with `grams`, most first.

    They are ranked as `_overlap` would rank them. Going by where each pair
    is found, instead of through every wording in turn, only gets there
    sooner. A wording that shares far less than the first of them does is
    left out, and so is one that shares no pair at all.
    """
    shared: Counter[int] = Counter()
    for pair in grams:
        shared.update(places.get(pair, ()))

    def share(at: int) -> float:
        return shared[at] / (len(grams) + len(others[at]))

    # Sorted first, so that wordings which share as much keep their order.
    most = heapq.nlargest(_SHORTLIST, sorted(shared), key=share)
    return [at for at in most if share(at) >= share(most[0]) * _WITHIN]


def _grams(wording: _Wording) -> frozenset[str]:
    """Return the pairs of neighbouring letters in what a step says.

    Each pair is marked with the text it is from, so that a description is
    never taken for an expected result, nor one language for the other.
    """
    return frozenset(
        f"{at}{text[start : start + 2]}"
        for at, text in enumerate(wording)
        for start in range(len(text) - 1)
    )


def _overlap(one: frozenset[str], other: frozenset[str]) -> float:
    """Say how much two sets of letter pairs have in common, from 0 to 1."""
    if not one or not other:
        return 0.0
    return 2 * len(one & other) / (len(one) + len(other))


def _alike(new: _Wording, old: _Wording) -> int:
    """Say how alike two steps read, from 0 to 100.

    Each text is set against the same text of the other step, and the shares
    of letters the two have in common, in the same order, are averaged. A
    text that only one of the steps has is left out. Only steps that read
    the same get 100.
    """
    if new == old:
        return 100
    shares = [
        SequenceMatcher(None, theirs, mine, autojunk=False).ratio()
        for mine, theirs in zip(new, old, strict=True)
        if mine and theirs
    ]
    return min(99, round(100 * sum(shares) / len(shares))) if shares else 0


def _difference(new: Step, old: Step, layout: Layout) -> tuple[str, tuple[str, ...]]:
    """Say how a step differs from the one it is paired with, and in which columns."""
    columns = (
        (layout.description, new.description, old.description),
        (layout.expected, new.expected, old.expected),
        (layout.actor, new.actor, old.actor),
        (layout.screen, new.screen, old.screen),
    )
    changed = tuple(
        header
        for headers, mine, theirs in columns
        for header, ours, other in zip(headers, mine, theirs, strict=True)
        if ours != other
    )
    described = new.description != old.description
    expected = new.expected != old.expected
    if described and expected:
        return _BOTH, changed
    if described:
        return _DESCRIPTION, changed
    if expected:
        return _EXPECTED, changed
    return (_OTHER if changed else SAME), changed


def _number(step: Step | None) -> list[str]:
    """Return what a step is known by: its edition, sheet, case and step number."""
    if step is None:
        return ["", "", "", ""]
    return [step.edition, step.sheet, step.case_id, step.step]


def _said(step: Step | None, field: str, language: int) -> str:
    if step is None:
        return ""
    words: Words = getattr(step, field)
    return words[language]
