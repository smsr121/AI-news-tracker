"""커뮤니티 수집기 — Hacker News (Algolia API).

이 클래스의 존재 이유는 V(반응 속도)와 V_accel(가속도)의 근거를 얻는 것이다.
**점수 시계열을 주지 않는 소스는 여기 들어올 자격이 없다.**
HN Algolia 는 points / num_comments / created_at_i 를 모두 준다.

Reddit 은 무인증 접근이 막혀 있어(403/429) OAuth 등록 전까지 비활성이다.
CHECKLIST C-1 참조.
"""

import json
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode

from .. import config, fetch, relevance
from ..models import Item

ALGOLIA = "https://hn.algolia.com/api/v1/search"


def _hn_source(sources_cfg):
    for src in (sources_cfg.get("community") or {}).get("sources") or []:
        if src.get("key") == "hackernews" and src.get("enabled", True):
            return src
    return None


def collect(max_age_days=14):
    """(items, report, engagement) 를 돌려준다.

    engagement: {item_id: {"points": n, "comments": n, "created_at": dt}}
        V 계산의 원재료다. 지금은 메모리에만 두고,
        나중에 DB 의 engagement 테이블에 시계열로 쌓는다.
    """
    cfg = config.sources()
    src = _hn_source(cfg)
    if not src:
        return [], [("hackernews", 0, "비활성")], {}

    min_points = src.get("min_points", 50)
    queries = src.get("queries") or ["AI"]
    tier = src.get("tier", "none")
    since = int((datetime.now(timezone.utc) - timedelta(days=max_age_days)).timestamp())

    seen, items, engagement, report = set(), [], {}, []
    filtered = 0

    for q in queries:
        url = ALGOLIA + "?" + urlencode({
            "query": q,
            "tags": "story",
            "numericFilters": f"points>{min_points},created_at_i>{since}",
            "hitsPerPage": 100,
        })
        try:
            raw = fetch.get(url)
        except fetch.FetchError as e:
            report.append((f"hn:{q}", 0, f"{e.status or 'ERR'} {e.message[:40]}"))
            continue

        hits = json.loads(raw).get("hits", [])
        added = 0
        for h in hits:
            object_id = h.get("objectID")
            if not object_id or object_id in seen:
                continue
            seen.add(object_id)

            # Ask HN 등 외부 URL 이 없는 글은 HN 자체 페이지를 쓴다.
            link = h.get("url") or f"https://news.ycombinator.com/item?id={object_id}"

            # Algolia 는 본문까지 검색하므로 AI 와 무관한 글이 섞여 들어온다.
            # (실측: AirPods 5, No Man's Sky, bzip3, LibreOffice ...)
            # 걸러내지 않으면 단독 돌파 규칙을 타고 그대로 발행된다.
            if not relevance.is_relevant(h.get("title", ""), link):
                filtered += 1
                continue

            created = datetime.fromtimestamp(h.get("created_at_i", 0), timezone.utc)

            item = Item(
                source_class="community",
                source_key="hackernews",
                source_tier=tier,
                url=link,
                title=h.get("title", ""),
                published_at=created,
            )
            item.meta["hn_id"] = object_id
            items.append(item)
            engagement[item.id] = {
                "points": h.get("points", 0),
                "comments": h.get("num_comments", 0),
                "created_at": created,
                "hn_id": object_id,
            }
            added += 1
        report.append((f"hn:{q}", added, None))

    if filtered:
        report.append(("hn:필터", 0, f"AI 무관 {filtered}건 제외"))

    return items, report, engagement
