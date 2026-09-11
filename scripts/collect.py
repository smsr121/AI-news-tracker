#!/usr/bin/env python3
"""수집기를 돌려 무엇이 얼마나 들어오는지 본다.

    python scripts/collect.py official
    python scripts/collect.py official news blogs
    python scripts/collect.py all --days 3

발행은 하지 않는다. 실제 유입량과 실패 지점을 눈으로 확인하기 위한 도구다.
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

from tracker.collectors import rss  # noqa: E402

CLASSES = ["official", "news", "blogs"]

ap = argparse.ArgumentParser()
ap.add_argument("classes", nargs="*", default=["all"])
ap.add_argument("--days", type=int, default=14, help="이 기간 안의 항목만")
ap.add_argument("--show", type=int, default=5, help="클래스별 표본 개수")
args = ap.parse_args()

targets = CLASSES if "all" in args.classes else args.classes
grand = []

for klass in targets:
    print(f"\n=== {klass}")
    items, report = rss.collect(klass, args.days)
    for key, n, note in report:
        mark = "  " if n else "!!"
        print(f"  {mark} {key:22} {n:4}건  {note or ''}")
    print(f"  -- 소계 {len(items)}건")
    if items and args.show:
        print("  최근 항목:")
        for it in sorted(items, key=lambda i: i.published_at or i.fetched_at,
                         reverse=True)[:args.show]:
            when = it.published_at.strftime("%m-%d %H:%M") if it.published_at else "  ?  "
            print(f"     {when}  [{it.source_key}] {it.title[:58]}")
    grand.extend(items)

print(f"\n{'='*60}")
print(f"총 {len(grand)}건 (최근 {args.days}일)")
links = sum(1 for i in grand if i.outbound_links)
print(f"아웃링크가 있는 항목: {links}건 ({links*100//max(1,len(grand))}%)")
