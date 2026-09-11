#!/usr/bin/env python3
"""발행 경로를 실제 데이터로 끝까지 시험한다.

    python scripts/publish_test.py --dry          # 발행 없이 블록만 확인
    python scripts/publish_test.py --limit 1      # 실제로 1건 발행
    python scripts/publish_test.py --cleanup      # 시험 발행분 삭제

LLM 을 쓰지 않는다 — 본문은 report_stub 이 수집 요약으로 만든다.
제목에 [시험] 표식이 붙어 나중에 골라 지울 수 있다.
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

from tracker import config, notion as nl                      # noqa: E402
from tracker.collectors import community, papers, rss         # noqa: E402
from tracker.pipeline import (cluster, normalize, publish,     # noqa: E402
                              report_stub, score)

MARK = "[시험] "

ap = argparse.ArgumentParser()
ap.add_argument("--days", type=int, default=7)
ap.add_argument("--papers", type=int, default=100)
ap.add_argument("--limit", type=int, default=1, help="발행할 최대 건수")
ap.add_argument("--dry", action="store_true", help="발행하지 않고 블록만 확인")
ap.add_argument("--cleanup", action="store_true", help="시험 발행분 삭제")
args = ap.parse_args()


def cleanup():
    text = (config.ROOT / "config" / "notion.yaml").read_text(encoding="utf-8")
    db_id = re.search(r'database:\s*\n\s*id:\s*"([^"]+)"', text).group(1)
    res = nl.call("POST", "/databases/{}/query".format(db_id), {"page_size": 100})
    n = 0
    for page in res.get("results", []):
        title = "".join(t.get("plain_text", "")
                        for t in page["properties"]["제목"]["title"])
        if MARK.strip() in title:
            nl.call("PATCH", "/pages/{}".format(page["id"]), {"archived": True})
            print("  삭제: {}".format(title[:56]))
            n += 1
    print("\n{}건 정리됨.\n".format(n))
    return 0


if args.cleanup:
    sys.exit(cleanup())

print("\n수집 중…")
items = []
for klass in ("official", "news", "blogs"):
    got, _ = rss.collect(klass, args.days)
    items += got
got, _ = papers.collect(args.days, args.papers)
items += got
got, _, eng = community.collect(args.days)
items += got

items, _ = normalize.dedupe(items)
clusters, _ = cluster.build(items)
results = score.score_all(clusters, eng)
published = sorted([r for r in results if r.published],
                   key=lambda r: -r.score)

print("발행 판정 {}건 · 이번 시험 대상 {}건\n".format(
    len(published), min(args.limit, len(published))))

for scored in published[:args.limit]:
    body = report_stub.build(scored)
    print("─" * 64)
    print("  {}  ({}점 · {})".format(
        scored.cluster.title[:48], round(scored.score, 1), scored.published_by))
    for heading, paragraphs in body:
        print("    ## {}".format(heading))
        for p in paragraphs[:2]:
            print("       {}".format(str(p)[:72]))

    if args.dry:
        blocks = ([publish.status_callout(scored)]
                  + [publish.score_chart(scored.vars)]
                  + [nl.divider()]
                  + publish.body_blocks(body)
                  + publish.source_blocks(scored.cluster))
        print("    → 블록 {}개 생성 (발행하지 않음)".format(len(blocks)))
        continue

    page_id = publish.publish_original(scored, body, title_prefix=MARK)
    ledger = publish.load_ledger()
    ledger[scored.cluster.id] = {
        "page_id": page_id,
        "title": scored.cluster.title,
        "score": round(scored.score, 1),
        "followups": [],
    }
    publish.save_ledger(ledger)
    print("    → 발행됨  {}".format(nl.page_url(page_id)))

print("─" * 64)
if args.dry:
    print("\n--dry 모드였다. 실제 발행: --limit 1\n")
else:
    print("\n정리:  python scripts/publish_test.py --cleanup\n")
