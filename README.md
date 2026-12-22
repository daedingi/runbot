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
uv run runbot browser check                                        # 브라우저를 조작할 수 있는지 확인
uv run runbot browser login <주소>                                 # 창을 열어 직접 로그인
uv run runbot browser read <주소> --table "<표 이름>" --csv <파일>   # 페이지의 표를 CSV로 저장
uv run runbot browser read <주소> --table "<표 이름>" --wait        # 창에서 로그인한 뒤 읽기
```

- **주소:** `http://` 또는 `https://`로 시작하는 전체 주소를 적습니다. `login`과 `read --wait`는 키보드 입력이 되는 터미널에서 실행합니다.
- **표 읽기:** `read`는 페이지가 데이터를 불러오느라 바쁜 동안 기다렸다가 표를 읽습니다. 기다림은 최대 10초이고, 그 뒤에는 그대로 읽습니다. 그래서 스스로 계속 새로 고치는 페이지는 읽을 때마다 10초쯤 걸립니다. 표 이름은 표의 제목(캡션)이나 레이블입니다. 표가 하나뿐이면 `--table`을 생략할 수 있고, 여러 개인데 생략하면 표 이름 목록을 보여 주고 멈춥니다. `--csv`가 없으면 화면에 출력합니다.
- **로그인이 필요한 페이지:** 먼저 `login`으로 로그인해 두면 창 없이 읽습니다. 로그인이 유지되지 않는 사이트는 `--wait`를 붙이세요. 창이 뜨면 로그인하고 읽을 화면을 맞춘 뒤 터미널에서 Enter를 누르면 그 화면의 표를 읽습니다.
- **읽기 전용:** `read`는 페이지를 열어 읽기만 합니다. 버튼을 누르거나 값을 입력하지 않습니다. 화면에 그려진 행만 읽으므로, 표가 여러 쪽으로 나뉘어 있으면 보이는 쪽만 읽습니다.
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

## Windows 프로그램 조작

실행 중인 프로그램의 입력란, 버튼, 표를 [pywinauto](https://pywinauto.readthedocs.io/)로 직접 다룹니다. 실제 마우스와 키보드는 쓰지 않습니다. 다만 실제 프로그램에서 작업 중인 다른 창을 방해하지 않는지는 아직 확인하지 못했습니다.

```powershell
uv run runbot desktop inspect "<창 제목>"                                 # 입력란·버튼·표와 그 이름·id 보기
uv run runbot desktop read "<창 제목>"                                    # 표를 CSV로 출력
uv run runbot desktop read "<창 제목>" --csv <파일>                        # 표를 파일로 저장
uv run runbot desktop fill "<창 제목>" <CSV 파일> --press "<버튼>"          # 입력 미리보기
uv run runbot desktop fill "<창 제목>" <CSV 파일> --press "<버튼>" --write  # 실제 입력
```

- **창 찾기:** 제목의 일부만 적어도 됩니다. 맞는 창이 여러 개면 고르지 않고 멈춥니다.
- **먼저 `inspect`:** 대상 프로그램에서 `inspect`를 실행해 입력란과 버튼의 이름·id를 확인합니다. `read`와 `fill`은 그 이름이나 id로 대상을 지정합니다.
- **`read`:** 표가 여러 개면 `--table <이름 또는 id>`로 고릅니다. 지금은 표준 목록 보기(SysListView32) 형식의 표만 읽습니다.
- **`fill`:** CSV 첫 줄이 입력란의 이름 또는 id입니다. 행마다 값을 넣고 버튼을 누른 뒤, 프로그램이 입력란을 비울 때까지 기다립니다. `--write`가 없으면 아무것도 입력하지 않고 무엇을 할지만 보여 줍니다.
- **멈추는 경우:** 넣은 값을 프로그램이 바꾸거나, 버튼을 눌러도 입력란이 그대로면 그 행에서 멈추고 몇 번째 행인지 알려 줍니다.
- **CSV:** UTF-8과 CP949 파일을 모두 읽습니다. 표를 파일로 남길 때는 `>` 대신 `--csv`를 쓰세요. `--csv`는 한셀·엑셀에서 한글이 깨지지 않는 UTF-8(BOM)으로 저장합니다. 프로젝트 폴더 안의 CSV 파일은 Git에서 제외해 두었습니다.
- **확인된 범위:** 표준 입력란·버튼·목록을 쓰는 64비트 테스트용 프로그램에서만 확인했습니다. 다음은 아직 확인하지 못했습니다: 32비트 프로그램, 관리자 권한으로 실행된 프로그램, 다른 형식의 표, 버튼을 누르면 확인 창이 뜨는 프로그램, 입력하는 중이나 입력란을 떠날 때 값을 검사하는 프로그램.

## 기타

`.env`는 토큰, 비밀번호 보관용으로 Git에서 제외해 두었습니다. 단, 프로그램이 이 파일을 읽는 기능은 아직 없습니다.
