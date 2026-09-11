#!/usr/bin/env python3
"""수집 → 중복 제거 → 클러스터링을 끝까지 돌려 분포를 본다.

    python scripts/pipeline_dry.py --days 7

발행하지 않는다. n_sources 분포를 눈으로 확인해 임계값을 판단하기 위한 도구다.
"""
import argparse, sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
for _s in (sys.stdout, sys.stderr):
    try: _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception: pass

from tracker.collectors import rss, papers, community
from tracker.pipeline import normalize, cluster

ap = argparse.ArgumentParser()
ap.add_argument("--days", type=int, default=7)
ap.add_argument("--papers", type=int, default=200, help="arXiv 최대 건수")
ap.add_argument("--top", type=int, default=12)
args = ap.parse_args()

print(f"\n{'='*64}\n수집 (최근 {args.days}일)\n{'='*64}")
items = []
for klass in ("official", "news", "blogs"):
    got, rep = rss.collect(klass, args.days)
    bad = [r for r in rep if r[1] == 0]
    print(f"  {klass:10} {len(got):5}건   피드 {len(rep)}개 중 무수확 {len(bad)}개")
    items += got

got, rep = papers.collect(args.days, args.papers)
print(f"  {'papers':10} {len(got):5}건   {rep[0][2] or ''}")
items += got

got, rep, eng = community.collect(args.days)
print(f"  {'community':10} {len(got):5}건   질의 {len(rep)}개")
items += got

print(f"\n  합계 {len(items)}건")

print(f"\n{'='*64}\n중복 제거\n{'='*64}")
items, stats = normalize.dedupe(items)
for k, v in stats.items():
    print(f"  {k:10} {v}")

print(f"\n{'='*64}\n클러스터링\n{'='*64}")
clusters, cstats = cluster.build(items)
for k, v in cstats.items():
    print(f"  {k:14} {v}")

print(f"\n  n_sources_raw 분포 (상한 적용 전)")
dist = Counter(c.n_sources_raw for c in clusters)
for n in sorted(dist):
    bar = "#" * min(50, dist[n])
    print(f"    {n:2}곳  {dist[n]:5}개  {bar}")

print(f"\n  n_sources 분포 (클래스 상한 적용 후 — D 계산에 쓰는 값)")
dist2 = Counter(c.n_sources() for c in clusters)
for n in sorted(dist2):
    print(f"    {n:2}곳  {dist2[n]:5}개")

multi = sorted([c for c in clusters if c.n_sources_raw > 1],
               key=lambda c: -c.n_sources_raw)
print(f"\n{'='*64}\n여러 소스가 다룬 사건 상위 {args.top}\n{'='*64}")
if not multi:
    print("  없음 — 묶인 사건이 하나도 없다")
for c in multi[:args.top]:
    print(f"\n  [{c.n_sources_raw}곳 → 상한 후 {c.n_sources()}] {c.title[:66]}")
    print(f"     tier={c.best_tier}  소스: {', '.join(sorted(c.source_keys))}")
