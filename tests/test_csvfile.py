"""CSV files with Korean text, as spreadsheet programs save and open them."""

from pathlib import Path

import pytest

from runbot.csvfile import read_rows, write_rows
from runbot.errors import RunbotError


@pytest.mark.parametrize("encoding", ["utf-8-sig", "utf-8", "cp949"])
def test_reads_korean_csv_however_the_spreadsheet_saved_it(
    tmp_path: Path, encoding: str
) -> None:
    path = tmp_path / "rows.csv"
    path.write_bytes("이름,금액\r\n홍길동,9900\r\n".encode(encoding))

    assert read_rows(path) == [{"이름": "홍길동", "금액": "9900"}]


def test_rejects_a_file_in_an_encoding_it_cannot_read(tmp_path: Path) -> None:
    path = tmp_path / "rows.csv"
    path.write_bytes("이름,금액\r\n홍길동,9900\r\n".encode("utf-16"))

    with pytest.raises(RunbotError):
        read_rows(path)


@pytest.mark.parametrize("line", ["홍길동", "홍길동,9900,덤"])
def test_rejects_a_row_whose_cells_do_not_match_the_header(
    tmp_path: Path, line: str
) -> None:
    path = tmp_path / "rows.csv"
    path.write_text(f"이름,금액\n{line}\n", encoding="utf-8")

    with pytest.raises(RunbotError):
        read_rows(path)


def test_written_csv_opens_in_a_spreadsheet_with_korean_intact(tmp_path: Path) -> None:
    path = tmp_path / "rows.csv"

    write_rows(path, [["이름", "금액"], ["홍길동", "9900"]])

    assert path.read_bytes() == "\ufeff이름,금액\r\n홍길동,9900\r\n".encode()


def test_reports_a_file_that_is_not_there(tmp_path: Path) -> None:
    with pytest.raises(RunbotError):
        read_rows(tmp_path / "없는 파일.csv")
