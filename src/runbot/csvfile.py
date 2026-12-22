"""CSV files as spreadsheet programs on Korean Windows write and read them."""

import csv
import io
from collections.abc import Iterable, Sequence
from pathlib import Path

from runbot.errors import RunbotError


def read_rows(path: Path) -> list[dict[str, str]]:
    """Read a CSV file with a header line into one dict per row.

    Spreadsheet programs on Korean Windows save CSV either as UTF-8 or as
    CP949, so both are accepted.
    """
    try:
        data = path.read_bytes()
    except OSError as error:
        raise RunbotError(f"{path}: 파일을 읽을 수 없습니다.") from error
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        try:
            text = data.decode("cp949")
        except UnicodeDecodeError as error:
            raise RunbotError(
                f"{path}: UTF-8이나 CP949로 저장한 CSV만 읽을 수 있습니다."
            ) from error

    rows: list[dict[str, str]] = []
    reader = csv.DictReader(io.StringIO(text, newline=""))
    for row in reader:
        if None in row or None in row.values():
            raise RunbotError(
                f"{path} {reader.line_num}번째 줄: 칸 수가 제목 줄과 다릅니다."
            )
        rows.append(row)
    return rows


def write_rows(path: Path, rows: Iterable[Sequence[str]]) -> None:
    """Write rows as a CSV file that spreadsheet programs open with Korean intact.

    The byte order mark at the start is what tells them the file is UTF-8.
    """
    with path.open("w", encoding="utf-8-sig", newline="") as file:
        csv.writer(file).writerows(rows)
