# Runbot

Python 3.15 기반 자동화 프로젝트. [uv](https://docs.astral.sh/uv/)로 관리합니다.

```powershell
uv sync                # 환경 설치
uv run runbot          # 실행
uv run pytest          # 테스트
uv run ruff check .    # 코드 검사
uv run mypy            # 타입 검사
uv run ruff format .   # 코드 정리
uv add <패키지>        # 라이브러리 추가
```

`.env`는 토큰, 비밀번호 보관용으로 Git에서 제외해 두었습니다. 단, 프로그램이 이 파일을 읽는 기능은 아직 없습니다.
