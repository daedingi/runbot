"""Accounts a person has registered for automatic sign-in.

The person types the ID and password once. Runbot encrypts them for that
person's Windows account and keeps them outside the project. Whoever asks for
a sign-in afterwards, a person or a program, gives only the name the account
was registered under and never sees what was typed.
"""

import base64
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from runbot.errors import RunbotError
from runbot.home import data_dir

# Mixed into the encryption, so that only what Runbot stored here opens again.
_PURPOSE = b"runbot.accounts"


@dataclass(frozen=True)
class Account:
    """A registered account: what it is called and which site it signs in to."""

    name: str
    site: str
    # Why automatic sign-in is switched off for it, when it is.
    blocked: str | None = None
    # Whether a wrong password was typed for it on purpose, and it has not been
    # signed in with since. Sites count refusals in a row, and lock an account
    # after a few.
    refused: bool = False


@dataclass(frozen=True)
class Credentials:
    """What an account types to sign in. Never printed and never logged."""

    user_id: str
    password: str

    def __repr__(self) -> str:
        return "Credentials(...)"


def register(name: str, site: str, user_id: str, password: str) -> None:
    """Remember an account under `name`, in place of any other of that name.

    Registering again is also how a person switches automatic sign-in back on
    after Runbot switched it off.
    """
    if not name or any(character.isspace() for character in name):
        raise RunbotError("계정 별칭은 빈칸 없이 적어 주세요.")
    if not user_id or not password:
        raise RunbotError("아이디와 비밀번호를 모두 입력해야 합니다.")
    records = _load()
    records[name] = {
        "site": site,
        "secret": _seal(Credentials(user_id, password)),
        "blocked": None,
    }
    _save(records)


def find(name: str) -> Account:
    """Return the account registered under `name`."""
    return _account(name, _record(_load(), name))


def everyone() -> list[Account]:
    """Return every registered account, in name order."""
    return [_account(name, record) for name, record in sorted(_load().items())]


def credentials(name: str) -> Credentials:
    """Return what the account types to sign in, decrypted."""
    return _open(name, _record(_load(), name)["secret"])


def remove(name: str) -> None:
    """Forget the account registered under `name`."""
    records = _load()
    _record(records, name)
    del records[name]
    _save(records)


def block(name: str, reason: str) -> None:
    """Switch automatic sign-in off for an account, until it is registered again."""
    _set_blocked(name, reason)


def clear(name: str) -> None:
    """Switch automatic sign-in back on, after the site confirmed a sign-in."""
    _set_blocked(name, None)


def note_refusal(name: str, *, open_still: bool) -> None:
    """Note a refusal caused on purpose, or that a sign-in has made it good."""
    records = _load()
    _record(records, name)["refused"] = open_still
    _save(records)


def _set_blocked(name: str, reason: str | None) -> None:
    records = _load()
    _record(records, name)["blocked"] = reason
    _save(records)


def _account(name: str, record: dict[str, Any]) -> Account:
    return Account(
        name=name,
        site=record["site"],
        blocked=record["blocked"],
        # Not there in what was written before there was such a thing.
        refused=record.get("refused", False),
    )


def _record(records: dict[str, dict[str, Any]], name: str) -> dict[str, Any]:
    if name not in records:
        known = ", ".join(sorted(records)) or "없음"
        raise RunbotError(
            f"계정 '{name}': 등록되어 있지 않습니다. 등록된 계정: {known}. "
            "등록은 사용자가 터미널에서 `runbot account add`로 합니다."
        )
    return records[name]


def _file() -> Path:
    return data_dir() / "accounts.json"


def _load() -> dict[str, dict[str, Any]]:
    path = _file()
    try:
        records: dict[str, dict[str, Any]] = json.loads(path.read_text("utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as error:
        raise RunbotError(f"{path}: 계정 파일을 읽을 수 없습니다.") from error
    return records


def _save(records: dict[str, dict[str, Any]]) -> None:
    path = _file()
    path.parent.mkdir(parents=True, exist_ok=True)
    # Written beside the file and swapped in, so a failure cannot leave half a file.
    fresh = path.with_suffix(".new")
    fresh.write_text(json.dumps(records, ensure_ascii=False, indent=2), "utf-8")
    fresh.replace(path)


def _seal(secret: Credentials) -> str:
    # Imported here so that commands which never touch an account start fast.
    import win32crypt

    plain = json.dumps([secret.user_id, secret.password]).encode()
    sealed: bytes = win32crypt.CryptProtectData(
        plain, "Runbot", _PURPOSE, None, None, 0
    )
    return base64.b64encode(sealed).decode("ascii")


def _open(name: str, sealed: str) -> Credentials:
    import pywintypes
    import win32crypt

    try:
        _note, plain = win32crypt.CryptUnprotectData(
            base64.b64decode(sealed), _PURPOSE, None, None, 0
        )
        user_id, password = json.loads(plain)
    except pywintypes.error, ValueError:
        # Windows opens it only for the account, on the PC, that sealed it.
        raise RunbotError(
            f"계정 '{name}': 저장된 비밀번호를 이 Windows 계정으로는 열 수 없습니다. "
            "`runbot account add`로 다시 등록하세요."
        ) from None
    return Credentials(user_id, password)
