"""사건 묶기 (클러스터링) — 이 시스템의 급소.

D(다중 출처 확산)가 Score_a 의 지배 변수(가중치 0.55)라서,
**같은 사건을 하나로 묶는 정확도가 곧 발행 품질**이다.
묶기에 실패해 한 사건이 3개로 쪼개지면 셋 다 임계값 미달로 통째로 누락된다.

신호 세 가지를 쓴다. 신뢰도 순이다:

  1. 공유 URL   여러 기사가 같은 원문을 링크하면 같은 사건일 가능성이 매우 높다.
                가장 강하고 조작이 어렵다.
  2. 제목 유사도 의미 있는 토큰의 자카드 유사도.
  3. 시간 근접성 48시간 창 밖은 후보에서 제외한다.

PRD 는 '제목 임베딩 유사도'라고 적었으나 임베딩은 모델 호출이 필요하다.
LLM 없이 도는 단계를 유지하기 위해 어휘 기반 유사도로 구현했다.
뉴스 헤드라인은 같은 사건이면 고유명사(GPT-5, OpenAI 등)를 공유하므로
실용적으로 동작한다. 정확도가 부족하면 그때 임베딩을 검토한다.
"""

import re
from datetime import timedelta

from .. import config

# 제목에서 변별력이 없는 단어들. 이것만 겹치는 것은 같은 사건의 근거가 못 된다.
STOPWORDS = {
    "a", "an", "the", "and", "or", "but", "for", "of", "to", "in", "on", "at",
    "by", "with", "from", "as", "is", "are", "was", "were", "be", "been",
    "it", "its", "this", "that", "these", "those", "new", "now", "how", "why",
    "what", "when", "s", "t", "will", "can", "could", "would", "may", "might",
    "ai", "llm", "model", "models", "says", "said",
}

TOKEN_RE = re.compile(r"[a-z0-9][a-z0-9.\-]*|[가-힣]{2,}")


def tokens(title):
    """제목에서 변별력 있는 토큰만 뽑는다."""
    found = TOKEN_RE.findall((title or "").lower())
    return {t for t in found if t not in STOPWORDS and len(t) > 1}


def jaccard(a, b):
    if not a or not b:
        return 0.0
    inter = len(a & b)
    return inter / (len(a) + len(b) - inter)


class Cluster:
    __slots__ = ("id", "items", "_token_sets", "_links")

    def __init__(self, cid, item):
        self.id = cid
        self.items = [item]
        # 항목별 토큰을 따로 보관한다.
        #
        # 합집합으로 비교하면 항목이 붙을수록 토큰 주머니가 커지면서
        # 엉뚱한 글이 단어 하나로 엮이는 연쇄 병합이 일어난다.
        # (실측: Simon Willison 글 4개가 'agents' / 'astra' 만으로 한 덩어리가 됐다)
        # 그래서 '구성원 중 하나와 충분히 닮았는가'로 판정한다.
        self._token_sets = [tokens(item.title)]
        self._links = set(item.outbound_links)

    def add(self, item):
        self.items.append(item)
        self._token_sets.append(tokens(item.title))
        self._links |= set(item.outbound_links)

    # ── D 변수의 근거 ────────────────────────────────────────
    @property
    def source_pairs(self):
        """(클래스, 키) 쌍 전부. 중복 제거로 합쳐진 출처까지 포함한다."""
        pairs = set()
        for i in self.items:
            pairs |= i.all_sources
        return pairs

    @property
    def source_keys(self):
        return {k for _c, k in self.source_pairs}

    @property
    def n_sources_raw(self):
        """클래스 상한을 적용하기 전 실제 독립 소스 수."""
        return len(self.source_keys)

    def n_sources(self):
        """클래스별 기여 상한을 적용한 값 — D 계산에 쓴다.

        블로거 5명이 같은 HN 글을 보고 각자 쓰면 '독립 출처 5곳'으로 잡히지만
        실제로는 1곳이다. 뉴스 매체도 서로 받아쓴다. 그래서 상한을 둔다.
        """
        caps = (config.scoring().get("diffusion") or {}).get("class_caps") or {}
        per_class = {}
        for klass, key in self.source_pairs:
            per_class.setdefault(klass, set()).add(key)
        total = 0
        for klass, keys in per_class.items():
            total += min(len(keys), caps.get(klass, 1))
        return total

    @property
    def best_tier(self):
        rank = {"tier1_lab": 2, "tier2_company": 1, "none": 0}
        return max(self.items, key=lambda i: rank.get(i.source_tier, 0)).source_tier

    @property
    def title(self):
        """대표 제목 — tier 가 높고 가장 이른 항목을 쓴다."""
        rank = {"tier1_lab": 2, "tier2_company": 1, "none": 0}
        return min(self.items,
                   key=lambda i: (-rank.get(i.source_tier, 0),
                                  i.published_at or i.fetched_at)).title

    @property
    def first_seen(self):
        return min((i.published_at or i.fetched_at) for i in self.items)

    def matches(self, item, threshold):
        # 1. 공유 URL — 가장 강한 신호
        if self._links and set(item.outbound_links) & self._links:
            return True
        # 이 클러스터의 항목 URL 을 상대가 링크했는가 (또는 그 반대)
        urls = {i.url_canonical for i in self.items}
        if urls & set(item.outbound_links):
            return True
        if self._links & {item.url_canonical}:
            return True
        # 2. 제목 유사도 — 구성원 중 하나와 닮으면 된다 (합집합 비교 금지)
        t = tokens(item.title)
        return any(jaccard(ts, t) >= threshold for ts in self._token_sets)

    def __repr__(self):
        return f"<Cluster n={len(self.items)} src={self.n_sources_raw} {self.title[:40]!r}>"


def build(items):
    """항목들을 사건 단위로 묶는다. (clusters, stats) 를 돌려준다."""
    cfg = config.scoring().get("clustering") or {}
    window = timedelta(hours=cfg.get("window_hours", 48))
    threshold = cfg.get("title_similarity", 0.82)

    ordered = sorted(items, key=lambda i: i.published_at or i.fetched_at)
    clusters = []

    for item in ordered:
        when = item.published_at or item.fetched_at
        target = None
        # 시간 창 안의 클러스터만 후보로 본다 (뒤에서부터 = 최근 것부터)
        for c in reversed(clusters):
            if when - c.first_seen > window:
                break
            if c.matches(item, threshold):
                target = c
                break
        if target:
            target.add(item)
        else:
            # 클러스터 id 를 순번(c0001)으로 두면 매 실행마다 값이 달라져
            # 로그에서 같은 사건을 추적할 수 없다. 씨앗 항목의 id 를 쓴다.
            # 항목을 시간순으로 처리하므로 씨앗은 그 사건의 가장 이른 글이고,
            # 실행이 바뀌어도 같은 값이 나온다.
            clusters.append(Cluster(item.id, item))

    multi = [c for c in clusters if c.n_sources_raw > 1]
    stats = {
        "항목": len(items),
        "클러스터": len(clusters),
        "소스 2곳 이상": len(multi),
        "최대 소스 수": max((c.n_sources_raw for c in clusters), default=0),
    }
    return clusters, stats
