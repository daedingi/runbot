"""Recording what a browser does while a person goes through a scenario.

The person works the app in the browser's window, and says at the terminal
which step is done and how it went. Runbot presses nothing and types nothing.
It listens to the whole browser, so a new window or tab is heard like the
first, and files what it hears under the step in front: the requests the app
made, the messages it showed, pictures of its screens.

What is kept has no values in it. Of a request, the path it went to and the
names of its fields; of an answer, how many rows it lists; of a message, its
code and the wording the app's files give that code. A request that signs
someone in leaves nothing at all, and a screen that shows the sign-in form is
not photographed.

A window the site itself opens to tell or ask something is left for the
person to answer. Runbot notes what it said and which way it was answered.

A recording can also give each of the people a scenario is gone through as
windows with a sign-in of their own (see seats.py). There Runbot signs in the
accounts registered for a seat when the seat is first taken, and signs them
out at the end. That is all it does on a page of its own accord, and of it
nothing is kept but a note that it was done.

If the person allows it, another program can work the app in their place, as
far as the settings let it (see helper.py). What it presses is recorded like
what a person presses, and a verdict it gives says that it did.

With a procedure for each step (see procedure.py) nobody has to be there at
all: Runbot signs in, does what the procedure says in the same bounds a helper
has, holds what it sees against what is expected, and goes on.
"""

import contextlib
import json
import signal
import time
from collections import Counter, deque
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol
from urllib.parse import urlsplit

from runbot import (
    accounts,
    helper,
    marks,
    messages,
    procedure,
    signin,
    sites,
    traffic,
)
from runbot.browser import raise_front, shown
from runbot.errors import RunbotError
from runbot.logbook import Logbook, Place
from runbot.marks import Kind

if TYPE_CHECKING:
    from playwright.sync_api import (
        Browser,
        BrowserContext,
        CDPSession,
        Dialog,
        Page,
        Request,
        Response,
    )

    from runbot.messages import Index, Wording
    from runbot.procedure import Findings, Row, Task
    from runbot.scenario import Layout, Step
    from runbot.seats import Seat, Seating
    from runbot.sites import Screen, Site

# How a message stands against the codes its step expects.
SAME, AMONG, OTHER = "예상과 같음", "예상 코드가 후보에 있음", "예상과 다름"
NO_CODE, NONE_EXPECTED = "코드 못 찾음", "예상 코드 없음"
# How a whole step stands, when it expects a code.
AS_EXPECTED, NOT_SHOWN = "예상대로", "예상 코드 안 뜸"

ON_SCREEN = "화면 메시지"
# The windows a site opens through the browser itself, by what the browser calls them.
_WINDOWS = {
    "alert": "알림 창",
    "confirm": "확인 창",
    "prompt": "입력 창",
    "beforeunload": "나가기 확인 창",
}
# The requests a screen makes to do its work. The rest, its pictures and its
# scripts, are worth a row only when they fail.
_WORK = ("document", "xhr", "fetch")
# Milliseconds of the browser's events let through between looks at the keyboard.
_TICK = 50
# Milliseconds a picture may take before the page is given up on.
_PICTURE_WAIT = 5000
# Seconds a verdict waits for requests that are still on their way, and how
# old a request may be to be waited for: one a page keeps open for minutes,
# to be told of news, is not part of a step.
_SETTLE, _RECENT = 1.0, 10.0
# After a helper's press: how long its requests may take, and for how long
# there have to be none for the screen to be taken as done.
_ANSWERED, _CALM = 10.0, 0.4
# What a verdict that a helper gave begins with.
_BY_HELPER = "세션 판정: "
# What one begins with that Runbot came to by itself.
_BY_ITSELF = "자동 판정: "
# Seconds by which the word of a Ctrl+C can trail the loss of the browser it
# took along.
_LAG = 0.3
# Seconds each wait of a sign-out at the end of a run may take.
_LEAVE_WAIT = 10.0
# An answer larger than this many bytes is not read.
_LARGE = 20_000_000
# How much of a wording that has no code is kept.
_LONGEST = 1000
_TELL = "__runbotTell"

# Runs in every page, and in every frame of it, before the page's own
# scripts. It tells, the moment it shows, each piece of text that comes up
# where the site shows its messages; a message can be gone again long before
# anyone marks the step.
_WATCH = r"""(() => {
  if (window.__runbotWatching) return;
  window.__runbotWatching = true;
  const sites = __SITES__;
  const mine = () => {
    for (const site of sites) {
      const top = new URL(site.url);
      const under = top.pathname.replace(/\/$/, "") + "/";
      const here = location.pathname;
      if (location.origin === top.origin
          && (here === top.pathname || here.startsWith(under))) {
        return site;
      }
    }
    return null;
  };
  const tell = payload => {
    const told = window.__runbotTell;
    if (typeof told !== "function") return;
    try { Promise.resolve(told(payload)).catch(() => {}); } catch (error) {}
  };
  const seen = element =>
    element.checkVisibility({checkOpacity: true, checkVisibilityCSS: true})
      && element.getClientRects().length > 0;
  // What each message's place said when it was last told.
  const said = new Map();
  const look = () => {
    const site = mine();
    if (!site) return;
    const showing = new Set();
    for (const selector of site.messages) {
      let places = [];
      try { places = document.querySelectorAll(selector); } catch (error) { continue; }
      for (const place of places) {
        if (!seen(place)) continue;
        const text = (place.innerText || "").replace(/\s+/g, " ").trim().slice(0, 4000);
        if (!text) continue;
        showing.add(place);
        if (said.get(place) !== text) {
          said.set(place, text);
          tell({text, at: Date.now()});
        }
      }
    }
    // Forgotten once gone, so that the same message is told again when it returns.
    for (const place of Array.from(said.keys())) {
      if (!showing.has(place)) said.delete(place);
    }
  };
  let due = false;
  const soon = () => {
    if (due) return;
    due = true;
    setTimeout(() => { due = false; look(); }, 0);
  };
  new MutationObserver(soon).observe(document, {
    subtree: true, childList: true, attributes: true, characterData: true,
  });
  // A message that fades in changes nothing in the page while it does.
  setInterval(look, 250);
  // Told when asked for: that someone put a hand to this window. Nothing of
  // what they pressed or typed is looked at.
  if (__USE__) {
    let last = 0;
    const used = () => {
      const now = Date.now();
      if (now - last < 1000) return;
      last = now;
      tell({used: true, at: now});
    };
    for (const kind of ["pointerdown", "keydown"]) {
      window.addEventListener(kind, () => used(), true);
    }
  }
})();"""

# Runs before a page's own scripts and gives the site what it remembers a mode
# by, where it remembers nothing yet: what a person switches to later stays.
_SET_MODE = """(() => {
  const {origin, path, stored} = __MODE__;
  const here = location.pathname;
  if (location.origin !== origin) return;
  if (here !== path && !here.startsWith(path.replace(/\\/$/, "") + "/")) return;
  for (const [key, value] of Object.entries(stored)) {
    if (localStorage.getItem(key) === null) localStorage.setItem(key, value);
  }
})();"""

_NOT_CSS = """selectors => selectors.filter(selector => {
    try {
        document.querySelector(selector);
        return false;
    } catch (error) {
        return true;
    }
})"""


class Keys(Protocol):
    """Where the lines a person types come from."""

    def line(self) -> str | None:
        """Return a line typed since the last call, or None if there is none yet.

        Raises EOFError once no line will come.
        """


@dataclass
class Summary:
    """What a run added to its record."""

    verdicts: Counter[str] = field(default_factory=Counter)
    messages: int = 0
    # Messages that were not what their step expects.
    differing: int = 0
    requests: int = 0
    failed: int = 0
    pictures: int = 0
    # Ended by Ctrl+C.
    interrupted: bool = False
    # What the person has to know about how the record was saved.
    notices: list[str] = field(default_factory=list)

    def line(self) -> str:
        """Say in one line what was recorded."""
        judged = ", ".join(
            f"{verdict} {self.verdicts[verdict]}건" for verdict in marks.VERDICTS
        )
        return (
            f"판정 {sum(self.verdicts[verdict] for verdict in marks.VERDICTS)}건"
            f"({judged}), 메시지 {self.messages}건(예상과 다름 {self.differing}건), "
            f"요청 {self.requests}건(실패 {self.failed}건), 사진 {self.pictures}장"
        )


def ready(chosen: Sequence[Site], modes: Sequence[str] = ()) -> None:
    """Raise unless every site is described well enough to be recorded.

    `modes` are the modes the windows are to open in, which every site needs.

    Nothing is opened, so a caller can find out before it starts a browser.
    """
    if not chosen:
        raise RunbotError("기록할 사이트가 없습니다.")
    for site in chosen:
        if site.record is None:
            raise RunbotError(
                f"사이트 '{site.name}': 기록 설정(record)이 없습니다. "
                f"{sites.settings_file()}의 이 사이트에 [{site.name}.record] 표를 "
                "적으세요."
            )
        if site.sign_in and site.record.leave_out is None:
            raise RunbotError(
                f"사이트 '{site.name}': 로그인 요청의 경로(record의 leave_out)가 "
                "없습니다. 로그인 요청을 기록에서 빼려면 꼭 적어야 합니다."
            )
        for name in modes:
            sites.mode_of(site, name)


def read_indexes(chosen: Sequence[Site], layout: Layout) -> dict[str, Index]:
    """Read the messages of each site, to tell a message's code by its wording.

    Returns the index of each site by the site's name. A site that lists no
    label files has none, and neither has any site when the layout does not
    say what message codes and message files look like.
    """
    if layout.message_code is None or not layout.message_files:
        return {}
    read: dict[tuple[Path, ...], Index] = {}
    found: dict[str, Index] = {}
    for site in chosen:
        files = site.sweep.label_files
        if not files:
            continue
        if files not in read:
            index = messages.read_index(files, layout, f"사이트 '{site.name}'")
            # The first look through thousands of wordings takes a second or
            # two. It is spent here, not when the first message shows and its
            # picture has to be taken before it is gone.
            index.saying("")
            index.saying("", nearly=True)
            read[files] = index
        found[site.name] = read[files]
    return found


