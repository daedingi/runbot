import pytest

from runbot.cli import main


def test_main_prints_greeting(capsys: pytest.CaptureFixture[str]) -> None:
    exit_code = main()

    assert exit_code == 0
    assert capsys.readouterr().out == "Hello from runbot!\n"
