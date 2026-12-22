# Runbot

Python 3.15 기반 자동화 프로젝트. [uv](https://docs.astral.sh/uv/)로 관리합니다.

```powershell
uv sync                # 환경 설치
uv run runbot          # 사용할 수 있는 명령 보기
uv run pytest          # 테스트
uv run ruff check .    # 코드 검사
uv run mypy            # 타입 검사
uv run ruff format .   # 코드 정리
uv add <패키지>        # 라이브러리 추가
```

## 브라우저 자동화

PC에 설치된 Edge를 [Playwright](https://playwright.dev/python/)로 조작합니다. 브라우저를 따로 내려받지 않습니다.

```powershell
uv run runbot browser check          # 브라우저를 조작할 수 있는지 확인
uv run runbot browser login <주소>   # 창을 열어 직접 로그인
```

- **주소:** `https://`로 시작하는 전체 주소를 적습니다. `login`은 키보드 입력이 되는 터미널에서 실행합니다.
- **로그인:** 비밀번호를 저장하지 않습니다. `login`으로 한 번 직접 로그인하면 Runbot 전용 프로필에 로그인 상태가 남고, 이후 실행에서 다시 사용합니다. 평소 쓰는 브라우저 프로필은 건드리지 않습니다.
- **로그인 유지:** 사이트에 "로그인 상태 유지" 옵션이 있으면 선택하세요. 선택하지 않으면 브라우저를 닫을 때 로그아웃될 수 있습니다.
- **팝업:** 사이트가 띄우는 알림·확인 팝업은 지금은 저절로 닫히고, 확인 팝업은 "취소"로 처리됩니다. 로그인 중 팝업에 답해야 하는 사이트는 따로 대응이 필요합니다.
- **프로필 위치:** `%LOCALAPPDATA%\Runbot\browser-profiles`. 로그인 정보가 들어 있어 프로젝트 폴더 밖에 둡니다. `RUNBOT_HOME` 환경 변수로 위치를 바꿀 수 있습니다.
- **Chrome 사용:** 명령 뒤에 `--channel chrome`을 붙입니다. 프로필은 브라우저별로 따로 둡니다.
- **동시 실행:** 같은 프로필로 브라우저를 두 개 열 수 없습니다. Runbot 브라우저 창이 열려 있으면 다른 `browser` 명령은 실패합니다.

작업 코드는 `open_browser()`로 브라우저를 열어 작성합니다. 아래는 형태를 보여 주는 예시입니다.

```python
from pathlib import Path

from runbot.browser import open_browser, save_download

with open_browser() as page:
    page.goto("https://example.com/reports")
    with page.expect_download() as download:
        page.get_by_role("link", name="엑셀 다운로드").click()
    save_download(download.value, Path.home() / "Downloads" / "Runbot")
```

## 기타

`.env`는 토큰, 비밀번호 보관용으로 Git에서 제외해 두었습니다. 단, 프로그램이 이 파일을 읽는 기능은 아직 없습니다.