def chosen_steps(
    steps: Sequence[Step], sheets: Sequence[str], cases: Sequence[str]
) -> list[Step]:
    """Return the steps of the named sheets and cases, in the workbook's order.

    All the steps come back when neither a sheet nor a case is named.
    """
    for kind, names, known in (
        ("시트", sheets, {step.sheet for step in steps}),
        ("케이스", cases, {step.case_id for step in steps}),
    ):
        missing = [name for name in names if name not in known]
        if missing:
            raise RunbotError(
                f"{kind} {', '.join(missing)}: 엑셀에 없습니다. "
                f"있는 {kind}: {', '.join(sorted(known))}"
            )
    if not sheets and not cases:
        return list(steps)
    return [step for step in steps if step.sheet in sheets or step.case_id in cases]


def held(candidates: Sequence[str], expected: Sequence[str]) -> str:
    """Say how the codes a message can be stand against the codes a step expects.

    Codes can share a wording, so a message seen on a screen may be any of
    several. It is the expected one for certain only when it can be no other.
    """
    if not candidates:
        return NO_CODE
    if not expected:
        return NONE_EXPECTED
    hits = [code for code in candidates if code in expected]
    if not hits:
        return OTHER
    return SAME if len(hits) == len(candidates) else AMONG


def record(
    page: Page,
    chosen: Sequence[Site],
    steps: Sequence[Step],
    layout: Layout,
    indexes: Mapping[str, Index],
    book: Logbook,
    keys: Keys,
    say: Callable[[str], None],
    *,
    tick: int = _TICK,
    desk: helper.Desk | None = None,
) -> Summary:
    """Record what the browser does until the person ends the run.

    `page` is the browser's first tab, and its whole browser is listened to.
    `keys` gives the lines the person types and `say` shows them a line.
    The run ends when the person says so, when the browser's last window
    closes, or on Ctrl+C; what was recorded until then is in `book`. A helper
    may work the app if there is a `desk` to take its requests.
    """
    run = _Run(
        chosen, steps, layout, indexes, book, keys, say, tick, page=page, desk=desk
    )
    return run.go()


def record_seated(
    engine: Browser,
    seating: Seating,
    chosen: Sequence[Site],
    steps: Sequence[Step],
    layout: Layout,
    indexes: Mapping[str, Index],
    book: Logbook,
    keys: Keys,
    say: Callable[[str], None],
    *,
    modes: Sequence[str] = (),
    tick: int = _TICK,
    desk: helper.Desk | None = None,
) -> Summary:
    """Record like `record`, with each of the scenario's people at a seat of their own.

    `engine` is a browser nobody is signed in to (see `open_unsigned`), and
    `seating` says who sits where. The windows of a seat are opened when a
    step first needs them, signed in where the seat has an account, and put
    in front whenever the step in front is one of that seat's. At the end
    Runbot signs out wherever it signed in; that needs the browser, so on
    Ctrl+C it is still done if the browser was kept from hearing it.

    The sites start out in the modes named in `modes`, such as a language. A
    mode the person switches to in a window is not switched back.
    """
    run = _Run(
        chosen,
        steps,
        layout,
        indexes,
        book,
        keys,
        say,
        tick,
        engine=engine,
        seating=seating,
        modes=modes,
        desk=desk,
    )
    return run.go()


def carry_out(
    engine: Browser,
    seating: Seating,
    chosen: Sequence[Site],
    steps: Sequence[Step],
    layout: Layout,
    indexes: Mapping[str, Index],
    book: Logbook,
    tasks: Mapping[tuple[str, str], Task],
    say: Callable[[str], None],
    *,
    modes: Sequence[str] = (),
    tick: int = _TICK,
) -> Summary:
    """Go through the steps as their procedures say, with nobody there.

    It is recorded like `record_seated`, and ends after the last step. A case
    is broken off at the first step that does not pass. At the end Runbot
    signs out wherever it signed in, also after Ctrl+C.
    """
    run = _Run(
        chosen,
        steps,
        layout,
        indexes,
        book,
        _Nobody(),
        say,
        tick,
        engine=engine,
        seating=seating,
        modes=modes,
        tasks=tasks,
    )
    return run.go()


class _Nobody:
    """The keyboard of a run nobody sits at."""

    def line(self) -> str | None:
        return None


class _LeftOutError(RunbotError):
    """A step is not to be done this time, though nothing is wrong with the app."""


@dataclass
class _Stay:
    """One spell at a step: from when it came in front until the next one did."""

    since: float
    place: Place
    # None after the last step, when what happens belongs to no step.
    step: Step | None
    requests: int = 0
    failed: int = 0
    messages: int = 0
    # How each message stood against what the step expects.
    verdicts: list[str] = field(default_factory=list)
    # The codes each message on screen could be.
    told: list[tuple[str, ...]] = field(default_factory=list)
    # The codes the messages on screen could be, and the codes answers named.
    on_screen: list[str] = field(default_factory=list)
    answered: list[str] = field(default_factory=list)
    # How many rows the answers listed, as the record has it.
    lists: list[str] = field(default_factory=list)
    # Whether a helper has read a screen, for a verdict of its to rest on.
    read_out: bool = False
    pictures: list[str] = field(default_factory=list)
    # Switched on by the person, for a step whose screens must not be kept.
    no_pictures: bool = False
    # Requests that went outside the sites: how many by host and outcome.
    outside: Counter[tuple[str, str]] = field(default_factory=Counter)
    # The seats something happened at, and those of them a person was told
    # they were working at when the step is another seat's.
    busy: list[str] = field(default_factory=list)
    elsewhere: set[str] = field(default_factory=set)


@dataclass
class _Asked:
    """A window the site opened through the browser, waiting for its answer."""

    at: float
    kind: str
    text: str
    # How often its closing was looked at before the answer had come in.
    looks: int = 0


@dataclass(eq=False)
class _Sitting:
    """The windows that share one sign-in: a browser's own, or those of a seat."""

    context: BrowserContext
    # None for the windows of a browser with a profile, which has the one sign-in.
    seat: Seat | None = None
    # How many windows there have been, to number the next one by.
    windows: int = 0
    # The window a person had a hand on last, or the newest.
    last: Page | None = None
    # The sites Runbot has tried to sign in to here, and those it is signed
    # in to and has to sign out of at the end.
    tried: set[str] = field(default_factory=set)
    signed_in: list[Site] = field(default_factory=list)
    # Set while Runbot itself signs in here: nothing of that is kept, also not
    # what the page tells of it a moment late.
    quiet: bool = False
    quiet_until: float = 0.0

    @property
    def name(self) -> str:
        return self.seat.name if self.seat else ""


