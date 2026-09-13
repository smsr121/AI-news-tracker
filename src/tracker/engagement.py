"""커뮤니티 반응 시계열 — V_ratio 와 V_accel 의 원재료.

왜 시계열이 필요한가:
  V_accel 은 "12시간 전 대비 얼마나 늘었나"라 두 시점의 값이 필요하고,
  V_ratio 는 "30일 중앙값의 몇 배인가"라 30일치 분포가 필요하다.
  현재 값만 저장하면 둘 다 계산할 수 없다 (PRD 6장 engagement 테이블).

  **지금 안 쌓으면 그만큼 뒤로 밀린다.** 30일치가 있어야 V_ratio 가 살아나므로
  하루라도 빨리 기록을 시작하는 것이 이 모듈의 존재 이유다.

저장 형식: data/engagement/YYYY-MM-DD.jsonl
  한 줄 = 한 항목의 한 관측. {"ts", "id", "hn_id", "points", "comments"}
  하루 3회 × 약 100건 = 300줄/일, 약 25KB/일, 연 9MB. 저장소에 커밋한다.

관측 시각을 기준으로 시간당 증가율(rate_per_hour)을 계산한다. 같은 항목의
직전 관측이 있으면 그 차이로, 없으면 게시 이후 평균으로.
"""

import json
import statistics
from datetime import datetime, timedelta, timezone

from . import config

DIR = config.ROOT / "data" / "engagement"


def record(engagement, when=None):
    """이번 실행의 관측을 그날 파일에 덧붙인다. (append — 시계열이므로)"""
    when = when or datetime.now(timezone.utc)
    DIR.mkdir(parents=True, exist_ok=True)
    path = DIR / "{}.jsonl".format(when.strftime("%Y-%m-%d"))
    ts = when.isoformat()
    with open(path, "a", encoding="utf-8") as f:
        for item_id, e in engagement.items():
            f.write(json.dumps({
                "ts": ts,
                "id": item_id,
                "hn_id": e.get("hn_id"),
                "points": e.get("points", 0),
                "comments": e.get("comments", 0),
                "created": e["created_at"].isoformat() if e.get("created_at") else None,
            }, ensure_ascii=False) + "\n")
    return path, len(engagement)


def load(since_days=30):
    """{item_id: [(ts, points, comments, created), ...]} 시간순."""
    if not DIR.exists():
        return {}
    cutoff = datetime.now(timezone.utc) - timedelta(days=since_days)
    series = {}
    for path in sorted(DIR.glob("*.jsonl")):
        with open(path, encoding="utf-8") as f:
            for line in f:
                try:
                    r = json.loads(line)
                    ts = datetime.fromisoformat(r["ts"])
                except (json.JSONDecodeError, KeyError, ValueError):
                    continue
                if ts < cutoff:
                    continue
                created = None
                if r.get("created"):
                    try:
                        created = datetime.fromisoformat(r["created"])
                    except ValueError:
                        pass
                series.setdefault(r["id"], []).append(
                    (ts, r.get("points", 0), r.get("comments", 0), created))
    for v in series.values():
        v.sort(key=lambda x: x[0])
    return series


def rate_per_hour(observations, now=None):
    """시간당 점수 증가율. 직전 관측과의 차이를 우선, 없으면 게시 이후 평균."""
    if not observations:
        return 0.0
    now = now or datetime.now(timezone.utc)
    ts, pts, _c, created = observations[-1]
    if len(observations) >= 2:
        pts0, ts0 = observations[-2][1], observations[-2][0]
        hours = (ts - ts0).total_seconds() / 3600
        if hours >= 0.5:
            return max(0.0, (pts - pts0) / hours)
    if created:
        age = max(0.5, (ts - created).total_seconds() / 3600)
        return pts / age
    return 0.0


def stats(series, now=None):
    """전체 분포 요약 — V_ratio 의 분모(중앙값)와 V 의 백분위 풀."""
    rates = [rate_per_hour(obs, now) for obs in series.values() if obs]
    rates = [r for r in rates if r > 0]
    return {
        "n": len(rates),
        "median": statistics.median(rates) if rates else 0.0,
        "rates": sorted(rates),
    }


def accel(observations, hours=12):
    """V_accel — 최근 `hours` 동안 증가분 / 그 이전 같은 길이 동안 증가분 - 1."""
    if len(observations) < 3:
        return 0.0
    latest = observations[-1][0]
    window = timedelta(hours=hours)

    def pts_at(t):
        best = None
        for obs in observations:
            if obs[0] <= t:
                best = obs
        return best[1] if best else 0

    p_now = observations[-1][1]
    p_mid = pts_at(latest - window)
    p_old = pts_at(latest - 2 * window)
    recent, before = p_now - p_mid, p_mid - p_old
    if before <= 0:
        return 1.0 if recent > 0 else 0.0
    return max(0.0, min(1.0, recent / before - 1))
