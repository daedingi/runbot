"""Sweeping the screens of a site for what a person would otherwise hunt for.

Each screen is opened in turn and looked at as it first comes up: text that
is a label key nobody translated, and text too close in colour to what is
behind it. A screen that did not come up properly is reported as such and is
not checked, so an empty result always means the screen was really looked at.
"""

import contextlib
import json
import re
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

from runbot.browser import shown
from runbot.errors import RunbotError

if TYPE_CHECKING:
    from playwright.sync_api import Page, Response

    from runbot.sites import Mode, Site

HEADER = ["주소", "상태", "검사", "판정", "내용", "위치", "개수", "상세"]
CHECKS = ("labels", "contrast")
LABELS, CONTRAST = "라벨", "대비"
OPENED = "열림"
_UNOPENED, _ERROR_SCREEN, _MODE_OFF = "열리지 않음", "오류 화면", "모드 미적용"
_SIGNED_OUT, _SIGN_IN_FIRST, _NO_FRAME = (
    "로그인 풀림",
    "로그인 필요",
    "로그인 표시 없음",
)
# This many screens in a row that do not come up means something is wrong with
# the site or the account, not with the screens. A screen the site answers with
# an error screen of its own is left out of the count: an account is simply
# not allowed everywhere, and a long list has runs of such screens.
_GIVE_UP_AFTER = 5
# How long, in seconds, the part of a screen that shows who is signed in may
# take to follow the rest of it.
_FRAME_WAIT = 2.0
# Punctuation that can stand against a key without being part of it.
_AROUND = "()[]{}<>:;,.!?*\"'"

# Every piece of text a person can read on the page, with where it is and how
# often: [text, place, count]. Hidden text is left out.
_TEXTS = """() => {
    const skipped = new Set(["SCRIPT", "STYLE", "NOSCRIPT", "TEMPLATE", "OPTION"]);
    const found = new Map();
    const place = (element, part) => element.tagName.toLowerCase()
        + Array.from(element.classList).slice(0, 3).map(name => "." + name).join("")
        + part;
    const add = (text, element, part) => {
        const clean = text.replace(/\\s+/g, " ").trim();
        if (!clean || clean.length > 300) return;
        const where = place(element, part);
        const entry = found.get(clean + "\\n" + where) || [clean, where, 0];
        entry[2] += 1;
        found.set(clean + "\\n" + where, entry);
    };
    const seen = element =>
        element.checkVisibility({checkOpacity: true, checkVisibilityCSS: true});
    const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
    for (let node = walker.nextNode(); node; node = walker.nextNode()) {
        const element = node.parentElement;
        if (element && !skipped.has(element.tagName) && seen(element)) {
            add(node.nodeValue, element, "");
        }
    }
    for (const name of ["placeholder", "title", "aria-label"]) {
        for (const element of document.querySelectorAll("[" + name + "]")) {
            if (seen(element)) add(element.getAttribute(name), element, "@" + name);
        }
    }
    return Array.from(found.values());
}"""

