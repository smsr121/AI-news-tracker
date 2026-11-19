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
ap.add_argument("--all", action="store_true",
                help="이전/이후가 이미 있어도 다시 — 설명(본문)을 채울 때 쓴다")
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
        if not args.all and before and before != "—":
            continue                     # 이미 채워져 있다 (--all 이면 설명까지 다시)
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
    '  "detail" — 무엇이 어떻게 바뀌었는지 2~3문장. **이전에는 어땠는지부터 쓴다.**',
    '             "이전에는 ~했다. 이제는 ~한다." 꼴로 대비가 드러나게.',
    "             마지막 문장에 쓰는 사람에게 무슨 뜻인지 한 줄. 원문에 없는 것은 지어내지 않는다.",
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
    'JSON 으로만 답한다: {"1": {"before": "...", "after": "...", "detail": "..."}, "2": ...}',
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
        detail = (got.get("detail") or "").strip()[:900]
        print("  {:9} {:26} {} → {}".format(r["product"], r["title"][:24], before[:22], after[:24]))
        if detail:
            print("            {}".format(detail[:88]))
        if args.go:
            nl.call("PATCH", "/pages/{}".format(r["id"]), {"properties": {
                "이전": {"rich_text": [nl.rt(before)]},
                "이후": {"rich_text": [nl.rt(after)]},
            }})
            # 페이지 본문 — 이미 내용이 있으면 건드리지 않는다
            kids = nl.call("GET", "/blocks/{}/children?page_size=3".format(r["id"])).get("results", [])
            if not kids:
                children = []
                if detail:
                    children.append(nl.paragraph(nl.rt(detail)))
                children.append(nl.paragraph(
                    nl.rt("이전  ", color="gray"), nl.rt(before),
                    nl.rt("   →   ", color="gray"), nl.rt(after, bold=True)))
                children += [nl.divider(), nl.paragraph(nl.rt("원문", color="gray")),
                             nl.quote(r["raw"][:1900])]
                nl.call("PATCH", "/blocks/{}/children".format(r["id"]), {"children": children})
        filled += 1

print("\n{}건 {}\n".format(filled, "채웠다" if args.go else "— 실제로 채우려면 --go"))
