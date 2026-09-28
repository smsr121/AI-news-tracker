"""채점 — config/scoring.yaml 을 해석해 적용한다.

이 모듈의 목적은 **채점 규칙을 코드에 두지 않는 것**이다.
가중치·임계값·단독돌파 조건은 전부 설정 파일에 있고, 여기서는 그것을 읽어
평가할 뿐이다. 숫자를 고칠 때 파이썬 파일을 열 필요가 없다.

모든 클러스터를 변수값까지 통째로 로그에 남긴다. 임계값 미달 건도 남긴다 —
그래야 나중에 재수집 없이 "임계값이 달랐다면?" 을 되돌려볼 수 있다(replay.py).
"""

import json
import math
from datetime import datetime, timezone
from pathlib import Path

from .. import config, topics, engagement as eng_store
from ..expr import ExprError, evaluate

TIER_P = {"tier1_lab": 1.0, "tier2_company": 0.6, "none": 0.0}


class Scored:
    """클러스터 하나의 채점 결과."""

    __slots__ = ("cluster", "vars", "scores", "published_by", "trigger")

    def __init__(self, cluster, variables, scores, published_by, trigger):
        self.cluster = cluster
        self.vars = variables
        self.scores = scores
        # 발행 사유: None(미발행) / "점수" / 단독돌파 규칙명
        self.published_by = published_by
        # 발행 근거 표시용 — 기여도 1위 축
        self.trigger = trigger

    @property
    def published(self):
        return self.published_by is not None

    @property
    def score(self):
        return self.scores.get(config.scoring().get("active_profile", "a"), 0.0)


def _percentile(value, population):
    if not population:
        return 0.0
    return sum(1 for p in population if p <= value) / len(population)


def variables_for(cluster, engagement, hn_points_pool, series=None, dist=None):
    """클러스터 하나의 변수를 계산한다.

    정규화된 변수(D/P/V)와 상한 없는 원시 변수(n_sources_raw/hn_points)를
    함께 돌려준다. 원시 변수는 단독 돌파 판정에만 쓴다 — 정규화가
    아웃라이어 정보를 파괴하기 때문이다.

    series / dist 는 engagement 시계열(30일). 있으면 V 를 시간당 증가율의
    백분위로, V_ratio 를 중앙값 대비 배수로, V_accel 을 가속도로 계산한다.
    없으면(시계열이 아직 안 쌓였으면) 현재 점수의 백분위로 대체한다.
    """
    n = cluster.n_sources()
    n_raw = cluster.n_sources_raw

    best, best_id = None, None
    for item in cluster.items:
        e = engagement.get(item.id)
        if e and (best is None or e["points"] > best["points"]):
            best, best_id = e, item.id
    hn_points = best["points"] if best else 0
    hn_comments = best["comments"] if best else 0

    # ── 시계열 기반 V / V_ratio / V_accel ──
    V = V_ratio = V_accel = 0.0
    obs = (series or {}).get(best_id) if best_id else None
    if obs and dist and dist.get("n", 0) >= 20:
        rate = eng_store.rate_per_hour(obs)
        pool = dist["rates"]
        V = sum(1 for r in pool if r <= rate) / len(pool) if pool else 0.0
        V_ratio = rate / dist["median"] if dist["median"] > 0 else 0.0
        V_accel = eng_store.accel(obs)
    elif hn_points:
        # 시계열이 아직 부족하다 — 현재 점수의 백분위로 대체
        V = _percentile(hn_points, hn_points_pool)

    variables = config.scoring().get("variables") or {}
    d_formula = (variables.get("D") or {}).get("formula")
    if d_formula:
        try:
            D = evaluate(d_formula, {"n_sources": n})
        except ExprError:
            D = math.log2(1 + n) / math.log2(5)
    else:
        D = math.log2(1 + n) / math.log2(5)
    D = max(0.0, min(1.0, D))

    return {
        "D": D,
        "P": TIER_P.get(cluster.best_tier, 0.0),
        "V": max(0.0, min(1.0, V)),
        "V_accel": max(0.0, min(1.0, V_accel)),
        # ── 원시 변수 (상한 없음) ──
        "n_sources_raw": n_raw,
        "hn_points": hn_points,
        "hn_comments": hn_comments,
        "V_ratio": round(V_ratio, 3),
    }


def _bypass(variables):
    """단독 돌파 규칙을 평가한다. 걸린 규칙 이름을 돌려준다."""
    cfg = config.scoring().get("bypass_rules") or {}
    if not cfg.get("enabled", True):
        return None
    for rule in cfg.get("rules") or []:
        cond = rule.get("when")
        if not cond:
            continue
        try:
            if evaluate(cond, variables):
                return rule.get("name", "단독 돌파")
        except ExprError:
            # 아직 계산되지 않는 변수를 쓰는 규칙은 조용히 건너뛴다
            # (예: V_ratio — 30일 데이터가 필요하다)
            continue
    return None


def _dominant(variables, formula):
    """기여도 1위 축의 이름. Notion 의 '발행 근거' 속성에 들어간다."""
    labels = (config.scoring().get("score_breakdown") or {}).get("labels") or {}
    best, best_val = None, -1.0
    for key in ("D", "P", "V", "V_accel"):
        if key not in variables:
            continue
        # 가중치를 알아내기 위해 해당 변수만 1, 나머지는 0 으로 두고 평가한다
        probe = {k: (1.0 if k == key else 0.0) for k in variables}
        probe.update({k: v for k, v in variables.items()
                      if k not in ("D", "P", "V", "V_accel")})
        try:
            weight = evaluate(formula, probe)
        except ExprError:
            continue
        contribution = weight * variables[key]
        if contribution > best_val:
            best, best_val = key, contribution
    return labels.get(best, best or "?")


