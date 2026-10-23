#!/usr/bin/env python3
"""「내 도구 변경사항」 DB 를 만든다.

    python scripts/create_changes_db.py            # 만든다
    python scripts/create_changes_db.py --check    # 이미 있는지만 본다

왜 보고서 DB 와 따로 두는가 (2026-10-13 결정):
  보고서는 사건 하나를 2,300자로 서술한 **읽는 글**이고, 변경사항은 "내가
  쓰는 도구가 어떻게 바뀌었나"를 찾아보는 **표**다. 단위도(페이지 vs 행),
  읽는 방식도 다르다. 무엇보다 변경사항에는 채점이 무의미하다 — D/P/V 로
  재지 않는다. 같은 DB 에 넣으면 점수·발행 근거·출처 수가 전부 빈칸이 되고
  심층 보고서가 변경 항목에 묻힌다.

손으로 만들지 않는 이유: 속성 이름이나 타입이 하나만 어긋나도 발행이 실패한다.
만든 DB id 는 config/notion.yaml 의 changes_database 에 기록한다.
"""

import argparse
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

from tracker import notion as nl  # noqa: E402

NAME = "내 도구 변경사항"
CONF = Path(__file__).resolve().parent.parent / "config" / "notion.yaml"

# 속성 설계
#   제목    LLM 이 만든 한국어 한 줄. 이게 목록에서 유일하게 읽히는 칸이다.
#   제품    어느 도구가 바뀐 것인가. 뷰에서 이걸로 묶는다.
#   종류    무엇이 바뀐 것인가. 폐기·가격은 놓치면 바로 손해라서 따로 둔다.
#   영향    내가 지금 뭘 해야 하는가. 목록을 훑을 때 우선순위가 된다.
#   날짜    변경 로그에 적힌 날짜 (우리가 발견한 날이 아니다).
#   이전/이후  무엇이 달라졌나를 같은 축으로 나란히. 제목만으로는 알기 어렵다
#           ("$0.20/백만 토큰 → $0.10/백만 토큰", "5단계 → 3단계").
#           원문만으로 알 수 없으면 비워 둔다 — 추측해서 채우지 않는다.
#   출처    원문 링크. 한 줄 요약을 믿을 수 없을 때 돌아갈 곳.
#   원문    영어 원문 발췌. 요약이 틀렸는지 대조할 수 있어야 한다.
#   연/월/주차/주  분류. publish.period_props() 가 네 칸을 함께 만든다.
#           주는 "2026-10 4주" 꼴 — ISO 목요일 기준이라 한 주가 한 달에만 속한다.
PROPERTIES = {
    "제목": {"title": {}},
    "제품": {"select": {"options": [
        {"name": "Claude", "color": "orange"},
        {"name": "ChatGPT", "color": "green"},
        {"name": "Gemini", "color": "blue"},
        {"name": "Cursor", "color": "purple"},
        {"name": "Copilot", "color": "gray"},
        {"name": "기타", "color": "default"},
    ]}},
    "종류": {"select": {"options": [
        {"name": "모델 교체", "color": "red"},
        {"name": "폐기 예고", "color": "red"},
        {"name": "가격", "color": "orange"},
        {"name": "신기능", "color": "blue"},
        {"name": "UI 변경", "color": "purple"},
        {"name": "한도", "color": "yellow"},
        {"name": "기타", "color": "default"},
    ]}},
    "영향": {"select": {"options": [
        {"name": "바로 영향", "color": "red"},
        {"name": "알아둘 것", "color": "yellow"},
        {"name": "참고", "color": "gray"},
    ]}},
    "날짜": {"date": {}},
    "출처": {"url": {}},
    "이전": {"rich_text": {}},
    "이후": {"rich_text": {}},
    "원문": {"rich_text": {}},
    "연": {"select": {"options": []}},
    "월": {"select": {"options": []}},
    "주차": {"select": {"options": []}},
    "주": {"select": {"options": []}},
}


def parent_id():
    text = CONF.read_text(encoding="utf-8")
    m = re.search(r'parent_page:\s*\n\s*id:\s*"([^"]+)"', text)
    if not m:
        print("config/notion.yaml 에 parent_page.id 가 없다.")
        sys.exit(1)
    return m.group(1)


def existing_id():
    m = re.search(r'changes_database:\s*\n\s*id:\s*"([^"]+)"', CONF.read_text(encoding="utf-8"))
    return m.group(1) if m else None


def record(db_id, url):
    text = CONF.read_text(encoding="utf-8")
    if "changes_database:" in text:
        text = re.sub(r'changes_database:\s*\n\s*id:\s*"[^"]*"',
                      'changes_database:\n  id: "{}"'.format(db_id), text)
    else:
        block = (
            '\n# 「내 도구 변경사항」 DB — 공식 변경 로그에서 모은 항목이 한 행씩 쌓인다.\n'
            '# 보고서 DB 와 분리한 이유는 scripts/create_changes_db.py 머리말에 있다.\n'
            'changes_database:\n'
            '  id: "{}"\n'
            '  name: "{}"\n'
            '  url: "{}"\n'
        ).format(db_id, NAME, url)
        text = text.replace("\nlimits:", block + "\nlimits:")
    CONF.write_text(text, encoding="utf-8")


ap = argparse.ArgumentParser()
ap.add_argument("--check", action="store_true", help="이미 있는지만 확인한다")
args = ap.parse_args()

nl.load_env()
have = existing_id()

if args.check:
    if not have:
        print("\n아직 없다. 만들려면:  python scripts/create_changes_db.py\n")
        sys.exit(0)
    db = nl.call("GET", "/databases/{}".format(have))
    title = "".join(t.get("plain_text", "") for t in db.get("title", []))
    print("\n이미 있다: {}  ({})".format(title, nl.page_url(have)))
    print("속성: {}\n".format(", ".join(db["properties"])))
    sys.exit(0)

if have:
    print("\n이미 config 에 기록돼 있다: {}".format(nl.page_url(have)))
    print("다시 만들려면 config/notion.yaml 의 changes_database 를 지울 것.\n")
    sys.exit(0)

print("\n「{}」 DB 를 만든다…".format(NAME))
db = nl.call("POST", "/databases", {
    "parent": {"type": "page_id", "page_id": parent_id()},
    "icon": nl.icon("history", "orange"),
    "title": [nl.rt(NAME)],
    "description": [nl.rt("내가 쓰는 AI 도구의 공식 변경 로그에서 모은 항목. "
                          "모델 교체·폐기·가격·기능 변화를 한 줄씩 기록한다.")],
    "properties": PROPERTIES,
})
db_id = db["id"]
record(db_id, nl.page_url(db_id))
print("  만들었다: {}".format(nl.page_url(db_id)))
print("  속성: {}".format(", ".join(db["properties"])))
print("\nconfig/notion.yaml 에 changes_database.id 를 기록했다.\n")
