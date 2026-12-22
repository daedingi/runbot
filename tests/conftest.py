import http.server
import threading
from collections.abc import Iterator
from dataclasses import dataclass, field
from http.cookies import SimpleCookie
from pathlib import Path

import pytest


@dataclass
class Site:
    """A local stand-in for a real website: it can log a visitor in and offer a file."""

    url: str
    visits: list[str] = field(default_factory=list)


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
