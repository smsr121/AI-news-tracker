#!/usr/bin/env python3
"""기존 행의 연·월·주차·주 를 지금 규칙으로 다시 채운다.

    python scripts/refile.py              # 바뀌는 것만 보여준다
    python scripts/refile.py --go         # 실제로 채운다

LLM 을 쓰지 않는다 — 날짜만 보고 계산한다 (publish.period_props).
분류 규칙을 바꿀 때마다 돌리면 과거 데이터가 새 규칙으로 맞춰진다.

`스크랩`·`스크랩 메모` 는 **절대 건드리지 않는다.** 사용자가 채우는 칸이고,
자동 경로가 손대면 재정리 한 번에 날아간다.
"""

import argparse
import re
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

from tracker import config, notion as nl            # noqa: E402
from tracker.pipeline import publish                 # noqa: E402

CONF = (config.ROOT / "config" / "notion.yaml").read_text(encoding="utf-8")
TARGETS = [
    ("보고서", re.search(r'(?<!changes_)database:\s*\n\s*id:\s*"([^"]+)"', CONF).group(1), "발행일"),
    ("변경사항", re.search(r'changes_database:\s*\n\s*id:\s*"([^"]+)"', CONF).group(1), "날짜"),
]

ap = argparse.ArgumentParser()
ap.add_argument("--go", action="store_true", help="실제로 채운다")
args = ap.parse_args()

nl.load_env()
KEYS = ("연", "월", "주차", "주")
total_changed = 0

for label, db_id, date_prop in TARGETS:
    rows, cursor = [], None
    while True:
        payload = {"page_size": 100}
        if cursor:
            payload["start_cursor"] = cursor
        res = nl.call("POST", "/databases/{}/query".format(db_id), payload)
        rows += res["results"]
        if not res.get("has_more"):
            break
        cursor = res["next_cursor"]

    print("\n■ {} — {}건".format(label, len(rows)))
    changed = 0
    for p in rows:
        pr = p["properties"]
        when_raw = (pr.get(date_prop) or {}).get("date") or {}
        if not when_raw.get("start"):
            continue
        when = datetime.fromisoformat(when_raw["start"].replace("Z", "+00:00"))
        want = publish.period_props(when)
        now = {k: ((pr.get(k) or {}).get("select") or {}).get("name") for k in KEYS}
        diff = {k: v for k, v in want.items()
                if now.get(k) != v["select"]["name"]}
        if not diff:
            continue
        title = "".join(x["plain_text"] for x in pr["제목"]["title"])[:34]
        print("  {:36} {}".format(
            title,
            " · ".join("{}: {} → {}".format(k, now.get(k) or "—", v["select"]["name"])
                       for k, v in diff.items())))
        if args.go:
            nl.call("PATCH", "/pages/{}".format(p["id"]), {"properties": diff})
        changed += 1
    print("  {}건 {}".format(changed, "채움" if args.go else "변경 예정"))
    total_changed += changed
    if args.go and changed:
        publish.sort_period_options(db_id)

print("\n합계 {}건 {}\n".format(total_changed, "채웠다" if args.go else "— 실제로 하려면 --go"))
