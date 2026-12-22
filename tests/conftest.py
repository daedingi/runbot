import http.server
import json
import subprocess
import sys
import threading
import uuid
from collections.abc import Iterator
from dataclasses import dataclass, field
from http.cookies import SimpleCookie
from pathlib import Path
from typing import Any, Protocol

import pytest

SEED_ROWS = [["김철수", "1500"], ["이영희", "2300"]]


@dataclass
class Site:
    """A local stand-in for a real website: it can log a visitor in and offer a file."""

    url: str
    visits: list[str] = field(default_factory=list)


@dataclass
class Program:
    """The fake ledger program (see fake_program.py), running in its own process."""

    title: str
    state_file: Path
    process: subprocess.Popen[str]

    def close(self) -> None:
        """End the program, as if the person had closed it."""
        self.process.terminate()
        self.process.wait(timeout=5)

    def rows(self) -> list[list[str]]:
        """The rows the program itself holds."""
        rows: list[list[str]] = self._state()["rows"]
        return rows

    def fields(self) -> dict[str, str]:
        """The text the program itself has in its 이름 and 금액 boxes."""
        fields: dict[str, str] = self._state()["fields"]
        return fields

    def _state(self) -> dict[str, Any]:
        state: dict[str, Any] = json.loads(self.state_file.read_text(encoding="utf-8"))
        return state


class StartProgram(Protocol):
    def __call__(
        self, title: str | None = None, *, extras: bool = False
    ) -> Program: ...


@pytest.fixture
def start_program(tmp_path: Path) -> Iterator[StartProgram]:
    """Start fake programs, each holding SEED_ROWS; all are closed after the test."""
    programs: list[Program] = []

    def start(title: str | None = None, *, extras: bool = False) -> Program:
        title = title or f"Runbot 시험 장부 {uuid.uuid4().hex[:8]}"
        state_file = tmp_path / f"program-{len(programs)}.json"
        command = [
            sys.executable,
            str(Path(__file__).with_name("fake_program.py")),
            title,
            str(state_file),
            json.dumps(SEED_ROWS),
        ]
        process = subprocess.Popen(
            [*command, "extras"] if extras else command,
            stdout=subprocess.PIPE,
            text=True,
        )
        programs.append(Program(title, state_file, process))
        assert process.stdout is not None
        assert process.stdout.readline().strip() == "ready"
        return programs[-1]

    yield start
    for program in programs:
        program.close()


@pytest.fixture
def program(start_program: StartProgram) -> Program:
    return start_program()


@pytest.fixture(autouse=True)
def runbot_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Keep every test away from the real browser profile."""
    home = tmp_path / "runbot-home"
    monkeypatch.setenv("RUNBOT_HOME", str(home))
    return home


@pytest.fixture
def site() -> Iterator[Site]:
    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            pass

        def do_GET(self) -> None:
            local_site.visits.append(self.path)
            status = 200
            headers = {"Content-Type": "text/html; charset=utf-8"}
            if self.path == "/login":
                headers["Set-Cookie"] = "user=runbot; Max-Age=3600; Path=/"
                body = "logged in"
            elif self.path == "/me":
                cookie = SimpleCookie(self.headers.get("Cookie", ""))
                user = cookie["user"].value if "user" in cookie else "anonymous"
                body = f"user={user}"
            elif self.path == "/files":
                body = '<a href="/report.csv">report</a>'
            elif self.path == "/report.csv":
                headers = {
                    "Content-Type": "text/csv",
                    "Content-Disposition": 'attachment; filename="report.csv"',
                }
                body = "name,amount\nrunbot,1\n"
            else:
                status, body = 404, "not found"
            payload = body.encode()
            self.send_response(status)
            for name, value in headers.items():
                self.send_header(name, value)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    local_site = Site(url=f"http://127.0.0.1:{server.server_address[1]}")
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield local_site
    server.shutdown()
    server.server_close()
