"""Made-up message files, the kind an app keeps its wordings in.

A file a language, named the way the made-up layout says (see fake_book.py).
The keys shaped like `M-000` are messages; the rest are labels, which have
no place in a message index.
"""

import json
from collections.abc import Mapping, Sequence
from pathlib import Path

KOREAN = {
    "M-201": "승인되었습니다.",
    "M-202": "{0}건을 삭제하시겠습니까?",
    # Kept with the space a slip of the hand left at its end.
    "M-203": "주문 {0}의 상태가 {1}(으)로 바뀌었습니다. ",
    "M-204": "목록에서 뺐습니다.",
    "M-205": "{0} 주문을 취소할까요?",
    "M-206": '"이름"을 먼저 입력하세요.',
    "M-207": "권한이 없습니다.<br>관리자에게 문의하세요.",
    "M-208": "찾는 출입 기록이 하나도 없네요.",
    "LBL_NAME": "이름",
}
ENGLISH = {
    "M-201": "Approved.",
    "M-202": "Do you want to delete {0} item(s)?",
    "M-203": "The status of order {0} has changed to {1}.",
    "M-204": "Taken off the list.",
    "M-205": "Cancel {0} order(s)? (Yes/No)",
    "M-206": 'Enter "name" first.',
    "M-207": "You don't have permission.<br>Ask the administrator.",
    "M-208": "No such entry in the log at all.",
    "LBL_NAME": "Name",
}


def write_words(
    folder: Path,
    korean: Mapping[str, object] = KOREAN,
    english: Mapping[str, object] = ENGLISH,
) -> tuple[Path, Path]:
    """Write a message file a language into `folder`, and return the two paths."""
    folder.mkdir(parents=True, exist_ok=True)
    files = folder / "ko.json", folder / "en.json"
    for path, words in zip(files, (korean, english), strict=True):
        path.write_text(json.dumps(words, ensure_ascii=False), encoding="utf-8")
    return files


def describe_shop(label_files: Sequence[Path]) -> str:
    """Return site settings for `shop`, whose label files are `label_files`."""
    listed = ", ".join(f"'{path}'" for path in label_files)
    return f"""
[shop]
url = "http://localhost:3000/admin"

[shop.sweep]
label_files = [{listed}]
"""
