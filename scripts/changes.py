#!/usr/bin/env python3
"""변경 로그를 훑어 「내 도구 변경사항」 DB 에 올린다.

    python scripts/changes.py                    # 새 항목만 보여준다 (발행 안 함)
    python scripts/changes.py --publish          # 발행
    python scripts/changes.py --backfill 14      # 첫 실행에서 최근 14일치도 포함
    python scripts/changes.py --state            # 지금 추적 중인 상태만 본다

보고서 파이프라인(track.py)과 완전히 분리돼 있다. 채점하지 않고, 사건으로
묶지도 않는다 — 변경 로그 항목 하나가 DB 한 행이다.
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

from tracker import notion as nl                     # noqa: E402
from tracker.collectors import changelog, releases_sh  # noqa: E402
from tracker.pipeline import changes                 # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("--publish", action="store_true", help="Notion 에 발행")
ap.add_argument("--backfill", type=int, default=0, metavar="N",
                help="첫 실행에서 최근 N일 항목도 발행 대상에 넣는다")
ap.add_argument("--state", action="store_true", help="추적 상태만 보여준다")
args = ap.parse_args()

nl.load_env()
BAR = "=" * 64

if args.state:
    state = changelog.load_state()
    if not state:
        print("\n아직 아무것도 추적하지 않는다. 한 번 돌리면 시드된다.\n")
        sys.exit(0)
    print("\n추적 상태")
    for key, v in sorted(state.items()):
        print("  {:16} 항목 {:>3}개 · 지문 {:>3}개".format(
            key, v.get("last_count", 0), len(v.get("seen") or [])))
    print()
    sys.exit(0)

print("\n" + BAR)
print("변경 로그 수집" + ("  (백필 {}일)".format(args.backfill) if args.backfill else ""))
print(BAR)
# releases.sh 가 주 수집기다. 옛 직접 수집기는 설정에서 꺼져 있으면 조용히 0건.
items, report = releases_sh.collect(backfill_days=args.backfill, commit_state=args.publish)
old_items, old_report = changelog.collect(backfill_days=args.backfill, commit_state=args.publish)
items += old_items
report += old_report
for key, n, note in report:
    print("  {:16} {:>2}건  {}".format(key, n, note or ""))

if not items:
    print("\n새 항목이 없다.\n")
    sys.exit(0)

print("\n" + BAR)
print("정리 중 — {}건".format(len(items)))
print(BAR)
changes.summarize(items)

print("\n{:9} {:9} {:10} 제목".format("제품", "종류", "영향"))
print("-" * 64)
n = changes.publish_items(items, dry=not args.publish)
print("\n{}건 {}\n".format(n, "발행됨" if args.publish else "— 발행하려면 --publish"))
