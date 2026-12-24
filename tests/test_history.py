"""Reading a record back: which rows can be read, and which verdict stands."""

import ast
from datetime import timedelta
from pathlib import Path

import pytest
from fake_record import ALIAS, DAY, Run
from test_logbook import held_by_another_program

from runbot import history, record
from runbot.errors import RunbotError
from runbot.history import Told, Where, gather, read_record
from runbot.logbook import MESSAGES, PHOTOS, REQUESTS, STEPS
from runbot.scenario import Layout

ONE = Where("TS-01", "TS-01-01", "1")
TWO = Where("TS-01", "TS-01-01", "2")


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    return tmp_path / "기록"


def told(folder: Path, layout: Layout, where: Where = ONE) -> Told:
    """What the record says of a step of edition 3."""
    return gather(read_record(folder, layout), "3").told[where]


def verdicts(of: Told) -> list[tuple[str, bool]]:
    """Each verdict on a step, and whether it was taken back."""
    return [(verdict.name, verdict.taken_back) for verdict in of.verdicts]


def test_reads_what_a_run_filed_under_each_step(folder: Path, layout: Layout) -> None:
    run = Run(folder, layout).go("1").request().message("M-201", "승인되었습니다.")
    run.verdict("통과").go("2").note("두 번\n눌러야, 저장됨").past_the_end().request()

    kept = read_record(folder, layout)
    found = gather(kept, "3")

    assert not kept.damaged
    assert list(found.told) == [ONE, TWO, Where("", "", "")]
    one = found.told[ONE]
    assert verdicts(one) == [("통과", False)]
    assert [row.cells["코드"] for row in one.messages] == ["M-201"]
    assert [row.cells["경로"] for row in one.requests] == ["/orders/list"]
    assert found.told[TWO].notes[0].cells["사유·메모"] == "두 번\n눌러야, 저장됨"
    assert found.runs == ["2027-01-08 09:30:00"]


def test_the_later_run_has_the_last_word(folder: Path, layout: Layout) -> None:
    Run(folder, layout).go("1").verdict("실패")
    Run(folder, layout, DAY + timedelta(days=1)).go("1").verdict("통과")

    one = told(folder, layout)

    assert [verdict.name for verdict in one.standing] == ["실패", "통과"]


def test_taking_back_goes_back_through_the_verdicts_one_by_one(
    folder: Path, layout: Layout
) -> None:
    Run(folder, layout).go("1").verdict("막힘")
    run = Run(folder, layout, DAY + timedelta(hours=1))
    run.go("1").verdict("통과").go("2").verdict("실패")
    # Taken back twice in a row: the second goes to the verdict before.
    run.go("2").take_back().go("1").take_back().go("1").verdict("미실시")
    run.go("1").take_back()

    # What another run said is not for this one to take back.
    assert verdicts(told(folder, layout)) == [
        ("막힘", False),
        ("통과", True),
        ("미실시", True),
    ]
    assert verdicts(told(folder, layout, TWO)) == [("실패", True)]
    assert told(folder, layout).standing[-1].name == "막힘"


def test_an_earlier_verdict_of_the_same_step_stands_when_the_later_is_taken_back(
    folder: Path, layout: Layout
) -> None:
    run = Run(folder, layout).go("1").verdict("통과").verdict("실패").take_back()

    assert told(folder, layout).standing[-1].name == "통과"
    run.take_back()
    assert told(folder, layout).standing == []


def test_what_happened_belongs_to_the_verdict_it_led_to(
    folder: Path, layout: Layout
) -> None:
    run = Run(folder, layout).go("1")
    run.request("/first").verdict("실패").request("/second").verdict("통과")
    run.request("/after")
    Run(folder, layout, DAY + timedelta(days=1)).go("1").request("/unjudged")

    one = told(folder, layout)
    first, second = one.standing

    def paths(rows: list[history.Row]) -> list[str]:
        return [row.cells["경로"] for row in rows]

    assert paths(one.leading_to(one.requests, first)) == ["/first"]
    assert paths(one.leading_to(one.requests, second)) == ["/second"]
    assert paths(one.unjudged(one.requests)) == ["/after", "/unjudged"]


def test_what_led_to_a_verdict_taken_back_belongs_to_the_one_given_instead(
    folder: Path, layout: Layout
) -> None:
    run = Run(folder, layout).go("1").request("/first").verdict("실패").take_back()
    run.request("/again").verdict("통과")

    one = told(folder, layout)

    found = one.leading_to(one.requests, one.standing[-1])
    assert [row.cells["경로"] for row in found] == ["/first", "/again"]
    assert one.unjudged(one.requests) == []


@pytest.mark.parametrize(
    "cut_off",
    [
        # In the middle of a cell, as a run that was killed leaves it.
        '2027-01-08 09:30:00,2027-01-08 09:31:00.000,3,TS-01,TS-01-01,1,담당자,1,"p, q',
        "2027-01-08 09:30:00,2027-01-08 09:31:00.000,3,TS-01",
        # Before its time was written, where it cannot be told from anything.
        "2027-01-08 09:3",
    ],
)
def test_a_row_cut_off_costs_only_itself(
    folder: Path, layout: Layout, cut_off: str
) -> None:
    Run(folder, layout).go("1").request("/before")
    with (folder / REQUESTS).open("ab") as file:
        file.write(cut_off.encode())
    Run(folder, layout, DAY + timedelta(hours=1)).go("1").request("/a").request("/b")

    kept = read_record(folder, layout)

    assert [row.cells["경로"] for row in kept.requests] == ["/before", "/a", "/b"]
    assert kept.damaged == {REQUESTS: 1}


