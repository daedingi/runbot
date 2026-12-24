"""A small web app that stands in for a real one in tests.

It keeps people out until they sign in, the way an internal business app
does: the sign-in form is drawn over whichever screen was asked for, a session
lasts only as long as the browser stays open, a wrong password is answered
with a notice, and signing out asks first. Some of its screens have the faults
a sweep looks for, and one works the way a real screen does, for a recording
to be tried on. The app, its accounts and all of its data are made up.
"""

import json
import uuid
from dataclasses import dataclass, field
from http.cookies import SimpleCookie

import fake_words

USER, PASSWORD = "tester", "S3cret-비밀!"
SECOND_USER, SECOND_PASSWORD = "second", "0ther-비밀?"
THIRD_USER, THIRD_PASSWORD = "third", "Thr33-비밀;"
# Signs in with PASSWORD as well, but the app then asks for a one-time code.
CAUTIOUS_USER = "cautious"
REFUSAL = "아이디 또는 비밀번호가 올바르지 않습니다."
# The labels the app has a translation for, as its label file would list them.
LABELS = {
    "LBL_NAME": "이름",
    "LBL_SEARCH": "검색어",
    "LBL_HIDDEN": "숨긴 글",
    "LBL_RESULT": "결과",
}

# What the orders screen types into a search and what the server lists back:
# values, which a record of the screen's work must never hold.
TYPED, LISTED = "연필-7391", "홍길동-5823"
# A notice the orders screen shows that no message code stands for.
ODD_NOTICE = "연결이 끊겼습니다. 잠시 뒤에 다시 하세요."
# What the orders screen shows in a panel that comes and goes at the same
# address: something no picture and no record may hold.
TEMPORARY = "임시-4471"
# What the log screen lists: which way somebody went, who, and from where. The
# one place left empty is one an app forgot to fill.
LOGGED = [
    ("나감", "kim-4410", "10.9.8.7"),
    ("들어옴", "kim-4410", "10.9.8.7"),
    ("들어옴", "lee-7702", ""),
]
# The colour of a notice on the orders screen, to find one in a picture by.
NOTICE_COLOUR = (32, 64, 160)

Reply = tuple[int, dict[str, str], str]

_PASSWORDS = {
    USER: PASSWORD,
    SECOND_USER: SECOND_PASSWORD,
    THIRD_USER: THIRD_PASSWORD,
    CAUTIOUS_USER: PASSWORD,
}
_JSON = {"Content-Type": "application/json"}
_LANGUAGE = """<script>
  document.documentElement.lang = localStorage.getItem("language") || "ko";
</script>"""

# The frame every screen behind the sign-in is drawn in. Until the app has
# asked who is signed in, it shows neither the form nor the screen.
_SHELL = f"""<!doctype html><html><head><meta charset="utf-8"><title>시험 앱</title>
{_LANGUAGE}
<style>.hidden {{ display: none; }}</style></head><body>
<section class="sign-in hidden"><form>
  <label><span>ID</span><input type="text" name="user" value="remembered"></label>
  <label><span>비밀번호</span><input type="password" name="password"></label>
  <label><span>잠긴 칸</span><input type="password" name="frozen" disabled></label>
  <label class="code hidden"><span>인증번호</span>
    <input type="text" name="code"></label>
  <button type="submit" class="enter"><span>로그인</span></button>
</form></section>
<div class="desk hidden">
  <nav><span class="who"></span> <a class="leave" href="#">로그아웃</a></nav>
  <main>업무 화면 <span class="raw">LBL_NAME</span></main>
</div>
<div class="notice hidden"><p class="words"></p>
  <button class="yes hidden">확인</button><button class="no">닫기</button>
</div>
<script>
const find = selector => document.querySelector(selector);
const show = (selector, on) => find(selector).classList.toggle("hidden", !on);
let confirmed = null;
function notice(text, then) {{
  find(".notice .words").textContent = text;
  confirmed = then || null;
  show(".notice .yes", Boolean(then));
  show(".notice", true);
}}
find(".notice .no").onclick = () => show(".notice", false);
find(".notice .yes").onclick = () => {{ show(".notice", false); confirmed(); }};
async function refresh() {{
  const who = await (await fetch("/app/whoami")).json();
  find(".who").textContent = who.id;
  show(".sign-in", !who.id);
  show(".desk", Boolean(who.id));
}}
find("form").onsubmit = async event => {{
  event.preventDefault();
  const body = JSON.stringify({{
    id: find("[name=user]").value,
    password: find("[name=password]").value,
  }});
  const result = await (await fetch("/app/sign-in", {{method: "POST", body}})).json();
  if (result.type === "code") {{
    notice("인증번호를 입력하세요.");
    show(".code", true);
  }} else if (result.refused) {{
    notice(result.refused);
  }} else {{
    refresh();
  }}
}};
find(".leave").onclick = event => {{
  event.preventDefault();
  notice("로그아웃할까요?", async () => {{
    await fetch("/app/sign-out", {{method: "POST", body: "{{}}"}});
    refresh();
  }});
}};
refresh();
</script></body></html>"""

