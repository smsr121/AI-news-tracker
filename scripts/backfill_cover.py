#!/usr/bin/env python3
"""이미 발행된 원본 페이지의 `커버` 파일 속성을 채운다 (일회성).

    python scripts/backfill_cover.py

`커버` 속성은 2026-09-21 에 추가됐다 — 허브 갤러리 카드가 이 속성을 미리보기로
쓴다. 그 전에 발행된 페이지는 페이지 커버만 있고 속성이 비어 있으므로
점수를 읽어 같은 띠를 다시 그려 넣는다.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
from tracker import notion as nl                     # noqa: E402
from tracker.pipeline import publish                 # noqa: E402

db = publish._database_id()
res = nl.call("POST", f"/databases/{db}/query", {"page_size": 100, "filter": {
    "property": "유형", "select": {"equals": "원본"}}})
n = 0
for page in res.get("results", []):
    props = page["properties"]
    if props.get("커버", {}).get("files"):
        continue
    score = props["점수"]["number"] or 0
    _page_cover, cover_prop = publish.cover_props(score)
    nl.call("PATCH", f"/pages/{page['id']}", {"properties": {"커버": cover_prop}})
    title = "".join(t["plain_text"] for t in props["제목"]["title"])
    nl.ok(f"{score:5.1f}  {title[:50]}")
    n += 1
print(f"{n}건 채움.")
