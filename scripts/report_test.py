#!/usr/bin/env python3
"""실제 데이터로 한글 심층 보고서를 생성해 본다 — LLM 을 쓰는 첫 경로.

    python scripts/report_test.py                  # 최고 점수 1건, 화면 출력
    python scripts/report_test.py --n 2            # 상위 2건
    python scripts/report_test.py --publish        # Notion 에 [시험] 표식으로 발행
    python scripts/report_test.py --cleanup        # 시험 발행분 삭제

수집 → 채점 → 본문 추출 → LLM → (발행). provider 는 config/report.yaml.
"""

import argparse
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

from tracker import config, llm, notion as nl                    # noqa: E402
from tracker.collectors import community, index_poller, papers, rss  # noqa: E402
from tracker.pipeline import (cluster, extract, normalize, publish,  # noqa: E402
                              report, score)

MARK = "[시험] "

ap = argparse.ArgumentParser()
ap.add_argument("--n", type=int, default=1, help="상위 몇 건")
ap.add_argument("--days", type=int, default=7)
ap.add_argument("--publish", action="store_true")
ap.add_argument("--cleanup", action="store_true")
ap.add_argument("--match", default="", help="제목에 이 문자열이 든 사건만")
args = ap.parse_args()

nl.load_env()


def cleanup():
    text = (config.ROOT / "config" / "notion.yaml").read_text(encoding="utf-8")
    db_id = re.search(r'database:\s*\n\s*id:\s*"([^"]+)"', text).group(1)
    res = nl.call("POST", "/databases/{}/query".format(db_id), {"page_size": 100})
    n = 0
    for page in res.get("results", []):
        title = "".join(t.get("plain_text", "") for t in page["properties"]["제목"]["title"])
        if MARK.strip() in title:
            nl.call("PATCH", "/pages/{}".format(page["id"]), {"archived": True})
            print("  삭제: {}".format(title[:56]))
            n += 1
    print("\n{}건 정리됨.\n".format(n))


if args.cleanup:
    cleanup()
    sys.exit(0)

cfg = config.report().get("llm") or {}
print("\nLLM: {} / {}".format(cfg.get("provider"),
                              " > ".join(cfg.get("models") or [cfg.get("model") or "?"])))

print("수집·채점 중…")
items = []
for klass in ("official", "news", "blogs"):
    got, _ = rss.collect(klass, args.days)
    items += got
got, _ = index_poller.collect()
items += got
got, _ = papers.collect(args.days, 100)
items += got
got, _, eng = community.collect(args.days)
items += got
items, _ = normalize.dedupe(items)
clusters, _ = cluster.build(items)
results = score.score_all(clusters, eng)
published = sorted([r for r in results if r.published], key=lambda r: -r.score)
if args.match:
    published = [r for r in published if args.match.lower() in r.cluster.title.lower()]
print("발행 판정 {}건 → 상위 {}건 시험\n".format(len(published), args.n))

for scored in published[:args.n]:
    c = scored.cluster
    print("═" * 66)
    print("{}  ({}점 · {}곳 · {})".format(c.title[:56], round(scored.score, 1),
                                          c.n_sources_raw, scored.published_by))
    print("─" * 66)

    t0 = time.perf_counter()
    bodies = extract.extract_cluster(c)
    for item, text, note in bodies:
        print("  본문  [{}] {}자  {}".format(item.source_key, len(text), note))
    t1 = time.perf_counter()

    try:
        result = report.build(scored, bodies)
        sections, tldr = result["sections"], result["tldr"]
    except llm.LLMError as e:
        print("\n  LLM 실패 [{}]: {}\n".format(e.status, e.message))
        continue
    t2 = time.perf_counter()
    print("  추출 {:.1f}s · 생성 {:.1f}s · 응답 모델 {}\n".format(
        t1 - t0, t2 - t1, llm.last_model))

    if tldr:
        print("TL;DR  {}\n".format(tldr))
    for heading, paragraphs in sections:
        print("## {}".format(heading))
        for p in paragraphs:
            body = p[1] if isinstance(p, tuple) else p
            print("   " + body.replace("\n", "\n   "))
        print()
    total = sum(len(p[1] if isinstance(p, tuple) else p) for _h, ps in sections for p in ps)
    print("  본문 {}자".format(total))

    if args.publish:
        page_id = publish.publish_original(scored, result, title_prefix=MARK)
        print("  → 발행됨  {}".format(nl.page_url(page_id)))

print("═" * 66)
if args.publish:
    print("\n정리:  python scripts/report_test.py --cleanup\n")
