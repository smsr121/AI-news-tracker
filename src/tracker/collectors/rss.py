"""RSS/Atom 수집기.

official / news / blogs 세 클래스가 전부 이 모듈을 쓴다. 형태가 같기 때문이다.
클래스별로 다른 것은 피드 목록과 tier 뿐이고 그건 sources.yaml 에 있다.

검증(2026-09-10)에서 드러난 것들을 반영한다:
  - OpenAI 피드는 전체 이력 1,183건을 통째로 내려준다 → 증분 수집 필수
  - Mistral 은 content-type 이 text/plain 이지만 본문은 정상 RSS
  - 날짜 형식이 피드마다 다르다 → feedparser 에 맡긴다
"""

import re
from datetime import datetime, timedelta, timezone

import feedparser

from .. import config, fetch
from ..models import Item

# 이보다 오래된 항목은 버린다. OpenAI 처럼 전체 이력을 주는 피드 때문에 필요하다.
DEFAULT_MAX_AGE_DAYS = 14

LINK_RE = re.compile(r'href=["\'](https?://[^"\']+)["\']', re.I)


def _published(entry):
    """feedparser 가 파싱한 시각을 UTC datetime 으로."""
    for key in ("published_parsed", "updated_parsed", "created_parsed"):
        t = entry.get(key)
        if t:
            try:
                return datetime(*t[:6], tzinfo=timezone.utc)
            except (TypeError, ValueError):
                continue
    return None


def _summary_and_links(entry):
    """요약 텍스트와 본문이 링크한 외부 URL 을 뽑는다.

    아웃링크는 P 승격 규칙(뉴스 기사가 랩 공식 URL 을 링크하면 1차 출처로
    간주)에 쓴다. 전문을 싣는 피드에서만 나온다 — Ars Technica, The Verge 는
    있고 TechCrunch, The Register 는 없다.
    """
    html = ""
    if entry.get("content"):
        html = entry["content"][0].get("value", "")
    if not html:
        html = entry.get("summary", "")

    links = LINK_RE.findall(html) if html else []
    text = re.sub(r"<[^>]+>", " ", html)
    text = re.sub(r"&[a-z]+;|&#\d+;", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text, links


def collect_feed(feed, max_age_days=DEFAULT_MAX_AGE_DAYS):
    """피드 하나를 수집한다. (items, error) 를 돌려준다.

    예외를 밖으로 던지지 않는다 — 소스 하나가 죽어도 나머지는 계속 돌아야 한다.
    """
    try:
        raw = fetch.get(feed["url"])
    except fetch.FetchError as e:
        return [], f"{e.status or 'ERR'} {e.message[:60]}"

    # content-type 을 보지 않고 본문만 파싱한다 (Mistral 대응).
    parsed = feedparser.parse(raw)
    if parsed.get("bozo") and not parsed.entries:
        return [], f"파싱 실패: {str(parsed.get('bozo_exception'))[:60]}"

    cutoff = datetime.now(timezone.utc) - timedelta(days=max_age_days)
    items, skipped_old, skipped_nolink = [], 0, 0

    for entry in parsed.entries:
        link = entry.get("link") or ""
        if not link:
            skipped_nolink += 1
            continue

        published = _published(entry)
        if published and published < cutoff:
            skipped_old += 1
            continue

        summary, links = _summary_and_links(entry)
        items.append(Item(
            source_class=feed["source_class"],
            source_key=feed["key"],
            source_tier=feed["tier"],
            url=link,
            title=entry.get("title", ""),
            summary=summary,
            published_at=published,
            outbound_links=links,
        ))

    note = None
    if skipped_old:
        note = f"{max_age_days}일 초과 {skipped_old}건 제외"
    return items, note


def collect(klass, max_age_days=DEFAULT_MAX_AGE_DAYS):
    """소스 클래스 하나를 통째로 수집한다.

    돌려주는 것: (items, report)
      report: [(key, 건수, 비고), ...] — 무엇이 얼마나 들어왔고 뭐가 실패했는지
    """
    items, report = [], []
    for feed in config.enabled_feeds(klass):
        got, note = collect_feed(feed, max_age_days)
        items.extend(got)
        report.append((feed["key"], len(got), note))
    return items, report