# A sign-in screen with an address of its own. It asks whoever comes to sign
# in, also someone who is signed in already, and goes on to the main screen.
_DOOR = _SHELL.replace(
    "  } else {\n    refresh();", '  } else {\n    location.href = "/app/main";'
).replace("\nrefresh();\n</script>", '\nshow(".sign-in", true);\n</script>')

# Screens anyone may open. Each one shows a fault, or the lack of one.
_SCREENS = {
    "/app/screens/clean": """<!doctype html><html><head><meta charset="utf-8"></head>
<body style="background: #ffffff; color: #111111">
<h1>사용자 관리</h1><p>모두 번역된 화면</p>
</body></html>""",
    # Keys shown where their text should be: three the label file knows, two
    # that only look like keys, and one a person cannot see.
    "/app/screens/labels": f"""<!doctype html><html><head><meta charset="utf-8">
{_LANGUAGE}</head><body style="background: #ffffff; color: #111111">
<h1>사용자 관리</h1>
<label class="field">LBL_NAME <input placeholder="LBL_SEARCH"></label>
<button title="저장">저장</button>
<p class="message">MSG-0123</p>
<p class="data">LBL_NOT_IN_ANY_FILE</p>
<p class="two">LBL_RESULT: 확인</p>
<p style="display: none">LBL_HIDDEN</p>
</body></html>""",
    # Dark when the theme cookie says so, as a page that reads its theme from
    # a cookie before it draws anything. Some colours were never given a dark
    # counterpart.
    "/app/screens/contrast": """<!doctype html><html><head><meta charset="utf-8">
<style>
  body { background: #ffffff; color: #111111; font-size: 16px; }
  body.night { background: #121212; color: #eeeeee; }
  .hard-coded { color: #333333; }
  .grey { color: #777777; }
  .big { font-size: 30px; }
  .veil { background: rgba(255, 255, 255, 0.5); color: #999999; }
  .faint { opacity: 0.3; }
  .photo { background-image: linear-gradient(#000000, #ffffff); }
  .off { background: #444444; border: 0; color: #555555; }
</style></head><body>
<script>
  if (document.cookie.includes("theme=dark")) document.body.classList.add("night");
</script>
<p class="plain">잘 보이는 글</p>
<p class="hard-coded">어두운 바탕에 묻힌 글</p>
<p class="grey">작은 회색 글</p>
<p class="grey big">큰 회색 글</p>
<p class="veil">반투명 바탕 위의 글</p>
<p class="faint">흐리게 한 글</p>
<p class="photo">그림 위의 글</p>
<button class="off" disabled>누를 수 없는 단추</button>
</body></html>""",
    "/app/screens/denied": """<!doctype html><html><head><meta charset="utf-8"></head>
<body><div class="refused"><h3 class="code">401</h3></div>
</body></html>""",
}

