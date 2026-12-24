"""Made-up records, filed through the logbook a real recording files through.

A `Run` stands for one run of `runbot browser record`: what it is told goes
into the folder's tables a second apart, in the order it is told.
"""

from collections.abc import Sequence
from datetime import datetime, timedelta
from pathlib import Path

from runbot import marks, record
from runbot.logbook import Logbook, Place
from runbot.scenario import Layout

DAY = datetime(2027, 1, 8, 9, 30, 0)
# What a record keeps word for word, and a draft must not: a wording without a
# code, a host outside the sites, and the name of an account.
VALUE, HOST, ALIAS = "접수번호 A-1009 확인 바람", "fonts.example.net", "clerk-7"


class Run:
    """One run, filing what a person and the app did into a folder."""

    def __init__(
        self,
        folder: Path,
        layout: Layout,
        started: datetime = DAY,
        *,
        edition: str = "3",
    ) -> None:
        self.book = Logbook(folder, layout, started)
        self.book.open()
        self.now = started
        self.edition = edition
        self.at = Place(edition)

    def go(self, step: str, case: str = "TS-01-01", sheet: str = "TS-01") -> Run:
        """Put a step in front: what comes next is filed under it."""
        self.at = Place(self.edition, sheet, case, step, "담당자")
        return self

    def past_the_end(self) -> Run:
        """Go on past the last step."""
        self.at = Place(self.edition)
        return self

    def verdict(
        self,
        name: str,
        reason: str = "",
        *,
        check: str = "",
        expected: str = "",
        came: str = "",
        answered: str = "",
        missing: str = "",
        pictures: Sequence[str] = (),
    ) -> Run:
        """Give a verdict on the step in front."""
        cells = ["창구", name, reason, check, expected, came, answered, missing]
        listed = "; ".join(pictures)
        self.book.steps.add([*self._where(), *cells, "0", "0", "0", listed, "/orders"])
        return self

    def take_back(self) -> Run:
        """Take back the verdict of the step in front."""
        self.book.steps.add([*self._where(), "창구", marks.TAKEN_BACK])
        return self

    def note(self, words: str) -> Run:
        """File a note under the step in front."""
        self.book.steps.add([*self._where(), "창구", marks.NOTED, words])
        return self

    def message(
        self,
        code: str,
        words: str,
        *,
        kind: str = record.ON_SCREEN,
        stands: str = record.SAME,
        expected: str = "",
        answer: str = "",
        picture: str = "",
    ) -> Run:
        """File a message the app showed."""
        cells = ["1", "shop", "/orders", kind, stands, code, words]
        self.book.messages.add([*self._where(), *cells, expected, answer, picture])
        return self

    def unknown(self) -> Run:
        """File a message no code was found for, kept as the screen said it."""
        return self.message("", VALUE, stands=record.NO_CODE)

    def request(
        self, path: str = "/orders/list", status: str = "200", note: str = ""
    ) -> Run:
        """File a request to the site."""
        cells = ["1", "shop", "POST", path, status, "12", "xhr", "page, size", "", ""]
        self.book.requests.add([*self._where(), *cells, "", note])
        return self

    def outside(self, count: int) -> Run:
        """File requests that went outside the sites."""
        cells = ["", "", "", HOST, "200", *[""] * 6, f"사이트 밖 {count}건"]
        self.book.requests.add([*self._where(), *cells])
        return self

    def _where(self) -> list[str]:
        self.now += timedelta(seconds=1)
        return self.book.row(self.now.timestamp(), self.at)
