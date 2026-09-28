#!/usr/bin/env python3
"""수집 → 중복 제거 → 클러스터링 → 채점 → (발행). Actions 가 하루 3회 돌리는 진입점.

    python scripts/track.py --days 7               # 화면 출력만
    python scripts/track.py --days 7 --log         # 채점 로그·반응 시계열을 남긴다
    python scripts/track.py --days 7 --log --publish   # + 판정 통과 건을 Notion 에 발행
    python scripts/track.py --publish --dry        # 무엇이 발행될지만 보여준다

--publish 가 없으면 Notion 도 LLM 도 건드리지 않는다. (옛 이름 pipeline_dry.py)
"""

import argparse
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

from tracker import engagement as eng_store                          # noqa: E402
from tracker.collectors import community, index_poller, papers, rss  # noqa: E402
from tracker import config, notion as nl                                     # noqa: E402
from tracker.pipeline import cluster, dispatch, normalize, score  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("--days", type=int, default=7)
ap.add_argument("--papers", type=int, default=200, help="arXiv 최대 건수")
ap.add_argument("--log", action="store_true", help="채점 결과를 로그에 남긴다")
ap.add_argument("--publish", action="store_true", help="판정 통과 건을 보고서로 만들어 Notion 에 발행")
ap.add_argument("--dry", action="store_true", help="--publish 와 함께: 발행 대상만 보여주고 발행하지 않는다")
ap.add_argument("--force", action="store_true", help="발행 이력이 원격보다 뒤처져도 발행한다 (중복 위험)")
args = ap.parse_args()

BAR = "=" * 64

# 주제 판정(T)이 채점 단계에서 LLM 을 쓴다 — 키를 여기서 읽어야 한다.
# 2026-09-28: load_env 가 발행 블록 안에만 있어서 T 가 전부 키워드 폴백으로
# 떨어졌다. 발행하지 않는 실행(로그만)에서도 T 는 계산되어야 한다.
nl.load_env()

# ── 수집 ──────────────────────────────────────────────────────
print("\n" + BAR)
print("수집 (최근 {}일)".format(args.days))
print(BAR)
items = []
for klass in ("official", "news", "blogs"):
    got, rep = rss.collect(klass, args.days)
    empty = [r for r in rep if r[1] == 0]
    print("  {:10} {:5}건   피드 {}개 중 무수확 {}개".format(
        klass, len(got), len(rep), len(empty)))
    items += got

got, rep = index_poller.collect()
notes = [r[2] for r in rep if r[2]]
print("  {:10} {:5}건   {}".format("index", len(got), " / ".join(notes)[:60]))
items += got

got, rep = papers.collect(args.days, args.papers)
print("  {:10} {:5}건   {}".format("papers", len(got), rep[0][2] or ""))
items += got

got, rep, eng = community.collect(args.days)
note = next((r[2] for r in rep if "필터" in r[0]), "")
print("  {:10} {:5}건   {}".format("community", len(got), note))
items += got
print("\n  합계 {}건".format(len(items)))

# ── 중복 제거 ─────────────────────────────────────────────────
print("\n" + BAR)
print("중복 제거")
print(BAR)
items, stats = normalize.dedupe(items)
for k, v in stats.items():
    print("  {:10} {}".format(k, v))

# ── 클러스터링 ────────────────────────────────────────────────
print("\n" + BAR)
print("클러스터링")
print(BAR)
clusters, cstats = cluster.build(items)
for k, v in cstats.items():
    print("  {:14} {}".format(k, v))

print("\n  n_sources_raw 분포 (상한 적용 전)")
for n, cnt in sorted(Counter(c.n_sources_raw for c in clusters).items()):
    print("    {:2}곳  {:5}개  {}".format(n, cnt, "#" * min(50, cnt)))

# ── 채점 ──────────────────────────────────────────────────────
print("\n" + BAR)
print("채점")
print(BAR)
results = score.score_all(clusters, eng, verbose=True)
published = [r for r in results if r.published]
print("  클러스터 {}개 → 발행 {}건\n".format(len(results), len(published)))
print("  {:>6}  {:14} {:12} 제목".format("점수", "사유", "근거"))
print("  " + "-" * 74)
for r in sorted(published, key=lambda r: -r.score):
    print("  {:6.1f}  {:14} {:12} {}".format(
        r.score, str(r.published_by)[:13], str(r.trigger)[:11],
        r.cluster.title[:40]))

if args.log:
    epath, en = eng_store.record(eng)
    print("\n반응 시계열: {}  ({}건 관측 추가)".format(epath, en))
    path, n = score.write_log(results)
    print("\n채점 로그: {}".format(path))
    print("  {}건 기록 (전체 {}개 중 신호 있는 것만 — 백테스트의 재료)".format(
        n, len(results)))
    print("  확인:  python -m tracker.replay --threshold 70")

# ── 발행 ──────────────────────────────────────────────────────
if args.publish:
    print("\n" + BAR)
    print("발행" + ("  (dry — 실제로 만들지 않음)" if args.dry else ""))
    print(BAR)
    # 발행 이력이 원격보다 뒤처졌으면 멈춘다. 2026-09-25 에 이 확인이 없어서
    # Actions 가 이미 발행한 사건을 로컬에서 또 발행했다 (같은 사건 페이지 2장).
    # 이력은 저장소에 있으므로, 뒤처진 이력으로 발행하면 중복이 난다.
    if not args.dry and not args.force:
        import subprocess
        try:
            subprocess.run(["git", "fetch", "-q", "origin", "main"], cwd=str(config.ROOT),
                           timeout=60, check=False)
            behind = subprocess.run(["git", "rev-list", "--count", "HEAD..origin/main"],
                                    cwd=str(config.ROOT), capture_output=True, timeout=30)
            n_behind = int((behind.stdout or b"0").decode().strip() or 0)
        except (OSError, ValueError, subprocess.SubprocessError):
            n_behind = 0            # git 을 못 쓰는 환경이면 막지 않는다
        if n_behind:
            print("\n  중단 — 원격보다 커밋 {}개 뒤처져 있다.".format(n_behind))
            print("  발행 이력(data/published.json)이 낡았으면 같은 사건을 또 발행한다.")
            print("  먼저:  git pull --rebase origin main")
            print("  그래도 발행하려면:  --force\n")
            sys.exit(3)

    n_orig, n_fu, n_fail = dispatch.run(results, dry=args.dry)
    print("\n  원본 {}건 · 후속 {}건 · 실패 {}건".format(n_orig, n_fu, n_fail))
    if n_fail:
        sys.exit(2)          # Actions 가 빨간불을 켜되, 로그 커밋 단계는 always() 로 진행한다
