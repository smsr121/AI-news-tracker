#!/usr/bin/env python3
"""Notion 보고서 DB 를 만든다 (DESIGN.md 6.1절 속성표 기준).

    python scripts/create_db.py

손으로 만들지 않는 이유: 속성 이름이나 타입이 하나만 어긋나도 발행이 실패한다.

자기 참조 Relation(관련 사건) 은 DB 가 존재해야 자기 id 를 가리킬 수 있으므로
3단계로 만든다:
    1) Relation 을 뺀 나머지 속성으로 DB 생성
    2) 자기 자신을 가리키는 dual_property Relation 을 추가
    3) Notion 이 자동 생성한 역방향 속성의 이름을 '후속 보고서' 로 정리

만든 DB id 는 config/notion.yaml 에 기록한다.
"""

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
from tracker import notion as nl  # noqa: E402

RELATION_PROP = "관련 사건"
SYNCED_PROP = "후속 보고서"

# DESIGN.md 6.1절 속성표. Relation 은 아래 2단계에서 따로 붙인다.
PROPERTIES = {
    "제목": {"title": {}},
    "발행일": {"date": {}},
    "최종 활동일": {"date": {}},
    "유형": {"select": {"options": [
        {"name": "원본", "color": "blue"},
        {"name": "후속", "color": "gray"},
    ]}},
    "점수": {"number": {"format": "number"}},
    "발행 근거": {"select": {"options": [
        {"name": "확산 우세", "color": "green"},
        {"name": "1차출처", "color": "purple"},
        {"name": "반응속도", "color": "orange"},
        {"name": "단독 돌파", "color": "red"},
    ]}},
    "소스": {"multi_select": {"options": [
        {"name": "official", "color": "purple"},
        {"name": "news", "color": "blue"},
        {"name": "blogs", "color": "green"},
        {"name": "community", "color": "orange"},
        {"name": "papers", "color": "gray"},
    ]}},
    "태그": {"multi_select": {"options": [
        {"name": "모델", "color": "blue"},
        {"name": "연구", "color": "purple"},
        {"name": "산업", "color": "green"},
        {"name": "정책", "color": "red"},
    ]}},
    "출처 수": {"number": {"format": "number"}},
    # 분류 — publish.period_props() 가 네 칸을 함께 채운다 (2026-10-24).
    #   주는 "2026-10 4주" 꼴. ISO 목요일 기준이라 한 주가 한 달에만 속한다.
    "연": {"select": {"options": []}},
    "월": {"select": {"options": []}},
    "주차": {"select": {"options": []}},
    "주": {"select": {"options": []}},
    # 스크랩 — **사용자 영역.** 파이프라인은 이 두 칸을 절대 쓰지 않는다.
    # 자동 경로가 손대면 재발행·재정리 한 번에 사용자가 담은 것이 날아간다.
    "스크랩": {"checkbox": {}},
    "스크랩 메모": {"rich_text": {}},
}


def record_db_id(db_id):
    """config/notion.yaml 의 database.id 를 갱신한다."""
    path = nl.ROOT / "config" / "notion.yaml"
    text = path.read_text(encoding="utf-8")
    new, n = re.subn(r'(\n  id:)\s*null(\s*#[^\n]*)?',
                     rf'\1 "{db_id}"', text, count=1)
    if n == 0:
        new, n = re.subn(r'(database:\n(?:.*\n)*?  id:)[^\n]*',
                         rf'\1 "{db_id}"', text, count=1)
    if n:
        path.write_text(new, encoding="utf-8")
    return bool(n)


def main():
    print("\nNotion 보고서 DB 생성\n" + "─" * 52)

    # notion.yaml 에는 id 키가 두 번 나온다(parent_page, database).
    # 단순 키 검색으로는 앞엣것만 잡히므로 블록을 지정해 파싱한다.
    text = (nl.ROOT / "config" / "notion.yaml").read_text(encoding="utf-8")

    m = re.search(r'parent_page:\s*\n\s*id:\s*"([^"]+)"', text)
    if not m:
        nl.fail("config/notion.yaml 에서 parent_page.id 를 읽지 못했다")
        return 1
    parent_id = m.group(1)

    m = re.search(r'database:\s*\n\s*id:\s*(?:"([^"]+)"|null)', text)
    existing = m.group(1) if m and m.group(1) else None

    if existing:
        nl.info(f"config 에 이미 DB id 가 있다: {existing}")
        try:
            db = nl.call("GET", f"/databases/{existing}")
            nl.ok("기존 DB 가 살아 있다 — 새로 만들지 않는다")
            print(f"\n  {nl.page_url(db['id'])}\n")
            return 0
        except nl.NotionError as e:
            nl.info(f"기존 DB 접근 불가 ({e.status}) — 새로 만든다")

    nl.ok(f"상위 페이지: {parent_id}")

    # 1단계 — Relation 을 뺀 나머지로 생성
    try:
        db = nl.call("POST", "/databases", {
            "parent": {"type": "page_id", "page_id": parent_id},
            "title": [nl.rt("AI 이슈 보고서")],
            "description": [nl.rt("임계값을 넘은 AI 사건의 한글 심층 보고서. 자동 발행됨.")],
            "properties": PROPERTIES,
        })
    except nl.NotionError as e:
        nl.fail(f"DB 생성 실패 ({e.status}): {e.message}")
        if e.status == 403:
            print("\n  통합을 편집 권한으로 연결했는지 확인할 것.")
        return 1

    db_id = db["id"]
    nl.ok(f"DB 생성됨 — {len(PROPERTIES)}개 속성")

    # 2단계 — 자기 참조 Relation 추가
    try:
        db = nl.call("PATCH", f"/databases/{db_id}", {
            "properties": {
                RELATION_PROP: {
                    "relation": {
                        "database_id": db_id,
                        "type": "dual_property",
                        "dual_property": {},
                    }
                }
            }
        })
        nl.ok(f"'{RELATION_PROP}' 자기 참조 Relation 추가됨")
    except nl.NotionError as e:
        nl.fail(f"Relation 추가 실패 ({e.status}): {e.message}")
        nl.info("DB 는 만들어졌다. Relation 만 Notion UI 에서 수동 추가하면 된다.")
        record_db_id(db_id)
        return 1

    # 3단계 — Notion 이 자동 생성한 역방향 속성 이름 정리
    synced_name = None
    for name, prop in db.get("properties", {}).items():
        if prop.get("type") == "relation" and name != RELATION_PROP:
            if prop["relation"].get("database_id", "").replace("-", "") == db_id.replace("-", ""):
                synced_name = name
                break
    if synced_name and synced_name != SYNCED_PROP:
        try:
            nl.call("PATCH", f"/databases/{db_id}",
                    {"properties": {synced_name: {"name": SYNCED_PROP}}})
            nl.ok(f"역방향 속성 이름 정리: '{synced_name}' → '{SYNCED_PROP}'")
        except nl.NotionError as e:
            nl.info(f"이름 정리 실패 — '{synced_name}' 그대로 사용 ({e.message})")
    elif synced_name:
        nl.ok(f"역방향 속성 '{SYNCED_PROP}' 확인됨")

    # 기록
    if record_db_id(db_id):
        nl.ok("config/notion.yaml 에 database.id 기록됨")
    else:
        nl.info(f"config 자동 기록 실패 — 수동으로 넣을 것: {db_id}")

    print("─" * 52)
    print(f"완료.  {nl.page_url(db_id)}")
    print("\n다음:  python scripts/preview_notion.py\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
