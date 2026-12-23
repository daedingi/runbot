"""A small web app that stands in for a real one in tests.

It keeps people out until they sign in, the way an internal business app
does: the sign-in form is drawn over whichever screen was asked for, a session
lasts only as long as the browser stays open, a wrong password is answered
with a notice, and signing out asks first. Some of its screens have the faults
a sweep looks for. The app, its accounts and all of its data are made up.
"""

import json
import uuid
from dataclasses import dataclass, field
from http.cookies import SimpleCookie

USER, PASSWORD = "tester", "S3cret-비밀!"
SECOND_USER, SECOND_PASSWORD = "second", "0ther-비밀?"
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

Reply = tuple[int, dict[str, str], str]

_PASSWORDS = {USER: PASSWORD, SECOND_USER: SECOND_PASSWORD, CAUTIOUS_USER: PASSWORD}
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
  notice("로그아웃 하시겠습니까?", async () => {{
    await fetch("/app/sign-out", {{method: "POST", body: "{{}}"}});
    refresh();
  }});
}};
refresh();
</script></body></html>"""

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


@dataclass
class App:
    """What the app has been asked, and whom it has let in."""

    # Each sign-in it was asked for: who, and whether the password was right.
    attempts: list[tuple[str, bool]] = field(default_factory=list)
    # Session token to its owner. Emptying this signs everybody out, as when
    # sessions run out.
    sessions: dict[str, str] = field(default_factory=dict)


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
    if path == "/app/screens/broken":
        return 500, {}, "broken"
    if path in _SCREENS:
        return 200, {}, _SCREENS[path]
    return 404, {}, "not found"


def post(app: App, path: str, cookie: str, sent: dict[str, str]) -> Reply:
    """Answer a request to sign in or out."""
    if path == "/app/sign-in":
        user = sent.get("id", "")
        right = user in _PASSWORDS and _PASSWORDS[user] == sent.get("password")
        app.attempts.append((user, right))
        if not right:
            return 200, _JSON, json.dumps({"refused": REFUSAL})
        if user == CAUTIOUS_USER:
            return 200, _JSON, json.dumps({"type": "code"})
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