# Text whose colour is too close to what is behind it, worst first, and text
# that sits on a picture and so cannot be measured:
# [[text, place, count, ink, back, ratio, needed, disabled], ...],
# [[text, place, count], ...]. The ratio and what is needed follow WCAG 2.
_CONTRAST = """() => {
    const skipped = new Set(["SCRIPT", "STYLE", "NOSCRIPT", "TEMPLATE", "OPTION"]);
    const canvas = document.createElement("canvas");
    canvas.width = canvas.height = 1;
    const pen = canvas.getContext("2d", {willReadFrequently: true});
    const colours = new Map();
    // Any colour the browser understands, as [red, green, blue, alpha].
    const colour = text => {
        if (!colours.has(text)) {
            const plain = /^rgba?\\(([\\d.]+), ([\\d.]+), ([\\d.]+)(?:, ([\\d.]+))?\\)$/
                .exec(text);
            if (plain) {
                colours.set(text, [1, 2, 3].map(index => Number(plain[index]))
                    .concat(plain[4] === undefined ? 1 : Number(plain[4])));
            } else {
                pen.clearRect(0, 0, 1, 1);
                pen.fillStyle = "rgba(0, 0, 0, 0)";
                pen.fillStyle = text;
                pen.fillRect(0, 0, 1, 1);
                const [red, green, blue, alpha] = pen.getImageData(0, 0, 1, 1).data;
                colours.set(text, [red, green, blue, alpha / 255]);
            }
        }
        return colours.get(text);
    };
    const over = (top, alpha, under) =>
        [0, 1, 2].map(index => top[index] * alpha + under[index] * (1 - alpha));
    const backs = new Map();
    // The solid colour behind an element: its nearest solid background, with
    // the see-through ones above it laid over. null when a picture is there.
    const behind = element => {
        if (!element) return [255, 255, 255];
        if (!backs.has(element)) {
            const style = getComputedStyle(element);
            const shade = colour(style.backgroundColor);
            const picture = style.backgroundImage;
            let back = null;
            if (shade[3] >= 1 && !picture.includes("gradient")) {
                // A picture over a solid colour is an icon beside the text
                // far more often than something the text is written on.
                back = shade.slice(0, 3);
            } else if (picture === "none") {
                const under = behind(element.parentElement);
                back = under && over(shade, shade[3], under);
            }
            backs.set(element, back);
        }
        return backs.get(element);
    };
    const fades = new Map();
    const fade = element => {
        if (!element) return 1;
        if (!fades.has(element)) {
            const own = Number(getComputedStyle(element).opacity);
            fades.set(element, own * fade(element.parentElement));
        }
        return fades.get(element);
    };
    const light = shade => {
        const [red, green, blue] = shade.map(value => {
            const part = value / 255;
            return part <= 0.04045 ? part / 12.92 : ((part + 0.055) / 1.055) ** 2.4;
        });
        return 0.2126 * red + 0.7152 * green + 0.0722 * blue;
    };
    const hex = shade => "#" + shade.map(value =>
        Math.round(value).toString(16).padStart(2, "0")).join("");
    const place = element => element.tagName.toLowerCase()
        + Array.from(element.classList).slice(0, 3).map(name => "." + name).join("");
    const low = new Map();
    const unmeasured = new Map();
    const done = new Set();
    const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
    for (let node = walker.nextNode(); node; node = walker.nextNode()) {
        const element = node.parentElement;
        const text = node.nodeValue.replace(/\\s+/g, " ").trim();
        if (!element || !text || skipped.has(element.tagName) || done.has(element)) {
            continue;
        }
        done.add(element);
        if (!element.checkVisibility({checkOpacity: true, checkVisibilityCSS: true})) {
            continue;
        }
        const box = element.getBoundingClientRect();
        // Text squeezed to a dot is there for screen readers, not for the eye.
        if (box.width <= 1 || box.height <= 1) continue;
        const style = getComputedStyle(element);
        const ink = colour(style.color);
        const strength = ink[3] * fade(element);
        if (strength === 0) continue;
        const where = place(element);
        const back = behind(element);
        if (!back) {
            const entry = unmeasured.get(where) || [text.slice(0, 40), where, 0];
            entry[2] += 1;
            unmeasured.set(where, entry);
            continue;
        }
        const seen = over(ink, strength, back);
        const size = parseFloat(style.fontSize);
        const large = size >= 24 || (size >= 18.66 && Number(style.fontWeight) >= 700);
        const needed = large ? 3 : 4.5;
        const [more, less] = [light(seen), light(back)].sort((a, b) => b - a);
        const ratio = (more + 0.05) / (less + 0.05);
        if (ratio >= needed) continue;
        const disabled = Boolean(element.closest(":disabled, [aria-disabled=true]"));
        const key = [hex(seen), hex(back), needed, where, disabled].join(" ");
        const entry = low.get(key) || [
            text.slice(0, 40), where, 0, hex(seen), hex(back), ratio, needed, disabled,
        ];
        entry[2] += 1;
        low.set(key, entry);
    }
    return [
        Array.from(low.values()).sort((a, b) => a[5] - b[5]).slice(0, 200),
        Array.from(unmeasured.values()).slice(0, 50),
    ];
}"""

# Colours are measured as they end up, not partway through a fade.
_STILL = (
    "*, *::before, *::after "
    "{ transition: none !important; animation: none !important; }"
)
_STORE = """items => {
    for (const [key, value] of Object.entries(items)) localStorage.setItem(key, value);
}"""
_FORGET = "keys => keys.forEach(key => localStorage.removeItem(key))"


@dataclass(frozen=True)
class Report:
    """What a sweep found: a header row, then a row a screen and a row a finding."""

    rows: list[list[str]]
    asked: int
    # Screens that came up properly and were checked.
    opened: int
    # Why the sweep ended before the last screen, when it did.
    stopped: str | None = None


def read_addresses(path: Path, site: Site) -> list[str]:
    """Read the screens to sweep from a file, one address a line.

    A line is a full address, a path from the top of the host, or a path within
    the site. Blank lines and lines that start with `#` are skipped.
    """
    try:
        lines = path.read_text(encoding="utf-8-sig").splitlines()
    except (OSError, ValueError) as error:
        raise RunbotError(f"{path}: 주소 파일을 읽을 수 없습니다.") from error
    wanted = [line.strip() for line in lines]
    addresses = [
        site.address(line) for line in wanted if line and not line.startswith("#")
    ]
    if not addresses:
        raise RunbotError(f"{path}: 훑을 주소가 없습니다.")
    return addresses