def score_all(clusters, engagement, verbose=False):
    """모든 클러스터를 채점한다. Scored 목록을 돌려준다.

    두 번 돈다: 먼저 D/P/V 를 계산하고, 그 값으로 주제 판정 후보를 고른 뒤
    (topics.classify_all 이 LLM 한 번), T 를 넣어 점수와 돌파를 확정한다.
    T 는 방정식에 들어가지 않고 돌파 규칙에서만 쓰이지만, 변수 묶음에
    들어가 있어야 규칙이 평가할 수 있고 로그에도 남는다.
    """
    cfg = config.scoring()
    profiles = cfg.get("profiles") or {}
    active = cfg.get("active_profile", "a")
    pool = sorted(e["points"] for e in engagement.values())

    # 30일 시계열. 아직 안 쌓였으면 빈 dict — variables_for 가 대체 경로를 탄다.
    series = eng_store.load(30)
    dist = eng_store.stats(series) if series else None

    # ── 1차: D/P/V ──
    rows = []
    for cluster in clusters:
        rows.append((cluster, variables_for(cluster, engagement, pool, series, dist)))

    # ── 주제 판정 (T) ──
    try:
        keys = [(topics.key_for(c.title), c.title, v) for c, v in rows]
        tmap = topics.classify_all(keys, verbose=verbose)
    except Exception as e:                       # noqa: BLE001 — 채점을 멈추지 않는다
        if verbose:
            print("  주제 판정 건너뜀: {}".format(str(e)[:80]))
        tmap = {}

    # ── 2차: 점수·돌파 ──
    results = []
    for cluster, variables in rows:
        variables["T"] = tmap.get(topics.key_for(cluster.title), 0.3)

        scores = {}
        for name, profile in profiles.items():
            formula = profile.get("formula")
            if not formula:
                continue
            try:
                scores[name] = round(evaluate(formula, variables), 1)
            except ExprError:
                scores[name] = 0.0

        profile = profiles.get(active) or {}
        threshold = profile.get("threshold", 65)
        passed = scores.get(active, 0.0) >= threshold

        rule = _bypass(variables)
        if passed:
            published_by = "점수"
        elif rule:
            published_by = rule
        else:
            published_by = None

        trigger = (f"단독 돌파 ({rule})" if published_by == rule and rule
                   else _dominant(variables, profile.get("formula", "")))

        results.append(Scored(cluster, variables, scores, published_by, trigger))
    return results


def _worth_logging(r):
    """이 클러스터를 로그에 남길 가치가 있는가.

    임계값 미달 건도 남기는 것이 원칙이다 — 그래야 "임계값을 낮췄다면
    무엇이 들어왔을까" 를 되돌려볼 수 있다.

    다만 **어떤 설정으로도 발행될 수 없는 것**까지 남길 필요는 없다.
    실측상 클러스터의 97% 가 소스 1곳·커뮤니티 반응 0·공식 아님인
    arXiv 논문이다. 이것들은 임계값을 아무리 낮춰도 순위에 오르지 않는다.
    하루 6회 × 313건을 전부 남기면 로그가 연 45MB 로 불어난다.

    그래서 '신호가 하나라도 있는 것'만 남긴다. 연 8MB 수준이 된다.
    """
    v = r.vars
    return (v.get("n_sources_raw", 0) >= 2
            or v.get("hn_points", 0) > 0
            or v.get("P", 0) > 0
            or r.published)


def write_log(results, when=None):
    """채점 결과를 JSONL 로 남긴다.

    하루 한 파일이고 **실행할 때마다 그날 파일을 새로 쓴다**(append 아님).
    4시간마다 덧붙이면 같은 사건이 하루 6번 쌓인다.
    대신 하루 안에서의 점수 변화 이력은 남지 않는다 — 임계값 백테스트에는
    필요 없는 정보라 크기를 택했다.
    """
    cfg = (config.scoring().get("logging") or {})
    if not cfg.get("log_all_clusters", True):
        results = [r for r in results if r.published]
    else:
        results = [r for r in results if _worth_logging(r)]

    when = when or datetime.now(timezone.utc)
    pattern = cfg.get("path", "logs/scores/{date}.jsonl")
    path = config.ROOT / pattern.format(date=when.strftime("%Y-%m-%d"))
    path.parent.mkdir(parents=True, exist_ok=True)

    with open(path, "w", encoding="utf-8") as f:
        for r in results:
            c = r.cluster
            f.write(json.dumps({
                "ts": when.isoformat(),
                "cluster_id": c.id,
                "title": c.title,
                "sources": sorted(c.source_keys),
                "tier": c.best_tier,
                "n_sources": c.n_sources(),
                "vars": {k: (round(v, 4) if isinstance(v, float) else v)
                         for k, v in r.vars.items()},
                "scores": r.scores,
                "published_by": r.published_by,
                "trigger": r.trigger,
                "urls": [i.url for i in c.items][:5],
            }, ensure_ascii=False) + "\n")
    return path, len(results)
