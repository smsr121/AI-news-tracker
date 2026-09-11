"""중복 제거.

같은 글이 여러 경로로 들어온다:
  - 같은 URL 이 추적 파라미터만 달리해서 (models.canonical_url 이 처리)
  - 같은 기사를 여러 피드가 싣는 경우 (블로그가 뉴스를 재게시 등)

클러스터링 전에 '같은 글'을 하나로 줄인다. 클러스터링은 '같은 사건'을 묶는
별개의 단계다 — 둘을 섞지 않는다.
"""

from collections import defaultdict


def dedupe(items):
    """(unique_items, stats) 를 돌려준다.

    우선순위: 같은 글이 여러 소스에 있으면 tier 가 높은 쪽을 남긴다.
    P 변수가 tier 로 결정되므로 공식 출처를 잃으면 안 된다.
    """
    tier_rank = {"tier1_lab": 2, "tier2_company": 1, "none": 0}
    by_url, by_title = {}, {}
    dup_url = dup_title = 0

    for item in items:
        key = item.url_canonical
        if key in by_url:
            dup_url += 1
            cur = by_url[key]
            # 소스를 합치지 **않는다.**
            # 같은 URL 이면 같은 문서다. HN 이 openai.com 링크를 올린 것은
            # 독립 취재가 아니라 같은 글을 공유한 것이므로 확산(D)으로 세면
            # 이중 계산이 된다. 확산은 '다른 문서가 같은 사건을 다루는 것'이다.
            # 커뮤니티의 기여는 D 가 아니라 V(반응 속도)로 들어간다.
            if tier_rank.get(item.source_tier, 0) > tier_rank.get(cur.source_tier, 0):
                by_url[key] = item
            continue
        by_url[key] = item

    # 제목이 같으면 URL 이 달라도 같은 글로 본다.
    # 매체가 자기 기사를 다른 경로로 다시 내는 경우를 잡는다.
    for item in by_url.values():
        tkey = item.title_key
        if not tkey or len(tkey) < 12:      # 너무 짧은 제목은 우연히 겹칠 수 있다
            by_title[item.id] = item
            continue
        if tkey in by_title:
            dup_title += 1
            cur = by_title[tkey]
            # URL 이 달라도 제목이 같으면 같은 글의 재게시로 본다. 위와 동일.
            if tier_rank.get(item.source_tier, 0) > tier_rank.get(cur.source_tier, 0):
                by_title[tkey] = item
            continue
        by_title[tkey] = item

    unique = list(by_title.values())
    stats = {
        "입력": len(items),
        "URL 중복": dup_url,
        "제목 중복": dup_title,
        "남은 것": len(unique),
    }
    return unique, stats


def by_source_class(items):
    out = defaultdict(list)
    for item in items:
        out[item.source_class].append(item)
    return dict(out)
