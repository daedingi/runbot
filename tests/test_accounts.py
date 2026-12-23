"""Registered accounts: kept encrypted, named freely, and switched off when refused."""

import base64
import json
from collections.abc import Callable
from pathlib import Path

import pytest

from runbot.accounts import (
    Account,
    Credentials,
    block,
    clear,
    credentials,
    everyone,
    find,
    register,
    remove,
)
from runbot.errors import RunbotError

PASSWORD = "S3cret-비밀!"


def test_gives_back_what_was_registered(runbot_home: Path) -> None:
    register("clerk", "app", "tester", PASSWORD)

    assert credentials("clerk") == Credentials("tester", PASSWORD)


def test_keeps_neither_the_id_nor_the_password_readable(runbot_home: Path) -> None:
    register("clerk", "app", "tester", PASSWORD)

    kept = (runbot_home / "accounts.json").read_bytes()
    for secret in ("tester", PASSWORD, "S3cret", json.dumps(PASSWORD)):
        assert secret.encode() not in kept
        assert base64.b64encode(secret.encode()) not in kept


def test_lists_accounts_by_name_without_what_they_type() -> None:
    register("zoe", "app", "second", "pw-2")
    register("clerk", "app", "tester", PASSWORD)

    assert everyone() == [Account("clerk", "app"), Account("zoe", "app")]
    assert PASSWORD not in repr(credentials("clerk"))


def test_an_account_switched_off_stays_off_until_registered_again() -> None:
    register("clerk", "app", "tester", "wrong-guess")

    block("clerk", "사이트가 거절했습니다")
    assert find("clerk").blocked == "사이트가 거절했습니다"

    register("clerk", "app", "tester", PASSWORD)
    assert find("clerk").blocked is None


def test_an_account_is_switched_on_again_once_a_sign_in_is_confirmed() -> None:
    register("clerk", "app", "tester", PASSWORD)
    block("clerk", "결과 미확인")

    clear("clerk")

    assert find("clerk").blocked is None


def test_forgets_an_account() -> None:
    register("clerk", "app", "tester", PASSWORD)

    remove("clerk")

    assert everyone() == []


@pytest.mark.parametrize("use", [find, credentials, remove])
def test_says_how_to_register_an_account_it_does_not_have(
    use: Callable[[str], object],
) -> None:
    register("clerk", "app", "tester", PASSWORD)

    with pytest.raises(RunbotError) as failure:
        use("cashier")

    assert "clerk" in str(failure.value)
    assert "runbot account add" in str(failure.value)


@pytest.mark.parametrize(
    ("name", "user_id", "password"),
    [
        ("", "tester", "pw"),
        ("front desk", "tester", "pw"),
        ("clerk", "", "pw"),
        ("clerk", "tester", ""),
    ],
    ids=["no name", "name with a space", "no id", "no password"],
)
def test_refuses_to_register_half_an_account(
    name: str, user_id: str, password: str
) -> None:
    with pytest.raises(RunbotError):
        register(name, "app", user_id, password)

    assert everyone() == []


def test_reports_a_password_it_can_no_longer_open(runbot_home: Path) -> None:
    register("clerk", "app", "tester", PASSWORD)
    file = runbot_home / "accounts.json"
    records = json.loads(file.read_text(encoding="utf-8"))
    # As when the file was copied from another PC or another Windows account.
    records["clerk"]["secret"] = base64.b64encode(b"sealed elsewhere").decode()
    file.write_text(json.dumps(records), encoding="utf-8")

    with pytest.raises(RunbotError) as failure:
        credentials("clerk")

    assert "runbot account add" in str(failure.value)
