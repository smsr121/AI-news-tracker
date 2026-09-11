"""LLM 없이 보고서 본문을 만드는 임시 생성기.

**이것은 진짜 보고서가 아니다.** 수집한 요약을 그대로 이어붙일 뿐이라
"왜 중요한가" 같은 판단 섹션을 쓸 수 없다.

존재 이유는 하나다 — LLM 모델이 정해지기 전에(CHECKLIST A-1)
발행 경로 전체를 끝까지 시험하기 위해서다.
report.py 가 생기면 이 모듈은 지운다.

진짜 생성기와 같은 자료형을 돌려준다:
    [(섹션 제목, [문단, ...]), ...]
"""

import re


def _clean(text, limit=600):
    if not text:
        return ""
    t = re.sub(r"\s+", " ", text).strip()
    return t[:limit] + ("…" if len(t) > limit else "")


def build(scored):
    """원본 보고서 본문. 실제 문장은 수집한 요약에서 가져온다."""
    cluster = scored.cluster
    v = scored.vars

    lead = None
    for item in sorted(cluster.items,
                       key=lambda i: (i.source_tier != "tier1_lab",
                                      i.published_at or i.fetched_at)):
        if item.summary:
            lead = item
            break

    what = []
    if lead and lead.summary:
        what.append(_clean(lead.summary))
        what.append("출처: {}".format(lead.source_key))
    else:
        what.append("수집된 요약이 없다. 원문 링크를 참조할 것.")

    # 판단이 필요한 섹션은 LLM 없이는 쓸 수 없다.
    # 대신 채점 결과를 사실 그대로 적는다.
    why = [
        "이 사건은 {}개 소스가 다뤘고 점수 {}점으로 발행 기준을 넘었다.".format(
            cluster.n_sources_raw, round(scored.score, 1)),
        "확산 {:.2f} · 공식 발표 {:.2f} · 커뮤니티 반응 {:.2f}".format(
            v.get("D", 0), v.get("P", 0), v.get("V", 0)),
    ]
    if v.get("hn_points"):
        why.append("Hacker News {}점, 댓글 {}개.".format(
            v["hn_points"], v.get("hn_comments", 0)))
    why.append("※ 이 섹션은 LLM 연결 전까지 채점 결과만 표시한다. "
               "맥락과 함의는 모델이 정해지면 채워진다.")

    detail = []
    for item in sorted(cluster.items,
                       key=lambda i: i.published_at or i.fetched_at)[:5]:
        if item.summary and item is not lead:
            detail.append("[{}] {}".format(item.source_key, _clean(item.summary, 300)))

    sections = [("무슨 일인가", what), ("왜 중요한가", why)]
    if detail:
        sections.append(("세부 내용", detail))
    return sections
