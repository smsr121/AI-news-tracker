#!/usr/bin/env python3
"""이미 발행된 보고서를 현재 프롬프트·레이아웃으로 다시 만들어 교체한다.

    python scripts/republish.py              # 대상만 보여준다
    python scripts/republish.py --go         # 실제로 교체

프롬프트나 레이아웃을 바꾼 뒤 옛 페이지를 새 형식으로 맞출 때 쓴다.
옛 페이지는 휴지통으로 보내고(archived), 이력의 page_id 를 새것으로 바꾼다.
후속이 달린 원본은 건너뛴다 — 후속의 관련 사건 링크가 끊긴다.

사건은 이력의 URL 과 현재 클러스터의 URL 겹침으로 찾는다. 지금 임계값을
못 넘는 사건이라도 이미 발행됐던 것이니 그대로 다시 만든다.
"""

import argparse
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

from tracker import llm, notion as nl                                # noqa: E402
from tracker.collectors import community, index_poller, papers, rss  # noqa: E402
from tracker.pipeline import (cluster, extract, normalize, publish,  # noqa: E402
                              report, score)

KST = timezone(timedelta(hours=9))

ap = argparse.ArgumentParser()
ap.add_argument("--go", action="store_true", help="실제로 교체한다")
ap.add_argument("--days", type=int, default=10)
args = ap.parse_args()

nl.load_env()
ledger = publish.load_ledger()
if not ledger:
    print("발행 이력이 비어 있다.")
    sys.exit(0)

print("\n수집·채점 중…")
items = []
for klass in ("official", "news", "blogs"):
    items += rss.collect(klass, args.days)[0]
items += index_poller.collect()[0]
items += papers.collect(args.days, 200)[0]
got, _, eng = community.collect(args.days)
items += got
items, _ = normalize.dedupe(items)
clusters, _ = cluster.build(items)
results = score.score_all(clusters, eng)


def find(entry):
    urls = set(entry.get("urls", []))
    best, overlap = None, 0
    for r in results:
        n = len(urls & {i.url_canonical for i in r.cluster.items})
        if n > overlap:
            best, overlap = r, n
    return best


print("\n{:>6}  {:5}  제목".format("점수", "겹침"))
print("-" * 70)
plan = []
for cid, entry in ledger.items():
    if entry.get("followups"):
        print("  건너뜀 (후속 있음)  {}".format(entry["title"][:50]))
        continue
    r = find(entry)
    if r is None:
        print("  못 찾음 (수집 창 밖)  {}".format(entry["title"][:50]))
        continue
    print("  {:5.1f}  {:5}  {}".format(r.score, len(set(entry["urls"]) & {i.url_canonical for i in r.cluster.items}),
                                     entry["title"][:50]))
    plan.append((cid, entry, r))

if not args.go:
    print("\n{}건 교체 가능. 실제로 하려면 --go\n".format(len(plan)))
    sys.exit(0)

print()
for cid, entry, scored in plan:
    t0 = time.perf_counter()
    try:
        bodies = extract.extract_cluster(scored.cluster)
        rep = report.build(scored, bodies)
        new_id = publish.publish_original(scored, rep)
    except (llm.LLMError, nl.NotionError) as e:
        print("  실패  {}  — {}".format(entry["title"][:40], str(e)[:80]))
        continue
    old_id = entry["page_id"]
    try:
        nl.call("PATCH", "/pages/{}".format(old_id), {"archived": True})
    except nl.NotionError as e:
        print("  옛 페이지 보관 실패 (새 페이지는 만들어짐): {}".format(e))
    # 발행일은 원래 날짜를 지킨다 — 다시 만든 날이 아니라 사건이 올라온 날
    orig = datetime.fromisoformat(entry["published_at"])
    nl.call("PATCH", "/pages/{}".format(new_id), {"properties": dict(
        {"발행일": {"date": {"start": entry["published_at"]}}}, **publish.period_props(orig))})
    entry["page_id"] = new_id
    entry["tldr"] = rep.get("tldr", "")
    entry["title_en"] = entry.get("title_en") or entry["title"]
    entry["title"] = (rep.get("title") or entry["title"])[:190]
    entry["score"] = round(scored.score, 1)
    entry["urls"] = sorted(set(entry["urls"]) | {i.url_canonical for i in scored.cluster.items})
    entry["last_activity"] = datetime.now(KST).replace(microsecond=0).isoformat()
    publish.save_ledger(ledger)
    print("  교체  {:.0f}s  {}  {}".format(time.perf_counter() - t0, llm.last_model,
                                         nl.page_url(new_id)))
publish.sort_period_options()
print("\n끝. published.json 이 바뀌었다 — 커밋할 것.\n")