def ready(site: Site, checks: Sequence[str], modes: Sequence[str]) -> None:
    """Raise unless `site` is described well enough for this sweep.

    Nothing is opened, so a caller can find out before it starts a browser.
    """
    for name in modes:
        _mode(site, name)
    if "labels" in checks:
        _label_source(site)


@contextmanager
def looking(page: Page, site: Site, modes: Sequence[str]) -> Iterator[None]:
    """Make `site` look as the named modes say, for the length of the block.

    A mode is switched on the way the site itself remembers it, a cookie or a
    stored setting. What was set is taken away again afterwards, so the next
    run starts from how the site looks by default.
    """
    from playwright.sync_api import Error as BrowserError

    chosen = [_mode(site, name) for name in modes]
    host = urlsplit(site.url)
    # A site's own cookies sit at its top path, so these go in the same place.
    domain, top = host.hostname or "", host.path or "/"
    cookies = {name: value for mode in chosen for name, value in mode.cookies.items()}
    stored = {
        key: value for mode in chosen for key, value in mode.local_storage.items()
    }
    if cookies:
        page.context.add_cookies(
            [
                {"name": name, "value": value, "domain": domain, "path": top}
                for name, value in cookies.items()
            ]
        )
    if stored:
        _go_to_site(page, site)
        page.evaluate(_STORE, stored)
    try:
        yield
    finally:
        # Tidying up must not hide an error from the work itself.
        with contextlib.suppress(BrowserError, RunbotError):
            for name in cookies:
                page.context.clear_cookies(name=name, domain=domain, path=top)
            if stored:
                _go_to_site(page, site)
                page.evaluate(_FORGET, list(stored))


def sweep(
    page: Page,
    site: Site,
    addresses: Sequence[str],
    checks: Sequence[str] = CHECKS,
    *,
    modes: Sequence[str] = (),
    signed_in: bool = False,
    settle: float = 10.0,
) -> Report:
    """Open each address in turn and return what the checks found.

    `modes` are the modes the sweep runs in; a screen that does not show them
    is not checked. Nor is a screen that shows the sign-in form in place of
    what was asked for. `signed_in` says that someone signed in for this sweep:
    the form then means the sign-in was lost, which ends the sweep, and a
    screen that does not show anyone signed in is not checked either.
    """
    for name in modes:
        _mode(site, name)
    keys: frozenset[str] = frozenset()
    pattern: re.Pattern[str] | None = None
    if "labels" in checks:
        keys, pattern = _label_source(site)
    rows: list[list[str]] = [HEADER]
    opened = unopened_in_a_row = 0
    stopped: str | None = None
    for address in addresses:
        status, detail = _open(page, site, address, modes, signed_in, settle)
        rows.append([address, status, "", "", "", "", "", detail])
        if status == _SIGNED_OUT:
            stopped = (
                f"{address}: 로그인이 풀려 있어 훑기를 멈췄습니다. "
                "이 화면부터는 확인하지 못했습니다."
            )
            break
        if status == _ERROR_SCREEN:
            # Not checked, and passed over by the count below as well.
            continue
        if status != OPENED:
            unopened_in_a_row += 1
            if unopened_in_a_row == _GIVE_UP_AFTER:
                stopped = (
                    f"화면 {_GIVE_UP_AFTER}개가 연달아 열리지 않아 훑기를 멈췄습니다. "
                    f"마지막 화면: {address}"
                )
                break
            continue
        unopened_in_a_row = 0
        opened += 1
        if "labels" in checks:
            rows += _label_rows(page, address, keys, pattern)
        if "contrast" in checks:
            rows += _contrast_rows(page, address)
    return Report(rows, asked=len(addresses), opened=opened, stopped=stopped)


def _open(
    page: Page,
    site: Site,
    address: str,
    modes: Sequence[str],
    signed_in: bool,
    settle: float,
) -> tuple[str, str]:
    """Open one screen and say how it came up, with a note about it."""
    from playwright.sync_api import Error as BrowserError
    from playwright.sync_api import TimeoutError as StillWaiting

    failed: list[str] = []

    def note(reply: Response) -> None:
        if reply.status >= 400:
            failed.append(f"{reply.status} {urlsplit(reply.url).path}")

    page.on("response", note)
    try:
        reply = page.goto(address)
        # A screen that keeps talking to its server never goes quiet; after
        # the wait it is looked at as it is.
        with contextlib.suppress(StillWaiting):
            page.wait_for_load_state("networkidle", timeout=settle * 1000)
            if site.sweep.busy:
                shown(page, site.sweep.busy).first.wait_for(
                    state="hidden", timeout=settle * 1000
                )
    except BrowserError as error:
        return _UNOPENED, str(error).splitlines()[0]
    finally:
        page.remove_listener("response", note)

    if reply is not None and reply.status >= 400:
        return _UNOPENED, f"HTTP {reply.status}"
    if site.sign_in:
        inside = shown(page, site.sign_in.signed_in)
        asks_to_sign_in = shown(page, site.sign_in.id)
        if signed_in:
            with contextlib.suppress(StillWaiting):
                inside.or_(asks_to_sign_in).first.wait_for(
                    timeout=min(settle, _FRAME_WAIT) * 1000
                )
        if not inside.count():
            # The screen that was asked for is not what is showing.
            if asks_to_sign_in.count():
                return (_SIGNED_OUT if signed_in else _SIGN_IN_FIRST), ""
            if signed_in:
                return _NO_FRAME, ""
    if site.sweep.error:
        marks = shown(page, site.sweep.error)
        if marks.count():
            return _ERROR_SCREEN, " ".join(marks.first.inner_text().split())
    for name in modes:
        proof = site.modes[name].shown_by
        if proof and not page.locator(proof).count():
            return _MODE_OFF, name
    if failed:
        return OPENED, f"실패한 요청 {len(failed)}건: {', '.join(failed[:5])}"
    return OPENED, ""