def test_a_row_cut_off_inside_a_letter_costs_only_itself(
    folder: Path, layout: Layout
) -> None:
    Run(folder, layout).go("1").verdict("통과")
    with (folder / STEPS).open("ab") as file:
        file.write("2027-01-08 09:30:00,2027-01-08 09:31:00.000,3,담".encode()[:-1])

    kept = read_record(folder, layout)

    assert [row.cells["판정"] for row in kept.steps] == ["통과"]
    assert kept.damaged == {STEPS: 1}


def test_rows_set_aside_go_after_those_of_their_run(
    folder: Path, layout: Layout
) -> None:
    run = Run(folder, layout).go("1").verdict("통과")
    with held_by_another_program(folder / STEPS):
        run.go("1").take_back().verdict("실패")
        assert run.book.close()
    Run(folder, layout, DAY + timedelta(hours=1)).go("2").verdict("막힘")

    kept = read_record(folder, layout)

    names = [row.cells["판정"] for row in kept.steps]
    assert names == ["통과", "되돌림", "실패", "막힘"]
    assert verdicts(told(folder, layout)) == [("통과", True), ("실패", False)]


def test_rows_set_aside_are_read_also_when_their_table_was_never_made(
    folder: Path, layout: Layout
) -> None:
    run = Run(folder, layout).go("1")
    (folder / STEPS).touch()
    with held_by_another_program(folder / STEPS):
        run.verdict("통과")
        assert run.book.close()
    (folder / STEPS).unlink()

    assert verdicts(told(folder, layout)) == [("통과", False)]


def test_each_edition_is_gathered_by_itself(folder: Path, layout: Layout) -> None:
    Run(folder, layout, edition="2").go("1").verdict("실패")
    Run(folder, layout, DAY + timedelta(hours=1)).go("1").verdict("통과")

    kept = read_record(folder, layout)

    assert verdicts(gather(kept, "2").told[ONE]) == [("실패", False)]
    assert verdicts(gather(kept, "3").told[ONE]) == [("통과", False)]
    assert gather(kept, "4").told == {}


def test_counts_the_pictures_no_row_names(folder: Path, layout: Layout) -> None:
    run = Run(folder, layout).go("1")
    run.message("M-201", "승인되었습니다.", picture="a.png")
    run.verdict("통과", pictures=["a.png", "(로그인 화면)", "b.png"])
    for name in ("a.png", "b.png", "c.png"):
        (folder / PHOTOS / name).touch()

    assert read_record(folder, layout).unnamed == ["c.png"]


def test_tells_the_notes_runbot_files_from_those_of_a_person(
    folder: Path, layout: Layout
) -> None:
    run = Run(folder, layout).go("1")
    run.note(f"'접수' 창: Runbot이 사이트 'shop'에 로그인했습니다(계정 {ALIAS}).")
    run.note("'접수' 창: 목록이 두 번 떴음")

    found = gather(read_record(folder, layout), "3")

    assert found.own_notes == 1
    (note,) = found.told[ONE].notes
    assert note.cells["사유·메모"] == "'접수' 창: 목록이 두 번 떴음"


def test_knows_every_note_a_recording_files_by_itself() -> None:
    # Taken from the source of the recording, so that a note worded otherwise,
    # or a new one, shows here and not as a person's note in a draft.
    source = Path(record.__file__).read_text(encoding="utf-8")
    filed = [
        call.args[0]
        for call in ast.walk(ast.parse(source))
        if isinstance(call, ast.Call)
        and isinstance(call.func, ast.Attribute)
        and call.func.attr == "_jot"
    ]
    own = [note for note in filed if isinstance(note, ast.JoinedStr)]
    # The one that is left files what a person typed.
    assert len(filed) - len(own) == 1
    assert len(own) == 5
    for note in own:
        said = ""
        for part in note.values:
            if isinstance(part, ast.Constant):
                said += str(part.value)
            else:
                assert isinstance(part, ast.FormattedValue)
                name = ast.unparse(part.value)
                said += "'접수' 창" if name == "where" else "shop-1"
        assert history._OWN_NOTE.fullmatch(said), said


def test_leaves_the_folder_as_it_was(folder: Path, layout: Layout) -> None:
    Run(folder, layout).go("1").request().verdict("통과")
    (folder / PHOTOS).rmdir()
    before = {path: path.read_bytes() for path in folder.iterdir()}

    kept = read_record(folder, layout)

    assert kept.messages == []
    assert {path: path.read_bytes() for path in folder.iterdir()} == before
    assert not (folder / MESSAGES).exists()


def test_will_not_read_what_is_not_a_record_of_this_layout(
    tmp_path: Path, folder: Path, layout: Layout
) -> None:
    with pytest.raises(RunbotError) as missing:
        read_record(folder, layout)
    assert not folder.exists()
    folder.mkdir()
    with pytest.raises(RunbotError) as empty:
        read_record(folder, layout)
    (folder / STEPS).write_text("이름,금액\n김철수,1500\n", encoding="utf-8-sig")
    with pytest.raises(RunbotError) as other:
        read_record(folder, layout)

    assert "기록 폴더가 없습니다" in str(missing.value)
    assert "--out" in str(empty.value)
    assert STEPS in str(other.value)


def test_says_so_when_another_program_keeps_a_table_to_itself(
    folder: Path, layout: Layout
) -> None:
    Run(folder, layout).go("1").verdict("통과")

    with held_by_another_program(folder / STEPS), pytest.raises(RunbotError) as failure:
        read_record(folder, layout)

    assert STEPS in str(failure.value)