class _Run:
    def __init__(
        self,
        chosen: Sequence[Site],
        steps: Sequence[Step],
        layout: Layout,
        indexes: Mapping[str, Index],
        book: Logbook,
        keys: Keys,
        say: Callable[[str], None],
        tick: int,
        *,
        page: Page | None = None,
        engine: Browser | None = None,
        seating: Seating | None = None,
        modes: Sequence[str] = (),
        desk: helper.Desk | None = None,
        tasks: Mapping[tuple[str, str], Task] | None = None,
    ) -> None:
        self._page = page
        self._desk = desk
        # What to do for each step, when Runbot goes through them by itself.
        self._tasks = tasks
        # Values that are told by a name only, in what is said and in reasons.
        self._values = dict(desk.values) if desk else {}
        # The cases broken off, and why.
        self._stopped: dict[str, str] = {}
        # Accounts a wrong password was typed for, and where.
        self._refused: dict[str, tuple[_Sitting, Site]] = {}
        self._modes = tuple(modes)
        self._engine = engine
        # None when everything happens in the one browser with its profile.
        self._seating = seating
        # The sets of windows there are, by the name of their seat. The
        # windows of a browser with a profile are one set, without a name.
        self._sittings: dict[str, _Sitting] = {}
        self._by_context: dict[BrowserContext, _Sitting] = {}
        # The seat whose windows are taken to be in front of the person.
        self._front: _Sitting | None = None
        if page is not None:
            self._anchor: BrowserContext = page.context
            self._sittings[""] = self._by_context[page.context] = _Sitting(page.context)
        else:
            assert engine is not None
            # Windows that never open: they are there to be waited on, which
            # no browser can be, and are gone the moment the browser is.
            self._anchor = engine.new_context()
        self._legend = marks.SEATED_LEGEND if seating else marks.LEGEND
        self._help = marks.SEATED_HELP if seating else marks.HELP
        self._sites = list(chosen)
        self._layout = layout
        self._indexes = indexes
        self._book = book
        self._keys = keys
        self._say = say
        self._tick = tick
        self._walk = marks.Walk(steps)
        self._edition = steps[0].edition if steps else ""
        self._stays: list[_Stay] = []
        self._windows: dict[Page, int] = {}
        self._sessions: list[CDPSession] = []
        # Requests on their way, and when each was first heard of.
        self._flying: dict[Request, float] = {}
        # What the browser told that the main loop has yet to deal with.
        self._heard: deque[tuple[str, float, Page, str]] = deque()
        # Windows of the site's own that are open, and how each was answered.
        self._asking: dict[Page, _Asked] = {}
        self._answers: dict[Page, bool] = {}
        self._gone = False
        self._interrupted = False
        # How often Ctrl+C was pressed.
        self._interrupts = 0
        # Requests made while Runbot itself signed in, to be passed over.
        self._passed_over: set[Request] = set()
        # What is put into the browser, to be taken back out of it afterwards.
        self._put_in: list[Callable[[], object]] = []
        self._unheard = contextlib.ExitStack()
        self._script = ""
        self._told_held: set[str] = set()
        self._summary = Summary()

    def go(self) -> Summary:
        from playwright.sync_api import Error as BrowserError

        # Ctrl+C is noted and the run is ended at its next look, in order.
        # Left to break in wherever it falls, it could cut a row short, and
        # at a terminal it would come second anyway: there it takes the
        # browser away first, which by itself looks like a window being closed.
        try:
            before = signal.signal(signal.SIGINT, self._on_interrupt)
        except ValueError:
            # Not the main thread, which no Ctrl+C reaches anyway.
            before = None
        asked_to_end = False
        try:
            with self._listening():
                self._start()
                while not self._over():
                    self._pump()
                    self._settle()
                    if self._tasks is not None:
                        step = self._walk.step
                        if step is None:
                            asked_to_end = True
                            break
                        self._carry_out(step)
                        continue
                    line = self._keys.line()
                    if line is not None and not self._obey(line):
                        asked_to_end = True
                        break
                    self._serve()
        except KeyboardInterrupt:
            self._interrupted = True
        except EOFError:
            # The keyboard is gone, and with it the person.
            pass
        except BrowserError:
            # A browser that closes can fail a call that was under way. It is
            # asked once more, so as not to take another failure for that.
            self._pump()
            if not self._gone:
                raise
        finally:
            try:
                self._leave()
            finally:
                self._finish()
                if not asked_to_end and not self._interrupted:
                    # The browser or the keyboard went away. If Ctrl+C took
                    # it, the word of that is a moment behind.
                    time.sleep(_LAG)
                self._summary.interrupted = self._interrupted
                if before is not None:
                    signal.signal(signal.SIGINT, before)
        return self._summary

    def _on_interrupt(self, signum: int, frame: object) -> None:
        self._interrupted = True
        self._interrupts += 1

    @contextlib.contextmanager
    def _listening(self) -> Iterator[None]:
        """Hear the whole browser for the length of the block."""
        from playwright.sync_api import Error as BrowserError

        watched = [
            {"url": site.url, "messages": list(site.record.messages)}
            for site in self._sites
            if site.record
        ]
        self._script = _WATCH.replace(
            "__SITES__", json.dumps(watched, ensure_ascii=False)
        ).replace("__USE__", "true" if self._seating else "false")
        with self._unheard as unheard:
            for sitting in self._sittings.values():
                self._hear(sitting)
            self._anchor.on("close", self._on_gone)
            unheard.callback(self._anchor.remove_listener, "close", self._on_gone)
            try:
                yield
            finally:
                # A page held up by a window nobody has answered answers
                # nothing else either, and waiting on it would never end. What
                # was put into the browser is left there then: whoever ends a
                # run like that is about to close the browser.
                if not self._asking:
                    for take_out in (
                        *(session.detach for session in self._sessions),
                        *self._put_in,
                    ):
                        # A browser that is gone has nothing left to take back.
                        with contextlib.suppress(BrowserError):
                            take_out()

    def _hear(self, sitting: _Sitting) -> None:
        """Hear what happens in a set of windows, until the run stops listening."""
        context = sitting.context
        asked = partial(self._on_request, sitting)
        opened = partial(self._adopt, sitting)
        asking = partial(self._on_opened, sitting)
        answered = partial(self._on_closed, sitting)
        unheard = self._unheard
        context.on("request", asked)
        unheard.callback(context.remove_listener, "request", asked)
        context.on("requestfinished", self._on_finished)
        unheard.callback(context.remove_listener, "requestfinished", self._on_finished)
        context.on("requestfailed", self._on_failed)
        unheard.callback(context.remove_listener, "requestfailed", self._on_failed)
        context.on("page", opened)
        unheard.callback(context.remove_listener, "page", opened)
        # With a listener, a window the site opens stays up for the person.
        context.on("dialog", asking)
        unheard.callback(context.remove_listener, "dialog", asking)
        context.on("dialogclosed", answered)
        unheard.callback(context.remove_listener, "dialogclosed", answered)
        self._put_in.append(context.expose_binding(_TELL, self._on_told).close)
        self._put_in.append(context.add_init_script(self._script).close)

    def _start(self) -> None:
        if self._seating is not None:
            self._start_seated(self._seating)
            return
        page = self._page
        assert page is not None
        for sitting in self._sittings.values():
            for open_page in sitting.context.pages:
                self._adopt(sitting, open_page)
        self._check(page)
        # The first step is in front from the start: opening the site is
        # already something that happens during it.
        self._begin()
        first = self._sites[0]
        page.goto(first.address(first.start))
        self._greet(
            "브라우저 창에서 직접 조작하고, 단계를 마칠 때마다 여기에 판정을 "
            "입력하세요. Runbot은 화면을 누르지 않습니다."
        )
        self._show()

    def _start_seated(self, seating: Seating) -> None:
        step = self._walk.step
        if step is None:
            raise RunbotError("기록할 단계가 없습니다.")
        seat = seating.of(step)
        sitting = self._take(seat)
        page = sitting.context.new_page()
        self._adopt(sitting, page)
        self._check(page)
        self._begin()
        if self._tasks is not None:
            self._names_of(seating)
        self._greet(
            "절차대로 조작하고 판정합니다. 멈추려면 Ctrl+C를 누르세요."
            if self._tasks is not None
            else "브라우저 창에서 직접 조작하고, 단계를 마칠 때마다 여기에 판정을 "
            "입력하세요. Runbot은 등록된 계정의 로그인과 로그아웃 말고는 화면을 "
            "누르지 않습니다."
        )
        seats = seating.among(self._walk.steps)
        signing = [
            f"{one.name}({', '.join(one.accounts.values())})"
            for one in seats
            if one.accounts
        ]
        by_hand = [one.name for one in seats if not one.accounts]
        self._say(
            "수행하는 사람마다 로그인이 따로인 창을 엽니다. 사람이 바뀌면 "
            "그 사람의 창을 앞으로 가져옵니다."
        )
        if signing:
            self._say(f"Runbot이 로그인하는 창(계정): {', '.join(signing)}")
        if by_hand:
            self._say(f"직접 로그인하는 창: {', '.join(by_hand)}")
        for notice in seating.notices:
            self._say(notice)
        self._say(f"'{seat.name}' 창을 엽니다.")
        # If the first site cannot be opened at all, the run ends here.
        self._enter(sitting, page)
        self._raise()
        self._front = sitting
        self._show()

    def _check(self, page: Page) -> None:
        """Raise if the settings name a place on a page that cannot be looked for."""
        from playwright.sync_api import Error as BrowserError

        places = sorted(
            {
                selector
                for site in self._sites
                if site.record
                for selector in site.record.messages
            }
        )
        unfit: list[str] = page.evaluate(_NOT_CSS, places)
        if unfit:
            raise RunbotError(
                f"메시지 자리의 선택자가 CSS가 아닙니다: {', '.join(unfit)}. "
                "사이트 설정의 record.messages에는 CSS 선택자만 적을 수 있습니다."
            )
        for site in self._sites:
            for selector in site.record.no_photo_showing if site.record else ():
                # A selector that cannot be read would keep every screen out,
                # with no word of why.
                try:
                    page.locator(selector).count()
                except BrowserError as error:
                    raise RunbotError(
                        f"사이트 '{site.name}': record.no_photo_showing의 "
                        f"'{selector}'은 읽을 수 없는 선택자입니다."
                    ) from error

    def _greet(self, how: str) -> None:
        """Say where the record goes, and how the run is gone through."""
        already = self._book.steps.before
        self._say(
            f"기록을 {self._book.folder}에 적습니다."
            + (f" 이미 단계 {already}줄이 있어 이어서 적습니다." if already else "")
        )
        for site in self._sites:
            if site.name not in self._indexes:
                self._say(
                    f"사이트 '{site.name}': 메시지 파일을 읽지 않아 문구에서 "
                    "코드를 찾지 않습니다."
                )
        self._say(how)
        if self._desk is not None:
            worked = [site.name for site in self._sites if site.helper]
            self._say(
                "다만 세션이 허용 목록에 있는 것을 대신 조작할 수 있습니다"
                f"(사이트: {', '.join(worked)}). 로그인은 직접 하세요. "
                "세션이 한 일은 여기에 '세션:'으로 나옵니다."
            )

    def _over(self) -> bool:
        return (
            self._interrupted
            or self._gone
            or not any(sitting.context.pages for sitting in self._sittings.values())
        )

    def _pump(self) -> None:
        """Let the browser's events through for a tick.

        Waiting on the whole browser, not on a page: the tab the run began
        with may be closed while another goes on. What is waited on lasts
        as long as the browser, and every set of windows is heard meanwhile.
        """
        from playwright.sync_api import Error as BrowserError
        from playwright.sync_api import TimeoutError as Quiet

        try:
            self._anchor.wait_for_event("close", timeout=self._tick)
        except Quiet:
            return
        except BrowserError:
            pass
        self._gone = True

    def _settle(self) -> None:
        """Deal with what the browser told since the last look."""
        for _ in range(len(self._heard)):
            what, at, page, text = self._heard.popleft()
            if what == "told":
                self._message(at, page, ON_SCREEN, text)
            elif what == "used":
                self._used(at, page)
            elif what == "opened":
                self._say(f"{text}이 떴습니다. 브라우저 창에서 직접 답하세요.")
            elif page in self._asking:
                asked = self._asking[page]
                answered = self._answers.pop(page, None)
                if answered is None and asked.looks < 5:
                    # How it was answered comes by another way, a moment later.
                    asked.looks += 1
                    self._heard.append((what, at, page, text))
                    continue
                del self._asking[page]
                answer = {True: "확인", False: "취소", None: ""}[answered]
                self._message(asked.at, page, asked.kind, asked.text, answer)
        for table in self._book.tables:
            name = table.path.name
            if table.held and name not in self._told_held:
                self._told_held.add(name)
                self._say(
                    f"{name}을 다른 프로그램이 열어 두어 적지 못하고 있습니다. "
                    "닫으면 밀린 줄부터 이어서 적습니다."
                )
            elif not table.held:
                self._told_held.discard(name)

    def _finish(self) -> None:
        """Write what is left. From here on nothing more is asked of the browser."""
        for page, asked in list(self._asking.items()):
            self._message(asked.at, page, asked.kind, asked.text, "", closing=True)
        self._asking.clear()
        for stay in self._stays:
            self._outside_rows(stay)
        self._summary.notices += self._book.close()

    # What the browser tells. These run in the middle of other work, so each
    # one only notes what it heard, or files a row that stands by itself.

    def _on_gone(self, context: BrowserContext) -> None:
        self._gone = True

    def _adopt(self, sitting: _Sitting, page: Page) -> None:
        """Number a window, and ask to be told how its own windows are answered."""
        from playwright.sync_api import Error as BrowserError

        if page in self._windows:
            return
        sitting.windows += 1
        self._windows[page] = sitting.windows
        sitting.last = page
        try:
            session = sitting.context.new_cdp_session(page)
            session.send("Page.enable")
        except BrowserError:
            # Then the windows this page opens are recorded without their answer.
            return
        session.on(
            "Page.javascriptDialogClosed",
            lambda event: self._answers.__setitem__(page, bool(event.get("result"))),
        )
        self._sessions.append(session)

    def _on_told(self, source: Mapping[str, Any], payload: object) -> None:
        page = source.get("page")
        if page is None or not isinstance(payload, dict):
            return
        sitting = self._by_context.get(page.context)
        if sitting is None or sitting.quiet:
            return
        text, at = payload.get("text"), payload.get("at")
        if not isinstance(at, (int, float)) or at / 1000 < sitting.quiet_until:
            return
        if isinstance(text, str):
            self._heard.append(("told", at / 1000, page, text))
        elif payload.get("used") is True:
            self._heard.append(("used", at / 1000, page, ""))

    def _on_opened(self, sitting: _Sitting, dialog: Dialog) -> None:
        from playwright.sync_api import Error as BrowserError

        page = dialog.page
        if sitting.quiet:
            # Nobody is there to answer while Runbot signs in. It is closed
            # the way a browser closes it for every other command.
            with contextlib.suppress(BrowserError):
                dialog.dismiss()
            return
        if page is None:
            return
        kind = _WINDOWS.get(dialog.type, dialog.type)
        self._answers.pop(page, None)
        self._asking[page] = _Asked(time.time(), kind, dialog.message)
        self._heard.append(("opened", time.time(), page, kind))

    def _on_closed(self, sitting: _Sitting, dialog: Dialog) -> None:
        page = dialog.page
        if page is not None and not sitting.quiet:
            self._heard.append(("closed", time.time(), page, ""))

    def _on_request(self, sitting: _Sitting, request: Request) -> None:
        if sitting.quiet:
            self._passed_over.add(request)
            return
        site = self._site_of(request.url)
        if site and request.resource_type in _WORK and not _left_out(site, request.url):
            self._flying[request] = time.time()

    def _on_finished(self, request: Request) -> None:
        self._flying.pop(request, None)
        self._exchange(request, None)

    def _on_failed(self, request: Request) -> None:
        self._flying.pop(request, None)
        self._exchange(request, request.failure or "알 수 없는 까닭")

    def _exchange(self, request: Request, failure: str | None) -> None:
        """File a request that is over, with what came back for it."""
        if request in self._passed_over:
            self._passed_over.discard(request)
            return
        address = urlsplit(request.url)
        if address.scheme not in ("http", "https"):
            return
        timing = request.timing
        began = timing["startTime"] / 1000 if timing["startTime"] > 0 else time.time()
        stay = self._stay_at(began)
        response = request.existing_response
        # A request the page itself gave up, as when it moves to another screen.
        dropped = failure is not None and "ERR_ABORTED" in failure
        broken = failure is not None and not dropped
        if response is not None:
            # The server answered, even if the answer was not taken to its end.
            status = str(response.status)
        elif dropped:
            status = "취소됨"
        else:
            status = f"실패: {failure}" if failure else ""
        bad = broken or (response is not None and response.status >= 400)

        site = self._site_of(request.url)
        if site is None or site.record is None:
            # Outside the sites, only where it went and how it came out.
            if not dropped:
                stay.outside[address.netloc, status] += 1
            return
        if _left_out(site, request.url):
            return
        kind = request.resource_type
        if kind not in _WORK and not bad:
            return

        took = timing["responseEnd"]
        listed, codes, note = "", "", ""
        wanted = site.record.answers
        read = wanted is not None and wanted.search(address.path) is not None
        if response is not None and read:
            if failure:
                # Cut off on its way in, as when the page moves on at once.
                note = "본문 못 읽음"
            else:
                listed, named, note = self._answer(response, site)
                codes = " ".join(named)
                stay.answered += [code for code in named if code not in stay.answered]
        if broken and response is not None:
            note = f"{note}, 받다가 끊김".strip(", ")
        if listed:
            stay.lists.append(listed)
        stay.requests += 1
        stay.failed += bad
        self._summary.requests += 1
        self._summary.failed += bad
        page = self._page_of(request)
        self._book.requests.add(
            [
                *self._book.row(began, stay.place),
                self._window(page, stay),
                site.name,
                request.method,
                address.path,
                status,
                f"{took:.0f}" if took >= 0 else "",
                kind,
                ", ".join(traffic.asked(address.query)),
                ", ".join(
                    traffic.sent(
                        request.post_data_buffer,
                        request.headers.get("content-type", ""),
                    )
                ),
                listed,
                codes,
                note,
            ]
        )

    def _answer(self, response: Response, site: Site) -> tuple[str, list[str], str]:
        """Read an answer for the rows it lists and the message it names.

        Returns the lists, the codes, and a note when it could not be read.
        """
        from playwright.sync_api import Error as BrowserError

        assert site.record is not None
        size = response.headers.get("content-length", "")
        if size.isdecimal() and int(size) > _LARGE:
            return "", [], "본문이 커서 읽지 않음"
        try:
            body = response.body()
        except BrowserError:
            # A page that moves on takes the answers it had along with it.
            return "", [], "본문 못 읽음"
        data = traffic.answer(body)
        if data is None:
            return "", [], "JSON이 아님" if body.strip() else ""
        said = traffic.named(data, site.record.code_fields)
        codes: list[str] = []
        for text in said:
            codes += [code for code in self._codes_in(text, site) if code not in codes]
        note = "응답의 문구에서 코드를 못 찾음" if said and not codes else ""
        return "; ".join(traffic.lists(data)), codes, note

    # What the main loop does.

    def _obey(self, line: str) -> bool:
        """Do what a typed line asks, and say whether the run goes on."""
        mark = marks.read(line)
        if mark.kind is Kind.QUIT:
            if not mark.words:
                return False
            # Ending cannot be taken back, and "q 3" is a slip for "g 3".
            self._say(
                f"'{line.strip()}': 끝내지 않았습니다. 끝내려면 q만 치고, "
                "다른 단계로 가려면 g를 쓰세요(예: g 3)."
            )
            return True
        if mark.kind is Kind.VERDICT:
            self._judge(mark.verdict, mark.words)
        elif mark.kind is Kind.NOTE:
            self._note(mark.words)
        elif mark.kind is Kind.PHOTO:
            taken = self._pictures(self._stay, "사진")
            self._say(f"사진: {', '.join(taken) if taken else '찍은 것이 없습니다.'}")
        elif mark.kind is Kind.NO_PHOTO:
            stay = self._stay
            stay.no_pictures = not stay.no_pictures
            self._say(
                "이 단계에서는 사진을 찍지 않고, 코드를 못 찾은 문구도 적지 않습니다."
                if stay.no_pictures
                else "이 단계의 사진을 다시 켰습니다."
            )
        elif mark.kind is Kind.BACK:
            self._back()
        elif mark.kind is Kind.GO:
            self._go_to(mark.words)
        elif mark.kind is Kind.WINDOW and self._seating is not None:
            self._to_window(self._seating, mark.words)
        elif mark.kind is Kind.HELP:
            self._say(self._help)
        elif mark.kind is Kind.LOOK:
            self._show()
        else:
            self._say(f"모르는 명령입니다. {self._legend}")
        return True

    def _judge(self, verdict: str, reason: str) -> str:
        """File a verdict on the step in front, and go on to the next one.

        Returns how the codes that came up stood against the expected ones.
        """
        stay = self._stay
        step = stay.step
        if step is None:
            self._say("판정할 단계가 없습니다. u나 g로 단계를 고르거나 q로 끝내세요.")
            return ""
        # A request the last press set off may still be on its way.
        until = time.time() + _SETTLE
        while time.time() < until and not self._over():
            floor = max(stay.since, time.time() - _RECENT)
            if not any(began >= floor for began in self._flying.values()):
                break
            self._pump()
        self._settle()

        taken = self._pictures(stay, "단계")
        expected = list(step.codes)
        seen = [*stay.on_screen, *stay.answered]
        missing = [code for code in expected if code not in seen]
        verdicts = list(stay.verdicts)
        if expected and stay.answered:
            # A code an answer names is that code and no other.
            verdicts.append(held(stay.answered, expected))
        if not expected or verdict == marks.SKIPPED:
            check = ""
        elif OTHER in verdicts:
            check = OTHER
        elif missing:
            check = NOT_SHOWN
        elif AMONG in verdicts:
            check = AMONG
        else:
            check = AS_EXPECTED
        self._book.steps.add(
            [
                *self._book.row(time.time(), stay.place),
                step.portal,
                verdict,
                reason,
                check,
                " ".join(expected),
                " ".join(stay.on_screen),
                " ".join(stay.answered),
                " ".join(missing) if check else "",
                str(stay.messages),
                str(stay.requests),
                str(stay.failed),
                "; ".join(stay.pictures),
                "; ".join(self._screens(stay)),
            ]
        )
        self._outside_rows(stay)
        self._summary.verdicts[verdict] += 1
        self._say(
            f"→ {verdict}: 요청 {stay.requests}건(실패 {stay.failed}건), "
            f"메시지 {stay.messages}건, 사진 {len(taken)}장."
        )
        if check and check != AS_EXPECTED:
            wanted, came = " ".join(expected), " ".join(seen) or "없음"
            self._say(f"   코드 대조: {check} (예상 {wanted}, 뜬 것 {came})")
        self._walk.judged()
        self._arrive()
        return check

    def _note(self, words: str) -> None:
        if not words:
            self._say("적을 말을 함께 입력하세요(예: m 두 번 눌러야 저장됨).")
            return
        self._jot(words)
        self._say("메모를 적었습니다.")

    def _jot(self, words: str) -> None:
        """File a note under the step in front."""
        stay = self._stay
        portal = stay.step.portal if stay.step else ""
        self._book.steps.add(
            [*self._book.row(time.time(), stay.place), portal, marks.NOTED, words]
        )

    def _back(self) -> None:
        step = self._walk.back()
        if step is None:
            self._say("되돌릴 판정이 없습니다.")
            return
        place = Place.of(step)
        self._book.steps.add(
            [*self._book.row(time.time(), place), step.portal, marks.TAKEN_BACK]
        )
        self._say("방금 판정을 거두고 그 단계로 되돌아왔습니다.")
        self._arrive()

    def _go_to(self, where: str) -> None:
        if not where:
            for case in self._walk.cases():
                self._say(case)
            self._say(
                "갈 자리를 함께 입력하세요(예: g 12, g <케이스 번호> <단계 번호>)."
            )
        elif self._walk.go(where):
            self._arrive()
        else:
            self._say(f"'{where}': 그런 자리가 없습니다. g 만 치면 목록을 보여 줍니다.")

    def _arrive(self) -> None:
        """Begin a spell at the step now in front, and show the step."""
        self._begin()
        self._turn()
        self._show()

    def _begin(self) -> None:
        if self._stays:
            self._outside_rows(self._stays[-1])
        step = self._walk.step
        place = Place.of(step) if step else Place(self._edition)
        self._stays.append(_Stay(time.time(), place, step))

    # What a helper asks for.

    def _serve(self) -> None:
        """Do what a helper asks, if it asks for something, and answer it."""
        from playwright.sync_api import Error as BrowserError

        asked = self._desk.asked() if self._desk else None
        if asked is None:
            return
        done, lines = False, ["기록이 끝났습니다."]
        try:
            lines = self._lend_hand(asked.words)
            done = True
        except RunbotError as error:
            lines = [str(error)]
            self._say(f"세션: 하지 못했습니다. {self._veiled(lines[0])}")
        except BrowserError:
            # Not in its own words, which can quote the page.
            lines = ["브라우저가 답하지 않아 하지 못했습니다."]
        finally:
            asked.answer(done, [self._veiled(line) for line in lines])

    def _veiled(self, text: str) -> str:
        return helper.veiled(text, self._values)

    def _lend_hand(self, words: Sequence[str]) -> list[str]:
        """Do one thing for a helper, and return what to tell it."""
        what, *rest = words or ("",)
        if helper.ASKED.get(what) != len(rest):
            raise RunbotError(f"모르는 요청입니다: {' '.join(words)}")
        if what == "look":
            return self._looked()
        self._say(f"세션: {self._veiled(' '.join(words))}")
        if what == "judge":
            return self._judge_for(*rest)
        return self._move(what, *rest)

    def _move(self, what: str, *rest: str) -> list[str]:
        """Do one thing on the screen, within what the settings allow."""
        page, site = self._in_hand()
        if what == "open":
            # What a step before left on it would be in the way of a procedure.
            helper.open_screen(page, site, rest[0], anew=self._tasks is not None)
            self._wait_out()
            if helper.signing_in(page, site):
                raise RunbotError(
                    "로그인 화면이 나왔습니다. 로그인은 사용자가 해야 합니다."
                )
            name, screen = helper.screen_of(page, site)
            return [f"화면 '{name}'을 열었습니다.", *_reach(screen)]
        _, screen = helper.screen_of(page, site)
        if what == "read":
            told = helper.read(page, screen)
            self._stay.read_out = True
            return told
        stay = self._stay
        before = stay.requests, stay.failed, stay.messages, len(stay.lists)
        if what == "fill":
            helper.fill(page, screen, rest[0], self._meant(rest[1]))
            done = f"칸 '{rest[0]}'을 채웠습니다."
        elif what == "press":
            helper.press(page, screen, rest[0])
            done = f"단추 '{rest[0]}'을 눌렀습니다."
        else:
            if not rest[0].isdecimal():
                raise RunbotError("줄은 번호로 적어야 합니다(예: 1).")
            helper.press_row(page, screen, int(rest[0]))
            done = f"{rest[0]}번 줄을 눌렀습니다."
        self._wait_out()
        # What was read before this is not what is on the screen now.
        stay.read_out = False
        requests, failed, shown_up, listed = before
        told = [
            f"{done} 요청 {stay.requests - requests}건"
            f"(실패 {stay.failed - failed}건), 메시지 {stay.messages - shown_up}건."
        ]
        told += [f"응답의 목록: {one}" for one in stay.lists[listed:]]
        if stay.messages > shown_up:
            told.append(self._codes_so_far(stay))
        return told

    def _in_hand(self) -> tuple[Page, Site]:
        """Return the window a helper may work now, and the site that is in it."""
        step = self._walk.step
        if step is None:
            raise RunbotError("마지막 단계까지 지났습니다. 조작할 단계가 없습니다.")
        name = self._seating.of(step).name if self._seating else ""
        sitting = self._sittings.get(name)
        pages = sitting.context.pages if sitting else []
        if sitting is None or not pages:
            raise RunbotError(
                "지금 단계의 창이 닫혀 있습니다. 사용자가 터미널에서 w를 쳐야 합니다."
            )
        page = sitting.last if sitting.last in pages else pages[-1]
        assert page is not None
        if any(one in self._asking for one in pages):
            raise RunbotError(
                "사이트의 확인 창이 떠 있습니다. 사용자가 직접 답해야 합니다."
            )
        site = self._site_of(page.url)
        if site is None or not site.helper:
            raise RunbotError(
                "지금 창에 열린 것은 세션이 조작해도 되는 사이트가 아닙니다."
            )
        if helper.signing_in(page, site):
            raise RunbotError("로그인 화면입니다. 로그인은 사용자가 해야 합니다.")
        return page, site

    def _meant(self, given: str) -> str:
        """Return the value a helper means, which may be one it does not know."""
        if not given.startswith(helper.ALIAS):
            return given
        alias = given.removeprefix(helper.ALIAS)
        if alias not in self._values:
            raise RunbotError(
                f"별명 '{alias}'이 {helper.values_file().name}에 없습니다. "
                f"있는 별명: {', '.join(self._values) or '없음'}"
            )
        return self._values[alias]

    def _judge_for(
        self, case: str, number: str, verdict: str, ground: str
    ) -> list[str]:
        """File a helper's verdict, if it is on the step that is in front."""
        step = self._walk.step
        if step is None or (step.case_id, step.step) != (case, number):
            # The person may have gone on in the meantime.
            raise RunbotError("지금 단계가 아닙니다. look으로 다시 확인하세요.")
        mark = marks.read(verdict)
        if mark.kind is not Kind.VERDICT or mark.words:
            raise RunbotError(f"판정은 {', '.join(marks.VERDICTS)} 가운데 하나입니다.")
        if not ground.strip():
            raise RunbotError("판정의 근거를 함께 적어야 합니다.")
        if mark.verdict == marks.PASSED and not self._stay.read_out:
            raise RunbotError(
                "마지막으로 조작한 뒤에 화면을 읽지 않아 통과로 판정할 수 없습니다. "
                "read로 먼저 확인하세요."
            )
        reason = self._veiled(" ".join(ground.split()))
        check = self._judge(mark.verdict, f"{_BY_HELPER}{reason}")
        judged = f"{case} {number}단계를 '{mark.verdict}'로 적었습니다."
        return [f"{judged} 코드 대조: {check}." if check else judged, *self._looked()]

    def _looked(self) -> list[str]:
        """Tell a helper which step is in front, and what it can do there."""
        step = self._walk.step
        if step is None:
            return ["마지막 단계까지 지났습니다."]
        told = [
            f"단계: {step.case_id} {step.step} "
            f"({self._walk.at + 1}/{len(self._walk.steps)}번째)"
        ]
        for name, words in (
            ("수행", step.actor),
            ("화면", step.screen),
            ("할 일", step.description),
            ("예상 결과", step.expected),
        ):
            told.append(f"{name}: {words.first or words.second}")
        if step.codes:
            told.append(f"예상 코드: {' '.join(step.codes)}")
        stay = self._stay
        told.append(
            f"지금까지: 요청 {stay.requests}건(실패 {stay.failed}건), "
            f"메시지 {stay.messages}건"
        )
        if stay.messages:
            told.append(self._codes_so_far(stay))
        try:
            page, site = self._in_hand()
        except RunbotError as error:
            return [*told, f"조작할 수 없음: {error}"]
        told.append(f"열 수 있는 화면: {', '.join(site.screens) or '없음'}")
        try:
            name, screen = helper.screen_of(page, site)
        except RunbotError:
            told.append("열린 화면: 허용 목록에 없는 화면")
        else:
            told += [f"열린 화면: {name}", *_reach(screen)]
        if self._values:
            told.append(f"쓸 수 있는 별명: {', '.join(self._values)}")
        return told

    def _codes_so_far(self, stay: _Stay) -> str:
        unknown = stay.verdicts.count(NO_CODE)
        return f"이 단계에서 뜬 메시지의 코드: {' '.join(stay.on_screen) or '없음'}" + (
            f" (코드를 못 찾은 문구 {unknown}건)" if unknown else ""
        )

    def _wait_out(self) -> None:
        """Let what a helper set off come to its end, as far as it does so soon."""
        until = time.time() + _ANSWERED
        calm = time.time() + _CALM
        while time.time() < until and not self._over():
            self._pump()
            self._settle()
            if self._flying:
                calm = time.time() + _CALM
            elif time.time() >= calm:
                break

    # Going through the steps with nobody there.

    def _names_of(self, seating: Seating) -> None:
        """Let a procedure name the user ID of somebody by who they are."""
        for seat in seating.among(self._walk.steps):
            for site in self._sites:
                if site.name in seat.accounts:
                    who = accounts.credentials(seat.accounts[site.name]).user_id
                    for name in (seat.name, *seat.actors):
                        self._values.setdefault(name, who)

    def _carry_out(self, step: Step) -> None:
        """Do the step in front the way its procedure says, and judge it."""
        from playwright.sync_api import Error as BrowserError

        assert self._tasks is not None
        case = step.case_id
        task = self._tasks.get((case, step.step))
        if case in self._stopped:
            self._leave_out(self._stopped[case])
            return
        if task is None:
            self._stopped[case] = f"{step.step}단계의 절차가 없음"
            self._leave_out(self._stopped[case])
            return
        if task.skip:
            self._leave_out(task.skip)
            return
        verdict, found = marks.BLOCKED, ""
        try:
            seen = self._done(step, task)
        except _LeftOutError as error:
            self._stopped[case] = f"{step.step}단계를 하지 않음"
            self._leave_out(str(error))
            return
        except signin.ContraryError as error:
            verdict, found = marks.FAILED, str(error)
        except RunbotError as error:
            found = str(error)
        except BrowserError:
            found = "브라우저가 답하지 않아 하지 못함"
        else:
            verdict = marks.FAILED if seen.missed else marks.PASSED
            found = "; ".join([*(f"다름 - {one}" for one in seen.missed), *seen.met])
        self._pump()
        if self._over():
            # Broken off halfway: that says nothing of the app.
            return
        if verdict != marks.PASSED:
            self._stopped[case] = f"{step.step}단계가 '{verdict}'이라 하지 않음"
        self._judge(verdict, f"{_BY_ITSELF}{self._veiled(found)}")

    def _leave_out(self, why: str) -> None:
        # Its screen is not what this step would have shown.
        self._stay.no_pictures = True
        self._judge(marks.SKIPPED, f"{_BY_ITSELF}{why}")

    def _done(self, step: Step, task: Task) -> Findings:
        """Do what a procedure says, and return what was seen after it."""
        site = procedure.site_of(step, self._sites)
        sitting = self._seated_at(step, site, task)
        pressed: Row | None = None
        confirmed: list[str] = []
        for what, *words in task.moves:
            if self._over():
                raise RunbotError("중간에 끝남")
            self._say(f"   조작: {' '.join((what, *words))}")
            if what in procedure.SIGNING:
                confirmed.append(self._sign(what, sitting, site))
            elif what == "photo":
                self._pictures(self._stay, "사진")
            elif what == "row":
                page, _ = self._in_hand()
                rows = helper.rows(page, helper.screen_of(page, site)[1])
                number = procedure.row_meant(rows, words[0])
                pressed = rows[number - 1] if number <= len(rows) else None
                self._move("row", str(number))
            else:
                self._move(what, *words)
        return procedure.Findings(tuple(confirmed)) + self._seen(
            step, task, sitting, site, pressed
        )

    def _seated_at(self, step: Step, site: Site, task: Task) -> _Sitting:
        """Return the windows a step is done in, open and signed in as it needs."""
        assert self._seating is not None
        seat = self._seating.of(step)
        if seat.name not in self._sittings or not self._pages_of(seat):
            self._face(seat)
        if not self._pages_of(seat):
            raise RunbotError(f"'{seat.name}' 창을 열지 못했습니다.")
        sitting = self._front = self._sittings[seat.name]
        page = self._page_in(sitting)
        if self._site_of(page.url) is not site:
            page.goto(site.address(site.start))
        if task.moves[0][0] not in procedure.SIGNING and site not in sitting.signed_in:
            self._sign_in(sitting, page, site, seat.accounts[site.name])
            if site not in sitting.signed_in:
                raise RunbotError(f"사이트 '{site.name}'에 로그인하지 못했습니다.")
        return sitting

    def _pages_of(self, seat: Seat) -> list[Page]:
        sitting = self._sittings.get(seat.name)
        return sitting.context.pages if sitting else []

    def _page_in(self, sitting: _Sitting) -> Page:
        pages = sitting.context.pages
        page = sitting.last if sitting.last in pages else pages[-1]
        assert page is not None
        return page

    def _sign(self, what: str, sitting: _Sitting, site: Site) -> str:
        """Sign in or out as a part of the test, which is recorded as such.

        Returns what the site was seen to do.
        """
        assert sitting.seat is not None
        alias = sitting.seat.accounts[site.name]
        page = self._page_in(sitting)
        if any(one in self._asking for one in sitting.context.pages):
            raise RunbotError("사이트의 확인 창이 떠 있어 더 하지 못했습니다.")
        if what == "sign_in":
            signin.sign_in(page, alias)
            if site not in sitting.signed_in:
                sitting.signed_in.append(site)
            confirmed = "로그인됨"
        elif what == "sign_out":
            signin.sign_out(page, site)
            if site in sitting.signed_in:
                sitting.signed_in.remove(site)
            confirmed = "로그아웃됨"
        else:
            if accounts.find(alias).refused:
                raise _LeftOutError(
                    "지난 실행의 틀린 로그인을 맞는 비밀번호로 되돌리지 못해, "
                    "계정이 잠기지 않도록 하지 않음"
                )
            self._refused[alias] = sitting, site
            signin.be_refused(page, alias)
            confirmed = "틀린 비밀번호가 거절됨"
        self._wait_out()
        return confirmed

    def _seen(
        self,
        step: Step,
        task: Task,
        sitting: _Sitting,
        site: Site,
        pressed: Row | None,
    ) -> Findings:
        """Hold what is on the screen now against what the step expects."""
        expected, stay = task.expected, self._stay
        found = procedure.hold_messages(stay.told, step.codes, expected)
        if expected.signed_in is not None:
            assert site.sign_in is not None
            inside = shown(self._page_in(sitting), site.sign_in.signed_in).count() > 0
            state = "로그인된 상태" if inside else "로그인되지 않은 상태"
            right = inside == expected.signed_in
            found += procedure.Findings(
                (state,) if right else (), () if right else (state,)
            )
        listed = (
            expected.rows is not None
            or expected.first_rows
            or expected.all_rows
            or expected.newer_than_start
        )
        if not listed and not expected.read and not expected.same_as_row:
            return found
        page, _ = self._in_hand()
        _, screen = helper.screen_of(page, site)
        if listed:
            found += procedure.hold_rows(
                helper.rows(page, screen),
                expected,
                started=datetime.fromtimestamp(self._stays[0].since, UTC),
                times=screen.grid.times if screen.grid else {},
            )
        if expected.read or expected.same_as_row:
            found += procedure.hold_places(
                helper.places(page, screen), expected, pressed
            )
        return found

    def _make_good(self) -> None:
        """Sign in rightly where a wrong password was typed, and out again.

        The refusals a site counts begin anew then, and the account does not
        come closer to being locked with every run.
        """
        from playwright.sync_api import Error as BrowserError

        for alias, (sitting, site) in self._refused.items():
            if not accounts.find(alias).refused:
                continue
            try:
                if self._gone:
                    raise RunbotError("브라우저가 먼저 닫혔습니다.")
                page = sitting.context.new_page()
                signin.sign_in(page, alias, timeout=_LEAVE_WAIT)
                signin.sign_out(page, site, timeout=_LEAVE_WAIT)
            except RunbotError, BrowserError:
                self._summary.notices.append(
                    f"계정 {alias}: 일부러 틀린 로그인을 맞는 비밀번호로 되돌리지 "
                    f"못했습니다. `runbot account check {alias}`으로 한 번 로그인해 "
                    "주세요. 그 전에는 틀린 로그인을 다시 하지 않습니다."
                )
                continue
            if site in sitting.signed_in:
                sitting.signed_in.remove(site)
            self._say(
                f"계정 {alias}: 맞는 비밀번호로 로그인해 실패 횟수를 되돌렸습니다."
            )

    def _show(self) -> None:
        step = self._walk.step
        if step is None:
            if self._tasks is None:
                self._say(
                    "마지막 단계까지 지났습니다. q로 끝내거나, u나 g로 다른 단계로 "
                    "가세요."
                )
            return
        layout = self._layout
        name = step.case_name.first or step.case_name.second
        told = [
            step.sheet,
            f"{step.case_id} {name}".strip(),
            f"{layout.step} {step.step}",
            step.actor.first or step.actor.second,
            step.screen.first or step.screen.second,
        ]
        self._say(
            f"── [{self._walk.at + 1}/{len(self._walk.steps)}] "
            + " · ".join(filter(None, told))
        )
        if self._seating is not None:
            self._say(f"   창: {self._seating.of(step).name}")
        for label, words in (
            (layout.description, step.description),
            (layout.expected, step.expected),
        ):
            text = words.first or words.second
            if text:
                self._say(f"   {label.first or label.second}: {text}")
        if step.codes:
            self._say(f"   예상 코드: {' '.join(step.codes)}")
        if self._tasks is None:
            self._say(f"   {self._legend}")

    def _message(
        self,
        at: float,
        page: Page,
        kind: str,
        text: str,
        answer: str = "",
        *,
        closing: bool = False,
    ) -> None:
        """File a message the app showed, by its code when it has one."""
        stay = self._stay_at(at)
        site = self._site_of(page.url)
        on_a_window = kind != ON_SCREEN
        # Before anything else: a notice may be on the screen for a moment only.
        picture = "" if on_a_window or closing else self._picture(page, stay, "메시지")
        codes, wording = self._told_by(text, site)
        expected = stay.step.codes if stay.step else ()
        verdict = held(codes, expected)
        if wording:
            # The wording as the files have it, with its places for values
            # open: what stood in them on the screen stays on the screen.
            words = wording.text
        elif site is None or stay.no_pictures or self._not_kept(page, site):
            # No code stands for it, and its screen is one whose words are
            # not to be kept.
            words = "(남기지 않음)"
        else:
            words = text[:_LONGEST]
        if picture:
            stay.pictures.append(picture)
        stay.messages += 1
        stay.told.append(tuple(codes))
        stay.verdicts.append(verdict)
        stay.on_screen += [code for code in codes if code not in stay.on_screen]
        self._summary.messages += 1
        self._summary.differing += verdict == OTHER
        self._book.messages.add(
            [
                *self._book.row(at, stay.place),
                self._window(page, stay),
                site.name if site else "",
                urlsplit(page.url).path if site else "",
                kind,
                verdict,
                " ".join(codes),
                words,
                " ".join(expected),
                answer,
                picture,
            ]
        )
        if closing:
            return
        heading = kind if not answer else f"{kind}({answer})"
        if wording:
            self._say(f"{heading}: 「{wording.text}」 {' '.join(codes)} - {verdict}")
        else:
            self._say(f"{heading}: 코드를 찾지 못한 문구입니다({len(text)}자).")

    def _told_by(
        self, text: str, site: Site | None
    ) -> tuple[tuple[str, ...], Wording | None]:
        """Return the codes a piece of text can be, and its likeliest wording."""
        index = self._indexes.get(site.name) if site else None
        if index is None:
            return (), None
        found = index.saying(text) or index.saying(text, nearly=True)
        codes = tuple(dict.fromkeys(wording.code for wording in found))
        return codes, (found[0] if found else None)

    def _codes_in(self, text: str, site: Site) -> tuple[str, ...]:
        """Return the codes a field of an answer names, spelled out or by wording."""
        shape = self._layout.message_code
        if shape is not None:
            spelled = dict.fromkeys(found.group() for found in shape.finditer(text))
            if spelled:
                return tuple(spelled)
        return self._told_by(text, site)[0]

    def _pictures(self, stay: _Stay, kind: str) -> list[str]:
        """Take a picture of every window that is open, and return their names.

        Where each of the scenario's people has windows of their own, only
        the windows the spell has to do with are taken.
        """
        taken = [
            picture
            for sitting in self._related(stay)
            for page in list(sitting.context.pages)
            if (picture := self._picture(page, stay, kind))
        ]
        stay.pictures += taken
        return [name for name in taken if not name.startswith("(")]

    def _picture(self, page: Page, stay: _Stay, kind: str) -> str:
        """Take a picture of a window if it may be taken.

        Returns the picture's file name, or in brackets why there is none.
        Nothing comes back for a window that is not on one of the sites.
        """
        from playwright.sync_api import Error as BrowserError

        if page.is_closed():
            return ""
        site = self._site_of(page.url)
        if site is None:
            # No telling what such a screen shows, or how it signs people in.
            return ""
        if stay.no_pictures:
            return "(사진 끔)"
        if page in self._asking:
            return "(창이 떠 있어 못 찍음)"
        if self._not_kept(page, site):
            return "(찍지 않는 화면)"
        try:
            # What a person types to sign in is on the screen while they type it.
            if site.sign_in and shown(page, site.sign_in.id).count():
                return "(로그인 화면)"
            window = self._windows.get(page, 1)
            sitting = self._by_context.get(page.context)
            told = [kind, sitting.name if sitting else "", f"창{window}"]
            target = self._book.picture(
                stay.place, "-".join(filter(None, told[: 2 if window == 1 else 3]))
            )
            page.screenshot(path=target, timeout=_PICTURE_WAIT)
        except BrowserError:
            return "(못 찍음)"
        self._summary.pictures += 1
        return target.name

    def _not_kept(self, page: Page, site: Site | None) -> bool:
        """Say whether the settings keep a window's screen out of the record.

        Such a screen is told by its address, or by something that shows on
        it. A window that cannot be looked at is taken to be showing it.
        """
        from playwright.sync_api import Error as BrowserError

        if site is None or site.record is None:
            return False
        settings = site.record
        if settings.no_photo and settings.no_photo.search(urlsplit(page.url).path):
            return True
        if not settings.no_photo_showing:
            return False
        if page in self._asking or page.is_closed():
            # Held up by a window of its own, or gone: it cannot be asked.
            return True
        try:
            return any(
                shown(page, selector).count() for selector in settings.no_photo_showing
            )
        except BrowserError:
            return True

    def _screens(self, stay: _Stay) -> list[str]:
        """Return where each open window is: its path, or its host if outside.

        Where each of the scenario's people has windows of their own, these
        are the windows the spell has to do with, each told by its seat.
        """
        screens: list[str] = []
        for sitting in self._related(stay):
            for page in sitting.context.pages:
                address = urlsplit(page.url)
                whose = f"{self._window(page)}: " if sitting.seat else ""
                if self._site_of(page.url):
                    screens.append(f"{whose}{address.path}")
                elif address.netloc:
                    screens.append(f"{whose}({address.netloc})")
        return screens

    def _outside_rows(self, stay: _Stay) -> None:
        """File the requests of a spell that went outside the sites, by host."""
        table = self._book.requests
        for (host, status), count in stay.outside.items():
            row = [*self._book.row(stay.since, stay.place), "", "", "", host, status]
            # Said in the table's last cell, where a row's notes go.
            row += [""] * (table.width - len(row) - 1)
            table.add([*row, f"사이트 밖 {count}건"])
        stay.outside.clear()

    @property
    def _stay(self) -> _Stay:
        return self._stays[-1]

    def _stay_at(self, when: float) -> _Stay:
        """Return the spell that was going on at a time: the latest begun by then."""
        for stay in reversed(self._stays):
            if stay.since <= when:
                return stay
        return self._stays[0]

    def _site_of(self, address: str) -> Site | None:
        return next((site for site in self._sites if site.holds(address)), None)

    def _page_of(self, request: Request) -> Page | None:
        from playwright.sync_api import Error as BrowserError

        try:
            return request.frame.page
        except BrowserError:
            # A request that belongs to no window, or to one that is gone.
            return None

    def _window(self, page: Page | None, stay: _Stay | None = None) -> str:
        """Return what tells a window from the others: its seat's name and its number.

        The windows of a browser with a profile are told by their number
        alone. A spell that is passed in is noted to have had to do with the
        window's seat.
        """
        number = self._windows.get(page) if page else None
        sitting = self._by_context.get(page.context) if page else None
        if number is None or sitting is None:
            return ""
        if stay is not None and sitting.name not in stay.busy:
            stay.busy.append(sitting.name)
        return f"{sitting.name} {number}".strip()

    # The seats of a run that gives each of the scenario's people their own.

    def _take(self, seat: Seat) -> _Sitting:
        """Return a seat's set of windows, made the first time it is asked for."""
        sitting = self._sittings.get(seat.name)
        if sitting is None:
            assert self._engine is not None
            sitting = _Sitting(self._engine.new_context(), seat)
            self._set_modes(sitting.context)
            self._sittings[seat.name] = self._by_context[sitting.context] = sitting
            self._hear(sitting)
        return sitting

    def _set_modes(self, context: BrowserContext) -> None:
        """Have the sites start out in the run's modes in windows yet to be opened."""
        for site in self._sites:
            address = urlsplit(site.url)
            top = address.path or "/"
            stored: dict[str, str] = {}
            for name in self._modes:
                mode = sites.mode_of(site, name)
                stored |= mode.local_storage
                for cookie, value in mode.cookies.items():
                    context.add_cookies(
                        [
                            {
                                "name": cookie,
                                "value": value,
                                "domain": address.hostname or "",
                                "path": top,
                            }
                        ]
                    )
            if stored:
                told = {
                    "origin": f"{address.scheme}://{address.netloc}",
                    "path": top,
                    "stored": stored,
                }
                context.add_init_script(
                    _SET_MODE.replace("__MODE__", json.dumps(told, ensure_ascii=False))
                )

    def _raise(self) -> None:
        """Put the browser's front window above the terminal, which keeps the keys."""
        if self._engine is not None and self._tasks is None:
            raise_front(self._engine)

    def _turn(self) -> None:
        """Put the windows of the step in front before the person, unless they are."""
        step = self._walk.step
        if self._seating is None or step is None or self._tasks is not None:
            return
        seat = self._seating.of(step)
        sitting = self._sittings.get(seat.name)
        if sitting is None or sitting is not self._front or not sitting.context.pages:
            self._face(seat)

    def _to_window(self, seating: Seating, name: str) -> None:
        """Put in front the windows a person asks for, or those of the step."""
        step = self._walk.step
        if name:
            seat = seating.named(name)
            if seat is None:
                opened = ", ".join(self._sittings) or "없음"
                self._say(f"'{name}': 그런 창도 사람도 없습니다. 열어 둔 창: {opened}")
                return
        elif step is not None:
            seat = seating.of(step)
        else:
            self._say("지금은 단계가 없습니다. 창 이름을 함께 입력하세요(예: w 접수).")
            return
        self._face(seat)

    def _face(self, seat: Seat) -> None:
        """Put a seat's windows in front of the person, opening one if none is open."""
        from playwright.sync_api import Error as BrowserError

        sitting = self._take(seat)
        try:
            pages = sitting.context.pages
            if pages:
                # Asked of the browser, not of the page: it comes back at
                # once even from a page that a window of its own holds up.
                (sitting.last if sitting.last in pages else pages[-1]).bring_to_front()
                self._say(f"'{seat.name}' 창을 앞으로 가져왔습니다.")
            else:
                self._say(f"'{seat.name}' 창을 엽니다.")
                page = sitting.context.new_page()
                self._adopt(sitting, page)
                try:
                    self._enter(sitting, page)
                except BrowserError:
                    # A site that did not answer. Nothing is left open of a
                    # seat not taken, so that asking for it tries again.
                    for opened in sitting.context.pages:
                        opened.close()
                    raise
            self._raise()
        except BrowserError as error:
            self._say(
                f"'{seat.name}' 창을 열지 못했습니다: {str(error).splitlines()[0]} "
                f"다시 열려면 'w {seat.name}'라고 입력하세요."
            )
            return
        self._front = sitting

    def _enter(self, sitting: _Sitting, page: Page) -> None:
        """Take a seat's new window to where its work starts.

        That is the start of each site the seat has an account for, a window
        each, signed in the first time. A seat without an account is taken
        to the start of the site its work is on, for a person to sign in.
        """
        assert sitting.seat is not None
        signing = [site for site in self._sites if site.name in sitting.seat.accounts]
        if not signing or self._tasks is not None:
            first = self._first_site(sitting.seat)
            page.goto(first.address(first.start))
            return
        for at, site in enumerate(signing):
            here = page if at == 0 else sitting.context.new_page()
            self._adopt(sitting, here)
            if site.name in sitting.tried:
                here.goto(site.address(site.start))
            else:
                self._sign_in(sitting, here, site, sitting.seat.accounts[site.name])
        if len(signing) > 1:
            # The first site's in front, as in a run without seats.
            page.bring_to_front()
            sitting.last = page

    def _first_site(self, seat: Seat) -> Site:
        """Return the site a seat's windows open at for a person to sign in.

        It is the one the settings name for the seat, or else the one of the
        portal the seat's next step is done on: the step in front, one after
        it, or, for a seat whose steps are all behind, one before it. The
        run's first site is left for when neither says.
        """
        assert self._seating is not None
        for site in self._sites:
            if site.name == seat.start_site:
                return site
        steps, at = self._walk.steps, self._walk.at
        for step in (*steps[at:], *steps[:at]):
            if not step.portal or self._seating.of(step).name != seat.name:
                continue
            for site in self._sites:
                if site.portal.casefold() == step.portal.casefold():
                    return site
        return self._sites[0]

    def _sign_in(self, sitting: _Sitting, page: Page, site: Site, alias: str) -> None:
        """Sign a seat's account in, once, and keep nothing of it but a note.

        If the site does not take the account, the window is left where it
        is for a person to sign in.
        """
        where = f"'{sitting.name}' 창"
        refused = ""
        sitting.quiet = True
        try:
            signin.sign_in(page, alias)
        except RunbotError as error:
            refused = str(error)
        finally:
            sitting.quiet = False
            sitting.quiet_until = time.time()
        # Not after a site that did not answer at all: that is tried again.
        # An account whose password had been sent by then is stopped by the
        # sign-in itself, whoever asks for it next.
        sitting.tried.add(site.name)
        if not refused:
            sitting.signed_in.append(site)
            self._jot(
                f"{where}: Runbot이 사이트 '{site.name}'에 로그인했습니다"
                f"(계정 {alias})."
            )
            self._say(f"{where}: '{site.name}'에 로그인했습니다(계정 {alias}).")
            return
        # Why not is for the person to read now. It can quote what the site
        # said, so the record keeps only that it did not work.
        self._jot(
            f"{where}: Runbot이 사이트 '{site.name}'에 로그인하지 못했습니다"
            f"(계정 {alias})."
        )
        self._say(f"{where}: {refused} 이 창에서 직접 로그인하세요.")
        if page.url == "about:blank":
            page.goto(site.address(site.start))

    def _leave(self) -> None:
        """Sign out wherever Runbot signed in, while there is a browser to do it in.

        The run has stopped listening by now, so nothing of this is heard.
        """
        self._make_good()
        waiting = [
            (sitting, site)
            for sitting in self._sittings.values()
            for site in sitting.signed_in
        ]
        if not waiting:
            return
        if self._gone:
            self._summary.notices.append(
                "브라우저가 먼저 닫혀 로그아웃하지 못했습니다: "
                + ", ".join(f"{sitting.name}({site.name})" for sitting, site in waiting)
            )
            return
        self._say("Runbot이 로그인한 창을 로그아웃합니다.")
        pressed = self._interrupts
        for at, (sitting, site) in enumerate(waiting):
            if self._interrupts > pressed:
                self._summary.notices.append(
                    "Ctrl+C를 한 번 더 눌러 남은 로그아웃을 건너뛰었습니다. "
                    "로그인된 채로 남은 창: "
                    + ", ".join(
                        f"{one.name}({left.name})" for one, left in waiting[at:]
                    )
                )
                return
            self._sign_out(sitting, site)

    def _sign_out(self, sitting: _Sitting, site: Site) -> None:
        from playwright.sync_api import Error as BrowserError

        where = f"'{sitting.name}' 창"
        try:
            if any(page in self._asking for page in sitting.context.pages):
                # A window nobody answered can hold up more than its own
                # page, and a call held up like that never comes back.
                self._summary.notices.append(
                    f"{where}: 답하지 않은 창이 떠 있어 '{site.name}'에서 "
                    "로그아웃하지 않았습니다."
                )
                return
            page = self._way_out(sitting, site)
            if page is None:
                # Not said to be signed out: nobody saw it happen.
                self._jot(
                    f"{where}: 사이트 '{site.name}'에 로그인된 표시가 없어 Runbot이 "
                    "로그아웃하지 않았습니다."
                )
                self._summary.notices.append(
                    f"{where}: '{site.name}'에 로그인된 표시가 없어 로그아웃하지 "
                    "않았습니다. 이미 로그아웃했거나 접속이 끊긴 창이면 그대로 두고, "
                    "아니면 그 계정의 접속이 서버에 남아 있을 수 있습니다."
                )
                return
            signin.sign_out(page, site, timeout=_LEAVE_WAIT)
        except RunbotError, BrowserError:
            self._jot(f"{where}: 사이트 '{site.name}'에서 로그아웃하지 못했습니다.")
            self._summary.notices.append(
                f"{where}: '{site.name}'에서 로그아웃을 확인하지 못했습니다. "
                "그 계정의 접속이 서버에 남아 있을 수 있습니다."
            )
            return
        sitting.signed_in.remove(site)
        self._jot(f"{where}: Runbot이 사이트 '{site.name}'에서 로그아웃했습니다.")

    def _way_out(self, sitting: _Sitting, site: Site) -> Page | None:
        """Return a window that shows a seat to be signed in to a site, if any does.

        A window of its own is opened for it first: whatever the person left
        on theirs, a form half filled in or a notice over the page, is not in
        the way there. But a site's start can be a sign-in screen that is
        drawn for whoever comes, signed in or not. The person's own windows
        are looked at then.
        """
        form = site.sign_in
        assert form is not None
        wait = _LEAVE_WAIT * 1000
        fresh = sitting.context.new_page()
        fresh.set_default_timeout(wait)
        fresh.set_default_navigation_timeout(wait)
        fresh.goto(site.address(site.start))
        inside = shown(fresh, form.signed_in)
        inside.or_(shown(fresh, form.id)).first.wait_for(timeout=wait)
        for page in [fresh, *sitting.context.pages]:
            if site.holds(page.url) and shown(page, form.signed_in).count():
                return page
        return None

    def _used(self, at: float, page: Page) -> None:
        """Note that a person put a hand to a window, and say so if it is another's."""
        sitting = self._by_context.get(page.context)
        if sitting is None or self._seating is None:
            return
        sitting.last = page
        self._front = sitting
        stay = self._stay_at(at)
        if sitting.name not in stay.busy:
            stay.busy.append(sitting.name)
        if stay.step is None or stay is not self._stay:
            return
        mine = self._seating.of(stay.step).name
        if sitting.name not in (mine, *stay.elsewhere):
            stay.elsewhere.add(sitting.name)
            self._say(
                f"'{sitting.name}' 창에서 조작하고 있습니다. 지금 단계는 '{mine}' 창의 "
                "단계입니다(w를 치면 그 창을 앞으로 가져옵니다). 기록에는 일이 난 "
                "창을 그대로 적습니다."
            )

    def _related(self, stay: _Stay) -> list[_Sitting]:
        """Return the sets of windows a spell has to do with.

        In a browser with a profile that is all of them. Where each of the
        scenario's people has windows of their own, it is the seat of the
        step and the seats something happened at during the spell.
        """
        if self._seating is None:
            return list(self._sittings.values())
        names = list(stay.busy)
        if stay.step is not None:
            names.insert(0, self._seating.of(stay.step).name)
        elif self._front is not None:
            names.insert(0, self._front.name)
        return [
            self._sittings[name]
            for name in dict.fromkeys(names)
            if name in self._sittings
        ]


def _reach(screen: Screen) -> list[str]:
    """Say what there is on a screen for a helper to work."""
    told = [
        f"누를 단추: {', '.join(screen.press) or '없음'}",
        f"채울 칸: {', '.join(screen.fill) or '없음'}",
    ]
    if screen.grid and screen.grid.press_rows:
        told.append("목록의 줄을 누를 수 있음")
    return told


def _left_out(site: Site, address: str) -> bool:
    """Say whether nothing at all is to be kept of a request."""
    settings = site.record
    if settings is None or settings.leave_out is None:
        return False
    return settings.leave_out.search(urlsplit(address).path) is not None
