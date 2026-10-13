#!/usr/bin/env python3
"""이미 올라간 변경사항 행에 「이전 → 이후」를 채운다.

    python scripts/changes_backfill.py            # 대상만 보여준다
    python scripts/changes_backfill.py --go       # 채운다

원문(영어)을 속성에 저장해 둔 덕에 다시 긁지 않고 LLM 으로만 채울 수 있다.
그래서 원문을 저장한다 — 요약 방식을 바꿀 때마다 수집을 다시 하지 않기 위해서.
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

from tracker import config, llm, notion as nl   # noqa: E402

BATCH = 12          # LLM 한 번에 묻는 건수

ap = argparse.ArgumentParser()
ap.add_argument("--go", action="store_true", help="실제로 채운다")
args = ap.parse_args()

nl.load_env()
CDB = re.search(r'changes_database:\s*\n\s*id:\s*"([^"]+)"',
                (config.ROOT / "config" / "notion.yaml").read_text(encoding="utf-8")).group(1)


def text_of(prop):
    return "".join(x.get("plain_text", "") for x in (prop or {}).get("rich_text", []))


rows, cursor = [], None
while True:
    payload = {"page_size": 100}
    if cursor:
        payload["start_cursor"] = cursor
    res = nl.call("POST", "/databases/{}/query".format(CDB), payload)
    for p in res["results"]:
        pr = p["properties"]
        before = text_of(pr.get("이전"))
        if before and before != "—":
            continue                     # 이미 채워져 있다
        raw = text_of(pr.get("원문"))
        if not raw:
            continue
        rows.append({
            "id": p["id"],
            "title": "".join(x["plain_text"] for x in pr["제목"]["title"]),
            "product": (pr["제품"]["select"] or {}).get("name", ""),
            "raw": raw,
        })
    if not res.get("has_more"):
        break
    cursor = res["next_cursor"]

print("\n채울 대상 {}건".format(len(rows)))
if not rows:
    print()
    sys.exit(0)

SYSTEM = "\n".join([
    "각 변경사항의 '변경 전'과 '변경 후' 상태를 뽑는다. 보는 사람이 무엇이 달라졌는지",
    "한눈에 비교할 수 있게 하는 것이 목적이다.",
    "",
    '  "before" — 변경 전 상태. 25자 이내.',
    '             원문에 적혀 있으면 그대로 (예: "$0.20/백만 토큰", "4단계", "gemini-3.7-flash").',
    '             새로 생긴 기능이라 전 상태가 없으면 "없음".',
    "             원문만으로 알 수 없으면 빈 문자열. 추측해서 적지 않는다.",
    '  "after"  — 변경 후 상태. 같은 기준, 25자 이내.',
    "",
    "before 와 after 는 같은 축을 재야 한다 — 가격이면 둘 다 가격, 모델 ID 면 둘 다 모델 ID.",
    "한쪽만 단위가 다르면 비교가 되지 않는다.",
    "제품명·모델 ID·API 이름·숫자·단위는 원문 그대로 쓴다. 영어 일반 단어(five, beta 등)는 한국어로 옮긴다.",
    "",
    'JSON 으로만 답한다: {"1": {"before": "...", "after": "..."}, "2": ...}',
])

filled = 0
for start in range(0, len(rows), BATCH):
    chunk = rows[start:start + BATCH]
    lines = ["{}. [{}] {}\n   {}".format(i, r["product"], r["title"], r["raw"][:700])
             for i, r in enumerate(chunk, 1)]
    try:
        data = llm.generate_json(SYSTEM, "\n\n".join(lines))
    except llm.LLMError as e:
        print("  LLM 실패 — 이 묶음 건너뜀: {}".format(str(e)[:70]))
        continue
    if not isinstance(data, dict):
        continue
    for i, r in enumerate(chunk, 1):
        got = data.get(str(i)) if isinstance(data.get(str(i)), dict) else {}
        before = (got.get("before") or "").strip()[:80] or "—"
        after = (got.get("after") or "").strip()[:80] or "—"
        print("  {:9} {:28} {} → {}".format(r["product"], r["title"][:26], before[:26], after[:26]))
        if args.go:
            nl.call("PATCH", "/pages/{}".format(r["id"]), {"properties": {
                "이전": {"rich_text": [nl.rt(before)]},
                "이후": {"rich_text": [nl.rt(after)]},
            }})
        filled += 1

print("\n{}건 {}\n".format(filled, "채웠다" if args.go else "— 실제로 채우려면 --go"))