def _label_rows(
    page: Page, address: str, keys: frozenset[str], pattern: re.Pattern[str] | None
) -> list[list[str]]:
    texts: list[list[Any]] = page.evaluate(_TEXTS)
    rows: list[list[str]] = []
    for text, where, count in texts:
        for key, verdict in _keys_in(text, keys, pattern).items():
            rest = "" if text == key else text
            rows.append(
                [address, OPENED, LABELS, verdict, key, where, str(count), rest]
            )
    return rows


def _keys_in(
    text: str, keys: frozenset[str], pattern: re.Pattern[str] | None
) -> dict[str, str]:
    """Return the label keys a piece of text shows, and how sure each one is."""
    found: dict[str, str] = {}
    for word in text.split():
        bare = word.strip(_AROUND)
        if bare in keys:
            found[bare] = "키 그대로 보임"
    if pattern:
        for match in pattern.finditer(text):
            # Shaped like a key, but in no label file: it may be real data.
            found.setdefault(match.group(), "키 모양")
    return found


def _contrast_rows(page: Page, address: str) -> list[list[str]]:
    from playwright.sync_api import Error as BrowserError

    # A page may forbid added styles; it is then measured as it stands.
    with contextlib.suppress(BrowserError):
        page.add_style_tag(content=_STILL)
    low, unmeasured = page.evaluate(_CONTRAST)
    rows = [
        [
            address,
            OPENED,
            CONTRAST,
            "낮음",
            text,
            where,
            str(count),
            f"글자 {ink} · 배경 {back} · 대비 {ratio:.1f} · 기준 {needed:g}"
            + (" · 비활성" if disabled else ""),
        ]
        for text, where, count, ink, back, ratio, needed, disabled in low
    ]
    rows += [
        [
            address,
            OPENED,
            CONTRAST,
            "잴 수 없음",
            text,
            where,
            str(count),
            "배경이 그림이나 그라데이션입니다",
        ]
        for text, where, count in unmeasured
    ]
    return rows


def _label_source(site: Site) -> tuple[frozenset[str], re.Pattern[str] | None]:
    """Return the label keys a site is known to use, and the shape of a key."""
    settings = site.sweep
    if not settings.label_files and not settings.label_pattern:
        raise RunbotError(
            f"사이트 '{site.name}': 라벨 검사에 쓸 label_files나 label_pattern이 "
            "설정에 없습니다. 대비만 보려면 --check contrast를 쓰세요."
        )
    keys: set[str] = set()
    for path in settings.label_files:
        try:
            labels = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError) as error:
            raise RunbotError(f"{path}: 라벨 파일을 읽을 수 없습니다.") from error
        keys.update(_flat_keys(labels, ""))
    pattern = re.compile(settings.label_pattern) if settings.label_pattern else None
    return frozenset(keys), pattern


def _flat_keys(labels: object, prefix: str) -> Iterator[str]:
    if isinstance(labels, dict):
        for key, value in labels.items():
            if isinstance(value, dict):
                yield from _flat_keys(value, f"{prefix}{key}.")
            else:
                yield f"{prefix}{key}".strip()


def _mode(site: Site, name: str) -> Mode:
    if name not in site.modes:
        known = ", ".join(sorted(site.modes)) or "없음"
        raise RunbotError(
            f"사이트 '{site.name}': '{name}' 모드가 설정에 없습니다. 있는 모드: {known}"
        )
    return site.modes[name]


def _go_to_site(page: Page, site: Site) -> None:
    """Be on a page of the site, which is where its stored settings live."""
    if not site.holds(page.url):
        page.goto(site.address(site.start))
    if not site.holds(page.url):
        raise RunbotError(
            f"사이트 '{site.name}': 시작 화면이 사이트 밖으로 넘어가 "
            "모드를 적용할 수 없습니다."
        )