# The words every screen below says its messages in, by their code, and how a
# message is shown: as a notice that goes away by itself, or as one that
# stays until it is answered.
_SAYING = """
const WORDS = __WORDS__;
const say = (code, ...values) =>
  WORDS[code].replace(/\\{(\\d+)\\}/g, (place, number) => values[number]);
const find = selector => document.querySelector(selector);
const show = (selector, on) => find(selector).classList.toggle("hidden", !on);
const post = (path, body) =>
  fetch(path, {method: "POST", body: JSON.stringify(body || {})});
function toast(words, ms) {
  find(".toast .words").innerHTML = words;
  show(".toast", true);
  setTimeout(() => show(".toast", false), ms || 1500);
}
let confirmed = null;
function notice(words, then) {
  find(".notice .words").innerHTML = words;
  confirmed = then || null;
  show(".notice .yes", Boolean(then));
  show(".notice", true);
}
"""
_FRAME = """<style>
  body { background: #ffffff; color: #111111; }
  .hidden { display: none; }
  .toast { position: fixed; top: 0; right: 0; width: 300px; height: 80px;
           background: rgb(32, 64, 160); color: #ffffff; }
</style>
<div class="toast hidden"><span class="words"></span></div>
<div class="notice hidden"><p class="words"></p>
  <button class="yes hidden">확인</button><button class="no">닫기</button>
</div>"""

# A screen that works the way a real one does: it asks the server for things,
# says what came of it in the app's own words, and opens windows of every kind.
_ORDERS = f"""<!doctype html><html><head><meta charset="utf-8"><title>주문</title>
</head><body>{_FRAME}
<h1>주문 관리</h1>
<button class="search">조회</button> <button class="approve">승인</button>
<button class="remove">삭제</button> <button class="refuse">반려</button>
<button class="odd">연결 확인</button> <button class="cancel">취소</button>
<button class="detail">상세</button> <button class="leave">저장하고 나가기</button>
<button class="away">밖으로</button> <button class="reveal">임시 번호</button>
<p class="temporary hidden">임시 번호 <b>{TEMPORARY}</b></p>
<img src="/app/no-such-picture.png" alt="">
<script>{_SAYING}
find(".notice .no").onclick = () => show(".notice", false);
find(".notice .yes").onclick = () => {{ show(".notice", false); confirmed(); }};
find(".search").onclick = () => post("/app/orders/list.json?page=1&size=", {{
  keyword: "{TYPED}", state: "", period: {{from: "2026-01-01", to: ""}}, ids: [3, 4],
}});
find(".approve").onclick = async () => {{
  await post("/app/orders/approve.json", {{id: 7}});
  toast(say("M-201"));
}};
find(".remove").onclick = () => notice(say("M-202", 2), async () => {{
  await post("/app/orders/remove.json", {{ids: [3, 4]}});
  toast(say("M-204"));
}});
find(".refuse").onclick = async () => {{
  await post("/app/orders/refuse.json", {{id: 7}});
  notice(say("M-207"));
}};
find(".odd").onclick = () => toast("{ODD_NOTICE}");
find(".reveal").onclick = () => find(".temporary").classList.toggle("hidden");
// Asked through the browser's own window, a moment after the press.
find(".cancel").onclick = () => setTimeout(() => {{
  const yes = confirm(say("M-205", 1));
  post("/app/orders/cancel.json?answer=" + yes);
}}, 0);
find(".detail").onclick = () => window.open("/app/screens/detail");
find(".leave").onclick = async () => {{
  await post("/app/orders/save.json", {{memo: "{TYPED}"}});
  location.href = "/app/screens/clean";
}};
// The same server under its other name, which to a browser is another site.
find(".away").onclick = () =>
  fetch("http://localhost:" + location.port + "/elsewhere/ping", {{mode: "no-cors"}});
</script></body></html>"""

