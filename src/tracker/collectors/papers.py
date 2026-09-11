"""arXiv 수집기.

응답이 Atom 이라 feedparser 로 파싱한다.

유입량이 가장 크고 대부분은 임계값 근처에도 못 간다. 커뮤니티에서 확산된
논문만 통과하는 것이 정상 동작이다 — 논문 클래스의 D 기여 상한은 1 이다.
"""

from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode

import feedparser

from .. import config, fetch
from ..models import Item

ENDPOINT = "http://export.arxiv.org/api/query"


def collect(max_age_days=14, max_results=None):
    """(items, report) 를 돌려준다."""
    block = config.sources().get("papers") or {}
    if not block.get("enabled", True):
        return [], [("papers", 0, "비활성")]

    categories = block.get("categories") or ["cs.AI", "cs.CL", "cs.LG"]
    limit = max_results or block.get("max_per_run", 500)
    tier = block.get("tier", "none")

    query = " OR ".join(f"cat:{c}" for c in categories)
    url = ENDPOINT + "?" + urlencode({
        "search_query": query,
        "sortBy": "submittedDate",
        "sortOrder": "descending",
        "max_results": limit,
        "start": 0,
    })

    try:
        raw = fetch.get(url, timeout=60)
    except fetch.FetchError as e:
        return [], [("arxiv", 0, f"{e.status or 'ERR'} {e.message[:50]}")]

    parsed = feedparser.parse(raw)
    cutoff = datetime.now(timezone.utc) - timedelta(days=max_age_days)
    items, old = [], 0

    for entry in parsed.entries:
        link = entry.get("link") or ""
        if not link:
            continue
        published = None
        for key in ("published_parsed", "updated_parsed"):
            t = entry.get(key)
            if t:
                published = datetime(*t[:6], tzinfo=timezone.utc)
                break
        if published and published < cutoff:
            old += 1
            continue

        items.append(Item(
            source_class="papers",
            source_key="arxiv",
            source_tier=tier,
            url=link,
            title=entry.get("title", ""),
            summary=entry.get("summary", ""),
            published_at=published,
        ))

    note = f"{max_age_days}일 초과 {old}건 제외" if old else None
    return items, [("arxiv", len(items), note)]
