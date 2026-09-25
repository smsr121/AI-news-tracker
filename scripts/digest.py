#!/usr/bin/env python3
"""주간 다이제스트를 만들고 (선택적으로) Notion 에 발행한다.

    python scripts/digest.py                 # 화면에만 출력
    python scripts/digest.py --publish       # Notion 에 발행
    python scripts/digest.py --days 14       # 기간 조정

수집하지 않는다. 이미 쌓인 채점 로그만 읽는다. LLM 도 쓰지 않는다.
매주 금요일 저녁 GitHub Actions 가 --publish 로 돌린다 (digest.yml).
"""

import argparse
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

from tracker import config, notion as nl              # noqa: E402
from tracker.pipeline import digest, publish          # noqa: E402

KST = timezone(timedelta(hours=9))

ap = argparse.ArgumentParser()
ap.add_argument("--days", type=int, default=7)
ap.add_argument("--until", default=None, help="창의 마지막 날 YYYY-MM-DD (지난 주를 다시 만들 때)")
ap.add_argument("--publish", action="store_true", help="Notion 에 발행")
ap.add_argument("--replace", action="store_true", help="같은 제목이 있으면 휴지통으로 보내고 다시 발행")
args = ap.parse_args()

nl.load_env()
until = datetime.strptime(args.until, "%Y-%m-%d").date() if args.until else None
d = digest.build(args.days, until)
print("한 줄 설명 생성 중…")
digest.describe(d)
title = digest.title_for(d)
total = sum(len(items) for _n, items in d["sections"])

print("\n{}  —  {}건".format(title, total))
print("─" * 64)
for name, items in d["sections"]:
    print("\n## {} ({}건)".format(name, len(items)))
    for it in items:
        print("  · {}".format((it.get("title_ko") or it["title"])[:70]))
        if it.get("desc"):
            print("      {}".format(it["desc"]))
        print("      {}  ·  {}".format(it["why"], ", ".join(it["sources"][:3])))
print("─" * 64)
print("후보 총계: 출시 {launch} · 논의 {talk} · 확산 {spread} · 점수 {near}".format(**d["counts"]))

if not args.publish:
    print("\n발행하지 않았다. 발행: --publish\n")
    sys.exit(0)

# ── Notion 발행 ───────────────────────────────────────────────
text = (config.ROOT / "config" / "notion.yaml").read_text(encoding="utf-8")
m = re.search(r'database:\s*\n\s*id:\s*"([^"]+)"', text)
if not m:
    print("config/notion.yaml 에 database.id 가 없다.")
    sys.exit(1)
db_id = m.group(1)

# 같은 제목이 이미 있으면 새로 만들지 않고 알려준다 — 같은 주에 두 번 돌아도 안전
res = nl.call("POST", "/databases/{}/query".format(db_id), {
    "filter": {"property": "제목", "title": {"equals": title}},
    "page_size": 1,
})
if res.get("results"):
    if not args.replace:
        print("\n이미 발행됨: {}\n".format(nl.page_url(res["results"][0]["id"])))
        sys.exit(0)
    nl.call("PATCH", "/pages/{}".format(res["results"][0]["id"]), {"archived": True})
    print("옛 다이제스트를 휴지통으로 보냈다.")

now = datetime.now(KST).replace(microsecond=0)
page = nl.call("POST", "/pages", {
    "parent": {"database_id": db_id},
    "properties": {
        "제목": {"title": [nl.rt(title)]},
        "발행일": {"date": {"start": now.isoformat()}},
        "최종 활동일": {"date": {"start": now.isoformat()}},
        "유형": {"select": {"name": "다이제스트"}},
        "출처 수": {"number": total},
        **publish.period_props(now),
    },
    "children": digest.render_blocks(d)[:100],
})
publish.sort_period_options()
print("\n발행됨: {}\n".format(nl.page_url(page["id"])))