# A window the orders screen opens: it asks for one thing and says one thing.
_DETAIL = f"""<!doctype html><html><head><meta charset="utf-8"><title>상세</title>
</head><body>{_FRAME}
<h1>주문 상세</h1>
<script>{_SAYING}
fetch("/app/orders/detail.json?id=7")
  .then(() => toast(say("M-203", "A-17", "배송 중")));
</script></body></html>"""

# A screen to look things up on, with a list drawn the way a grid does that
# draws only what is in sight: cells put in their places, the words over them
# in a part of their own, and nothing that says which cells make a row.
_LOG = f"""<!doctype html><html><head><meta charset="utf-8"><title>출입 기록</title>
<style>
  .pane {{ position: relative; width: 500px; }}
  .over {{ height: 24px; }} .body {{ height: 100px; }}
  .cell {{ position: absolute; width: 100px; height: 24px; box-sizing: border-box; }}
</style></head><body>{_FRAME}
<h1>출입 기록</h1>
<select class="kind"><option value="">전체</option><option value="I">들어옴</option>
  <option value="O">나감</option></select>
<input class="who" type="text"><input class="secret" type="password">
<button class="look">조회</button> <button class="erase">기록 지우기</button>
<button class="ask">물어보기</button> <button class="off" disabled>꺼진 단추</button>
<button class="twin">쌍둥이</button><button class="twin">쌍둥이</button>
<div class="pane over"></div><div class="pane body"></div>
<p>고른 줄: <b class="picked-kind"></b> / <b class="picked-who"></b></p>
<script>{_SAYING}
find(".notice .no").onclick = () => show(".notice", false);
const NAMES = ["번호", "구분", "사람", "자리", "결과"];
const put = (pane, text, column, row) => {{
  const cell = document.createElement("div");
  cell.className = "cell";
  cell.style.left = column * 100 + "px";
  cell.style.top = row * 24 + "px";
  cell.textContent = text;
  find(pane).append(cell);
  return cell;
}};
NAMES.forEach((name, column) => put(".over", name, column, 0));
find(".look").onclick = async () => {{
  const asked = {{kind: find(".kind").value, who: find(".who").value}};
  const {{rows}} = await (await post("/app/log/list.json", asked)).json();
  find(".body").replaceChildren();
  // The last row first: where a cell is says its row, not its turn.
  [...rows.entries()].reverse().forEach(([at, row]) => row.forEach((text, column) => {{
    put(".body", text, column, at).onclick = () => {{
      find(".picked-kind").textContent = row[1];
      find(".picked-who").textContent = row[2];
    }};
  }}));
  if (!rows.length) toast(say("M-208"));
}};
find(".erase").onclick = () => post("/app/log/erase.json");
find(".ask").onclick = () => setTimeout(() => confirm(say("M-205", 1)), 0);
</script></body></html>"""

_WORKING = {
    "/app/screens/log": _LOG,
    "/app/screens/orders": _ORDERS,
    "/app/screens/detail": _DETAIL,
    # The same screen at an address that is kept out of every record.
    "/app/screens/secret": _ORDERS,
}


@dataclass
class App:
    """What the app has been asked, and whom it has let in."""

    # Each sign-in it was asked for: who, and whether the password was right.
    attempts: list[tuple[str, bool]] = field(default_factory=list)
    # Session token to its owner. Emptying this signs everybody out, as when
    # sessions run out.
    sessions: dict[str, str] = field(default_factory=dict)
    # Set to let an account in once at a time: signing in then ends the
    # sign-in the account had before, as on a site that forbids a second one.
    one_at_a_time: bool = False
    # How often the log was erased, which nothing in a test ever should do.
    erased: int = 0


