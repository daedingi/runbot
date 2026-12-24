import http.server
import json
import subprocess
import sys
import threading
import time
import uuid
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from http.cookies import SimpleCookie
from pathlib import Path
from typing import Any, Protocol

import fake_app
import fake_book
import pytest

from runbot.scenario import Layout, read_layout

SEED_ROWS = [["김철수", "1500"], ["이영희", "2300"]]


@dataclass
class Site:
    """A local stand-in for a real website.

    It can log a visitor in, offer a file, and show tables. Under /app it also
    runs a small app that people have to sign in to (see fake_app.py). All its
    data is made up.
    """

    url: str
    visits: list[str] = field(default_factory=list)
    # The /gated page shows its table only after this is set: the part a person
    # plays by logging in or choosing what to look at.
    gate: threading.Event = field(default_factory=threading.Event)
    app: fake_app.App = field(default_factory=fake_app.App)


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


@pytest.fixture(autouse=True)
def sites_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Keep every test away from the real site settings; none exist until written."""
    path = tmp_path / "sites.toml"
    monkeypatch.setenv("RUNBOT_SITES", str(path))
    return path


@pytest.fixture(autouse=True)
def scenario_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Keep every test away from the real scenario layout; none exists until written."""
    path = tmp_path / "scenario.toml"
    monkeypatch.setenv("RUNBOT_SCENARIO", str(path))
    return path


@pytest.fixture(autouse=True)
def values_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Keep every test away from the real aliases; there are none until written."""
    path = tmp_path / "values.toml"
    monkeypatch.setenv("RUNBOT_VALUES", str(path))
    return path


@pytest.fixture
def layout(scenario_file: Path) -> Layout:
    """The layout of the made-up workbooks (see fake_book.py), from the settings."""
    scenario_file.write_text(fake_book.LAYOUT, encoding="utf-8")
    return read_layout()


# How the app is recorded, as its settings say it: where it shows its
# messages, which request signs someone in, which answers are read, and the
# screen and the panel that are kept out of every picture.
RECORDED = r"""
messages = [".toast .words", ".notice .words"]
leave_out = '/sign-in$'
answers = '\.json$'
code_fields = ["messageCode"]
no_photo = '/screens/secret$'
no_photo_showing = [".temporary"]
"""


def describe_app(
    url: str,
    *,
    auto_login: bool = True,
    start: str = "main",
    password: str = ".sign-in input[name=password]",
    signed_in: str = "nav a.leave",
    dark_proof: str = "body.night",
    labels: Path | Sequence[Path] | None = None,
    key_shape: bool = True,
    record: str | None = RECORDED,
) -> str:
    """Return site settings that describe, as `app`, the app served at `url`.

    The arguments change one thing each, for tests about settings that are
    wrong or that do not allow something.
    """
    files = [labels] if isinstance(labels, Path) else list(labels or ())
    listed = ", ".join(f"'{file}'" for file in files)
    label_files = f"label_files = [{listed}]" if files else ""
    shape = r"\bLBL_[A-Z0-9_]+\b|\bMSG-\d{4}\b"
    label_pattern = f"label_pattern = '{shape}'" if key_shape else ""
    recorded = f"[app.record]{record}" if record is not None else ""
    return f"""
[app]
url = "{url}/app"
auto_login = {str(auto_login).lower()}
start = "{start}"

[app.sign_in]
id = ".sign-in input[name=user]"
password = "{password}"
submit = ".sign-in button.enter"
signed_in = "{signed_in}"
rejected = ".notice .words"
needs_code = ".sign-in input[name=code]"

[app.sign_out]
open = "nav a.leave"
confirm = ".notice button.yes"

[app.sweep]
error = ".refused .code"
{label_files}
{label_pattern}

[app.modes.dark]
cookies = {{ theme = "dark" }}
shown_by = "{dark_proof}"

[app.modes.en]
local_storage = {{ language = "en" }}
shown_by = 'html[lang="en"]'

{recorded}
"""


TABLES_PAGE = """
<table>
  <caption>월별 매출</caption>
  <thead><tr><th>월</th><th>매출</th></tr></thead>
  <tbody id="sales"></tbody>
</table>
<div role="table" aria-label="재고">
  <div role="row">
    <span role="columnheader">품목</span> <span role="columnheader">수량</span>
  </div>
  <div role="row"><span role="cell">연필</span> <span role="cell">12</span></div>
</div>
<table aria-label="빈 표" style="width: 80px; height: 20px; border: 1px solid"></table>
<script>
  // The rows arrive after the page has loaded, as they do on a dashboard.
  fetch("/sales.json").then(reply => reply.json()).then(rows => {
    document.getElementById("sales").innerHTML = rows.map(row =>
      "<tr>" + row.map(cell => "<td>" + cell + "</td>").join("") + "</tr>").join("");
  });
</script>
"""

GATED_PAGE = """
<script>
  // Nothing to read until the visitor has done their part (see Site.gate).
  fetch("/gate").then(reply => reply.json()).then(rows => {
    document.body.insertAdjacentHTML("beforeend", "<table>" + rows.map(row =>
      "<tr>" + row.map(cell => "<td>" + cell + "</td>").join("") + "</tr>").join("")
      + "</table>");
  });
</script>
"""


@contextmanager
def serve_site() -> Iterator[Site]:
    """Run the local test site for as long as the block lasts."""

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
            elif self.path == "/tables":
                body = TABLES_PAGE
            elif self.path == "/sales.json":
                time.sleep(0.6)
                body = json.dumps([["1월", "1,200"], ["2월", "980"]])
            elif self.path == "/one-table":
                body = "<table><tr><th>이름</th></tr><tr><td>가</td></tr></table>"
            elif self.path == "/gated":
                body = GATED_PAGE
            elif self.path == "/gate":
                # Without the visitor's part there is never anything to show.
                opened = local_site.gate.wait(timeout=30)
                body = json.dumps(
                    [["요청", "상태"], ["가-1", "대기"]] if opened else []
                )
            elif self.path.startswith("/app/"):
                status, extra, body = fake_app.get(
                    local_site.app,
                    self.path,
                    self.headers.get("Cookie", ""),
                    port=int(local_site.url.rsplit(":", 1)[1]),
                )
                headers.update(extra)
            else:
                status, body = 404, "not found"
            self.respond(status, headers, body)

        def do_POST(self) -> None:
            size = int(self.headers.get("Content-Length", "0"))
            status, headers, body = fake_app.post(
                local_site.app,
                self.path,
                self.headers.get("Cookie", ""),
                json.loads(self.rfile.read(size) or b"{}"),
            )
            self.respond(status, headers, body)

        def respond(self, status: int, headers: dict[str, str], body: str) -> None:
            payload = body.encode()
            self.send_response(status)
            for name, value in headers.items():
                self.send_header(name, value)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    class Server(http.server.ThreadingHTTPServer):
        def handle_error(self, request: Any, client_address: Any) -> None:
            # A browser that leaves a page drops its requests; that is not a failure.
            if not isinstance(sys.exception(), ConnectionError):
                super().handle_error(request, client_address)

    server = Server(("127.0.0.1", 0), Handler)
    local_site = Site(url=f"http://127.0.0.1:{server.server_address[1]}")
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield local_site
    finally:
        server.shutdown()
        server.server_close()


@pytest.fixture
def site() -> Iterator[Site]:
    with serve_site() as local_site:
        yield local_site
