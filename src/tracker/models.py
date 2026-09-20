"""수집 항목의 자료 구조.

PRD 6장의 raw_items 테이블에 대응한다. DB 는 아직 없고 지금은 메모리에만 둔다.
"""

import hashlib
import re
from datetime import datetime, timezone
from urllib.parse import urlparse, parse_qsl, urlencode, urlsplit, urlunsplit

# 추적 파라미터 — 같은 글인데 URL 만 달라 보이게 만드는 주범이다.
TRACKING_PARAMS = {
    "utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content",
    "utm_id", "utm_name", "utm_reader", "utm_brand",
    "fbclid", "gclid", "msclkid", "igshid", "mc_cid", "mc_eid",
    "ref", "ref_src", "source", "src", "cmpid", "sh", "s",
    "__twitter_impression", "guccounter", "amp",
}


def _host(url):
    """비교용 호스트. www. 를 뗀다."""
    try:
        h = urlparse(url).netloc.lower()
    except ValueError:
        return ""
    return h[4:] if h.startswith("www.") else h


def canonical_url(url):
    """추적 파라미터를 걷어내고 형태를 통일한다.

    중복 제거의 1차 방어선이다. 같은 기사가 여러 피드에서 서로 다른
    파라미터를 달고 들어오는 경우가 많다.
    """
    if not url:
        return ""
    parts = urlsplit(url.strip())
    scheme = "https" if parts.scheme in ("http", "https", "") else parts.scheme
    host = parts.netloc.lower()
    if host.startswith("www."):
        host = host[4:]
    if host.endswith(":80") or host.endswith(":443"):
        host = host.rsplit(":", 1)[0]

    query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True)
             if k.lower() not in TRACKING_PARAMS]
    query.sort()

    path = re.sub(r"/+", "/", parts.path) or "/"
    if len(path) > 1 and path.endswith("/"):
        path = path[:-1]

    return urlunsplit((scheme, host, path, urlencode(query), ""))


def item_id(url_canonical):
    return hashlib.sha256(url_canonical.encode("utf-8")).hexdigest()[:16]


def normalize_title(title):
    """비교용 제목. 매체명 꼬리표와 공백 차이를 없앤다."""
    t = re.sub(r"\s+", " ", (title or "")).strip()
    # "제목 - 매체명", "제목 | 매체명" 형태의 꼬리표를 떼낸다
    t = re.sub(r"\s+[-|–—]\s+[^-|–—]{2,30}$", "", t)
    return t.lower()


class Item:
    """수집된 글 하나."""

    __slots__ = ("source_class", "source_key", "source_tier", "url",
                 "url_canonical", "id", "title", "summary",
                 "published_at", "fetched_at", "outbound_links", "also_seen_in",
                 "meta")

    def __init__(self, source_class, source_key, source_tier, url, title,
                 summary=None, published_at=None, outbound_links=None):
        self.source_class = source_class
        self.source_key = source_key
        self.source_tier = source_tier
        self.url = url
        self.url_canonical = canonical_url(url)
        self.id = item_id(self.url_canonical)
        self.title = re.sub(r"\s+", " ", (title or "")).strip()
        self.summary = (summary or "").strip() or None
        self.published_at = published_at
        self.fetched_at = datetime.now(timezone.utc)
        # 소스별 부가 정보 (HN 글 id 등). 채점에는 쓰지 않고 본문 추출이 참고한다
        self.meta = {}
        # 기사 본문이 링크한 외부 URL. P 승격 규칙과 클러스터링(공유 링크)에 쓴다.
        # **같은 사이트로 가는 링크는 뺀다.** 태그·카테고리·관련글 링크는
        # 그 사이트의 모든 글이 공유하므로, 남겨 두면 무관한 글들이 한 클러스터로
        # 이어진다 (2026-09-20: simonwillison.net/tags/llms 로 AGENTS.md 건과
        # Gemini 해킹 건이 묶였다).
        host = _host(self.url_canonical)
        self.outbound_links = [u for u in (outbound_links or []) if _host(u) != host]

        # 같은 URL 이 다른 소스에서도 들어왔을 때 그 출처들.
        # {(source_class, source_key), ...}
        #
        # 중복 제거는 항목을 하나로 줄이지만 **소스 정보까지 버리면 안 된다.**
        # 예: Mistral 공식 발표가 HN 에도 올라오면 실제로는 2곳(공식+커뮤니티)이
        # 다룬 것인데, HN 항목을 지우면서 그 사실을 잃으면 D 가 과소평가된다.
        self.also_seen_in = set()

    @property
    def all_sources(self):
        """이 항목을 실은 모든 (클래스, 키) 쌍. D 계산에 쓴다."""
        return {(self.source_class, self.source_key)} | self.also_seen_in

    @property
    def title_key(self):
        return normalize_title(self.title)

    def __repr__(self):
        when = self.published_at.strftime("%m-%d %H:%M") if self.published_at else "?"
        return f"<Item {self.source_key} {when} {self.title[:40]!r}>"