def get(app: App, path: str, cookie: str, port: int) -> Reply:
    """Answer a request to look at something in the app."""
    if path == "/app/whoami":
        return 200, _JSON, json.dumps({"id": app.sessions.get(_token(cookie), "")})
    if path == "/app/elsewhere":
        # The same server under its other name, which to a browser is another site.
        return 302, {"Location": f"http://localhost:{port}/app/main"}, ""
    if path == "/app/screens/timeout":
        # Reaching it ends every session, as when sessions run out on the way.
        app.sessions.clear()
        return 200, {}, _SHELL
    if path in ("/app/main", "/app/screens/private"):
        return 200, {}, _SHELL
    if path == "/app/door":
        return 200, {}, _DOOR
    if path == "/app/screens/broken":
        return 500, {}, "broken"
    if path in _SCREENS:
        return 200, {}, _SCREENS[path]
    if path in _WORKING:
        words = json.dumps(fake_words.KOREAN, ensure_ascii=False)
        return 200, {}, _WORKING[path].replace("__WORDS__", words)
    if path.split("?")[0] == "/app/orders/detail.json":
        return 200, _JSON, json.dumps({"lines": [{"item": LISTED}] * 2})
    return 404, {}, "not found"


def post(app: App, path: str, cookie: str, sent: dict[str, str]) -> Reply:
    """Answer a request to sign in or out, or one the orders screen makes."""
    asked = path.split("?")[0]
    if asked == "/app/orders/list.json":
        rows = [{"buyer": LISTED, "state": "대기"}] * 3
        listed = {"rows": rows, "paging": {"sizes": [10, 20]}, "total": 3}
        return 200, _JSON, json.dumps(listed, ensure_ascii=False)
    if asked == "/app/log/list.json":
        found = [
            [str(number), kind, who, where, "성공"]
            for number, (kind, who, where) in enumerate(LOGGED, start=1)
            if sent["who"] in ("", who)
            and sent["kind"] in ("", {"들어옴": "I", "나감": "O"}[kind])
        ]
        return 200, _JSON, json.dumps({"rows": found}, ensure_ascii=False)
    if asked == "/app/log/erase.json":
        app.erased += 1
        return 200, _JSON, "{}"
    if asked == "/app/orders/approve.json":
        return 200, _JSON, json.dumps({"messageCode": "M-201"})
    if asked == "/app/orders/remove.json":
        # Named by its wording, as a server does that words its own answers.
        said = {"result": {"messageCode": fake_words.KOREAN["M-204"]}}
        return 200, _JSON, json.dumps(said, ensure_ascii=False)
    if asked == "/app/orders/refuse.json":
        return 500, _JSON, json.dumps({"messageCode": "M-207"})
    if asked in ("/app/orders/cancel.json", "/app/orders/save.json"):
        return 200, _JSON, json.dumps({"rows": [LISTED]})
    if path == "/app/sign-in":
        user = sent.get("id", "")
        right = user in _PASSWORDS and _PASSWORDS[user] == sent.get("password")
        app.attempts.append((user, right))
        if not right:
            return 200, _JSON, json.dumps({"refused": REFUSAL})
        if user == CAUTIOUS_USER:
            return 200, _JSON, json.dumps({"type": "code"})
        if app.one_at_a_time:
            for earlier in [one for one, who in app.sessions.items() if who == user]:
                del app.sessions[earlier]
        token = uuid.uuid4().hex
        app.sessions[token] = user
        # No expiry, so the browser drops it when it closes.
        session = f"app_session={token}; HttpOnly; SameSite=Strict; Path=/app"
        return 200, {**_JSON, "Set-Cookie": session}, "{}"
    if path == "/app/sign-out":
        app.sessions.pop(_token(cookie), None)
        return 200, _JSON, "{}"
    return 404, {}, "not found"


def _token(cookie: str) -> str:
    jar = SimpleCookie(cookie)
    return jar["app_session"].value if "app_session" in jar else ""
