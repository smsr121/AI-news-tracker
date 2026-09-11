"""백테스트 — 저장된 채점 로그로 "설정이 달랐다면?" 을 되돌려본다.

    python -m tracker.replay --threshold 70 --since 30d
    python -m tracker.replay --formula "100*(0.65*D + 0.15*P + 0.20*V)"
    python -m tracker.replay --bypass "hn_points >= 1000"

**네트워크도 LLM 도 쓰지 않는다.** 이미 저장된 로그의 변수값을 다시
계산할 뿐이라 1초면 끝나고 돈도 안 든다. 임계값을 열 번 바꿔가며
비교해도 공짜다.

이것이 "나중에 고칠 때 쉽게, 토큰 소모량을 최소화하며" 라는 요구의
실현 수단이다. 이게 없으면 설정을 바꿀 때마다 수집부터 다시 돌려야 한다.
"""

import argparse
import json
import re
import sys
from datetime import datetime, timedelta, timezone

from .. import config
from ..expr import ExprError, evaluate

# Windows 콘솔 기본 코드페이지에서 한글이 깨진다.
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


def load(since_days=30):
    """채점 로그를 읽는다. 같은 클러스터가 여러 번 기록됐으면 최신 것만."""
    cfg = config.scoring().get("logging") or {}
    pattern = cfg.get("path", "logs/scores/{date}.jsonl")
    log_dir = (config.ROOT / pattern.format(date="x")).parent
    if not log_dir.exists():
        return []

    cutoff = datetime.now(timezone.utc) - timedelta(days=since_days)
    latest = {}
    for path in sorted(log_dir.glob("*.jsonl")):
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    row = json.loads(line)
                except json.JSONDecodeError:
                    continue
                try:
                    ts = datetime.fromisoformat(row["ts"])
                except (KeyError, ValueError):
                    continue
                if ts < cutoff:
                    continue
                key = row.get("cluster_id", "") + "|" + row.get("title", "")
                prev = latest.get(key)
                if prev is None or ts >= datetime.fromisoformat(prev["ts"]):
                    latest[key] = row
    return list(latest.values())


def decide(row, formula, threshold, bypass_rules):
    """한 행을 주어진 설정으로 재평가한다. (발행여부, 점수, 사유)."""
    variables = dict(row.get("vars") or {})
    try:
        score = evaluate(formula, variables)
    except ExprError as e:
        return False, 0.0, f"수식 오류: {e}"

    if score >= threshold:
        return True, score, "점수"
    for rule in bypass_rules:
        cond = rule.get("when")
        if not cond:
            continue
        try:
            if evaluate(cond, variables):
                return True, score, rule.get("name", "단독 돌파")
        except ExprError:
            continue
    return False, score, None


def parse_since(text):
    m = re.match(r"^(\d+)\s*([dwm]?)$", str(text).strip().lower())
    if not m:
        return 30
    n, unit = int(m.group(1)), m.group(2)
    return n * {"": 1, "d": 1, "w": 7, "m": 30}[unit]


def main(argv=None):
    cfg = config.scoring()
    active = cfg.get("active_profile", "a")
    profile = (cfg.get("profiles") or {}).get(active) or {}

    ap = argparse.ArgumentParser(prog="tracker.replay")
    ap.add_argument("--since", default="30d", help="기간 (예: 7d, 30d)")
    ap.add_argument("--threshold", type=float, default=None)
    ap.add_argument("--formula", default=None)
    ap.add_argument("--bypass", default=None,
                    help="단독 돌파 조건을 이것 하나로 교체 (빈 문자열이면 끔)")
    ap.add_argument("--show", type=int, default=30)
    args = ap.parse_args(argv)

    rows = load(parse_since(args.since))
    if not rows:
        print("\n채점 로그가 없다. 먼저 파이프라인을 한 번 돌려야 한다:")
        print("  python scripts/pipeline_dry.py --log\n")
        return 1

    cur_formula = profile.get("formula", "100*(0.55*D + 0.20*P + 0.25*V)")
    cur_threshold = profile.get("threshold", 65)
    cur_bypass = (cfg.get("bypass_rules") or {}).get("rules") or []

    new_formula = args.formula or cur_formula
    new_threshold = args.threshold if args.threshold is not None else cur_threshold
    if args.bypass is None:
        new_bypass = cur_bypass
    elif args.bypass.strip():
        new_bypass = [{"name": "사용자 규칙", "when": args.bypass}]
    else:
        new_bypass = []

    before = {}
    after = {}
    for row in rows:
        key = row.get("title", "")
        before[key] = decide(row, cur_formula, cur_threshold, cur_bypass)
        after[key] = decide(row, new_formula, new_threshold, new_bypass)

    was = {k for k, v in before.items() if v[0]}
    now = {k for k, v in after.items() if v[0]}

    print(f"\n채점 로그 {len(rows)}건 (최근 {args.since})")
    print("─" * 66)
    print(f"  현재  {cur_formula}")
    print(f"        임계값 {cur_threshold} · 돌파 규칙 {len(cur_bypass)}개  →  발행 {len(was)}건")
    if (new_formula, new_threshold) != (cur_formula, cur_threshold) or args.bypass is not None:
        print(f"  변경  {new_formula}")
        print(f"        임계값 {new_threshold} · 돌파 규칙 {len(new_bypass)}개  →  발행 {len(now)}건")
    print("─" * 66)

    added, removed = now - was, was - now
    if added:
        print(f"\n새로 들어오는 것 ({len(added)}건)")
        for k in sorted(added, key=lambda k: -after[k][1])[:args.show]:
            ok, s, why = after[k]
            print(f"  + {s:5.1f} [{why}]  {k[:52]}")
    if removed:
        print(f"\n빠지는 것 ({len(removed)}건)")
        for k in sorted(removed, key=lambda k: -before[k][1])[:args.show]:
            ok, s, why = before[k]
            print(f"  - {s:5.1f} [{why}]  {k[:52]}")
    if not added and not removed:
        print("\n달라지는 것 없음")
    print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
