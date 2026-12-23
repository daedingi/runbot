"""The account and sweep commands, against the local test app."""

import csv
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from conftest import Site, describe_app
from fake_app import LABELS, PASSWORD, REFUSAL, USER

from runbot.accounts import Credentials, block, credentials, everyone, register
from runbot.cli import main
from runbot.sweep import HEADER


@pytest.fixture
def app(site: Site, sites_file: Path, tmp_path: Path) -> Site:
    """The local site, with its app described in the settings as `app`."""
    labels = tmp_path / "labels.json"
    labels.write_text(json.dumps(LABELS, ensure_ascii=False), encoding="utf-8")
    sites_file.write_text(describe_app(site.url, labels=labels), encoding="utf-8")
    return site


def at_the_keyboard(monkeypatch: pytest.MonkeyPatch, *passwords: str) -> None:
    """Stand in for a person who types USER and then the passwords, unseen."""
    typed = iter(passwords)
    monkeypatch.setattr("runbot.cli._at_terminal", lambda: True)
    monkeypatch.setattr("builtins.input", lambda prompt="": USER)
    monkeypatch.setattr("getpass.getpass", lambda prompt="": next(typed))


def test_account_add_keeps_what_the_person_typed_and_never_shows_it(
    app: Site, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    at_the_keyboard(monkeypatch, PASSWORD, PASSWORD)

    assert main(["account", "add", "clerk", "--site", "app"]) == 0
    assert main(["account", "list"]) == 0

    shown = "".join(capsys.readouterr())
    assert "clerk\tapp\t사용 가능" in shown
    assert USER not in shown
    assert PASSWORD not in shown
    assert credentials("clerk") == Credentials(USER, PASSWORD)


@pytest.mark.parametrize(
    "typed",
    [None, f"{USER}\n{PASSWORD}\n{PASSWORD}\n"],
    ids=["nothing to read", "a program typing"],
)
def test_account_add_takes_a_password_only_from_a_person_at_the_keyboard(
    app: Site, typed: str | None
) -> None:
    # A fresh process, because what counts is where its input really comes from:
    # the null device, as for a command run unattended, or another program.
    result = subprocess.run(
        [sys.executable, "-m", "runbot", "account", "add", "clerk", "--site", "app"],
        input=typed,
        stdin=subprocess.DEVNULL if typed is None else None,
        capture_output=True,
        encoding="utf-8",
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
        check=False,
    )

    assert result.returncode == 1
    assert "터미널" in result.stderr
    # It stopped before asking for anything.
    assert "아이디: " not in result.stderr
    assert everyone() == []


def test_account_add_refuses_a_password_typed_two_different_ways(
    app: Site, monkeypatch: pytest.MonkeyPatch
) -> None:
    at_the_keyboard(monkeypatch, PASSWORD, PASSWORD + "x")

    assert main(["account", "add", "clerk", "--site", "app"]) == 1

    assert everyone() == []


def test_account_add_refuses_a_site_the_settings_do_not_describe(
    app: Site, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    at_the_keyboard(monkeypatch, PASSWORD, PASSWORD)

    assert main(["account", "add", "clerk", "--site", "ap"]) == 1

    assert "'ap'" in capsys.readouterr().err
    assert everyone() == []


def test_account_list_says_why_an_account_was_switched_off(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert main(["account", "list"]) == 0
    assert "없습니다" in capsys.readouterr().out
    register("clerk", "app", USER, PASSWORD)
    block("clerk", f"사이트가 거절했습니다: {REFUSAL}")

    assert main(["account", "list"]) == 0

    assert REFUSAL in capsys.readouterr().out


def test_account_remove_forgets_the_account(
    capsys: pytest.CaptureFixture[str],
) -> None:
    register("clerk", "app", USER, PASSWORD)

    assert main(["account", "remove", "clerk"]) == 0
    assert main(["account", "remove", "clerk"]) == 1

    assert everyone() == []
    assert capsys.readouterr().err


def test_account_check_signs_in_and_out_again(
    app: Site, capsys: pytest.CaptureFixture[str]
) -> None:
    register("clerk", "app", USER, PASSWORD)

    assert main(["account", "check", "clerk"]) == 0

    assert app.app.attempts == [(USER, True)]
    assert app.app.sessions == {}
    assert PASSWORD not in "".join(capsys.readouterr())


def test_account_check_reports_a_refusal_once_and_then_keeps_away(
    app: Site, capsys: pytest.CaptureFixture[str]
) -> None:
    register("clerk", "app", USER, "wrong-guess")

    assert main(["account", "check", "clerk"]) == 1
    refused = "".join(capsys.readouterr())
    visits = len(app.visits)
    assert main(["account", "check", "clerk"]) == 1

    assert REFUSAL in refused
    assert "wrong-guess" not in refused + "".join(capsys.readouterr())
    # The second time, no page was opened at all.
    assert len(app.visits) == visits
    assert app.app.attempts == [(USER, False)]


def test_browser_sweep_signs_in_checks_each_screen_and_signs_out(
    app: Site, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    register("clerk", "app", USER, PASSWORD)
    screens = tmp_path / "screens.txt"
    screens.write_text("screens/private\n", encoding="utf-8")
    target = tmp_path / "훑기.csv"
    command = ["browser", "sweep", "--account", "clerk", "--urls", str(screens)]

    assert main([*command, "--mode", "en", "--csv", str(target)]) == 0

    rows = list(csv.reader(target.read_text(encoding="utf-8-sig").splitlines()))
    assert rows[0] == HEADER
    assert rows[1][:2] == [f"{app.url}/app/screens/private", "열림"]
    assert rows[2][2:6] == ["라벨", "키 그대로 보임", "LBL_NAME", "span.raw"]
    assert len(rows) == 3
    assert app.app.attempts == [(USER, True)]
    assert app.app.sessions == {}
    assert (
        "화면 1개 중 1개를 확인했습니다. 라벨 1건, 대비 0건." in capsys.readouterr().out
    )


def test_browser_sweep_signs_out_even_from_a_last_screen_with_no_way_out(
    app: Site, tmp_path: Path
) -> None:
    register("clerk", "app", USER, PASSWORD)
    screens = tmp_path / "screens.txt"
    screens.write_text("screens/private\nscreens/broken\n", encoding="utf-8")
    target = tmp_path / "result.csv"
    command = ["browser", "sweep", "--account", "clerk", "--urls", str(screens)]

    assert main([*command, "--check", "contrast", "--csv", str(target)]) == 0

    rows = list(csv.reader(target.read_text(encoding="utf-8-sig").splitlines()))
    assert [row[1] for row in rows[1:]] == ["열림", "열리지 않음"]
    assert app.app.sessions == {}


def test_browser_sweep_keeps_what_it_found_when_the_sign_in_is_lost(
    app: Site, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    register("clerk", "app", USER, PASSWORD)
    screens = tmp_path / "screens.txt"
    lost_on_the_way = "screens/private\nscreens/timeout\nscreens/private\n"
    screens.write_text(lost_on_the_way, encoding="utf-8")
    target = tmp_path / "result.csv"
    command = ["browser", "sweep", "--account", "clerk", "--urls", str(screens)]

    assert main([*command, "--check", "contrast", "--csv", str(target)]) == 1

    rows = list(csv.reader(target.read_text(encoding="utf-8-sig").splitlines()))
    assert [row[1] for row in rows[1:]] == ["열림", "로그인 풀림"]
    shown = capsys.readouterr()
    assert "screens/timeout: 로그인이 풀려" in shown.err
    assert "화면 3개 중 1개를 확인했습니다." in shown.out


def test_browser_sweep_fails_when_no_screen_could_be_checked(
    app: Site, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    screens = tmp_path / "screens.txt"
    screens.write_text("screens/broken\n", encoding="utf-8")
    command = ["browser", "sweep", "--site", "app", "--urls", str(screens)]

    assert main([*command, "--check", "contrast"]) == 1

    shown = capsys.readouterr()
    assert "열리지 않음,,,,,,HTTP 500" in shown.out
    assert "검사한 것이 없습니다" in shown.err


def test_browser_sweep_checks_where_to_save_before_it_opens_anything(
    app: Site, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    screens = tmp_path / "screens.txt"
    screens.write_text("screens/clean\n", encoding="utf-8")
    target = tmp_path / "no-such-folder" / "result.csv"
    command = ["browser", "sweep", "--site", "app", "--urls", str(screens)]

    assert main([*command, "--csv", str(target)]) == 1

    assert str(target) in capsys.readouterr().err
    assert app.visits == []
