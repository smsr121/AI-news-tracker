"""인덱스 폴러 — RSS 가 없는 1차 출처 (Anthropic, Meta AI).

PRD 4.7절의 구현. RSS 대신 기계가 읽을 수 있는 인덱스(사이트맵, 블로그 목록
HTML)를 받아 **URL 집합의 차이**로 신규 발표를 판정한다.

이 방식이 HTML 스크래핑보다 덜 깨지는 이유: DOM 구조가 아니라 URL 패턴에만
의존한다. 사이트 디자인이 바뀌어도 `/news/{slug}` 형태만 유지되면 동작한다.

왜 lastmod 를 안 쓰나 (2026-09-10 실측):
  Anthropic 사이트맵의 news 261건 중 94건이 2026-09-09 한 날짜에 몰려 있었다.
  사이트 재빌드 시각이지 발행일이 아니다. 발행 시각은 최초 발견 시각으로
  근사한다 — 폴링 간격(8시간)만큼 오차가 있다.

상태는 data/index_state.json 에 둔다. 작고 텍스트라 저장소에 커밋하며,
Actions 가 로그를 커밋하는 흐름에 그대로 얹힌다.

**첫 실행은 조용하다.** 상태가 없으면 현재 집합을 저장만 하고 아무것도
내보내지 않는다. 안 그러면 사이트맵의 526개 URL 전부가 "신규"로 쏟아진다.
"""

import json
import re
from datetime import datetime, timezone

from .. import config, fetch
from ..models import Item

STATE = config.ROOT / "data" / "index_state.json"

LOC_RE = re.compile(r"<loc>\s*([^<\s]+)\s*</loc>", re.I)
HREF_RE = re.compile(r'href=["\']([^"\']+)["\']', re.I)
OG_TITLE_RE = re.compile(
    r'<meta[^>]+property=["\']og:title["\'][^>]+content=["\']([^"\']*)["\']', re.I)
TITLE_RE = re.compile(r"<title[^>]*>([^<]*)</title>", re.I)


def _load_state():
    if not STATE.exists():
        return {}
    try:
        return json.loads(STATE.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {}


def _save_state(state):
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(state, ensure_ascii=False, indent=1),
                     encoding="utf-8")


def _extract_urls(raw, index_type, base_url, patterns):
    """인덱스에서 대상 경로의 URL 집합을 뽑는다."""
    text = raw.decode("utf-8", "replace")
    if index_type == "sitemap":
        found = LOC_RE.findall(text)
    else:
        found = HREF_RE.findall(text)

    host = re.match(r"https?://[^/]+", base_url).group(0)
    urls = set()
    for u in found:
        if u.startswith("/"):
            u = host + u
        if not u.startswith("http"):
            continue
        u = u.split("#")[0].split("?")[0].rstrip("/")
        if not u.startswith(host):
            continue
        if any(p in u for p in patterns):
            # 목록 페이지 자체(/blog, /news)는 제외 — slug 가 있어야 글이다
            tail = u[len(host):]
            if tail.rstrip("/") in [p.rstrip("/") for p in patterns]:
                continue
            urls.add(u)
    return urls


def _title_for(url, how):
    """신규 URL 의 제목. og:title 이 있으면 그것을, 없으면 slug 에서 유도한다."""
    if how == "og:title":
        try:
            page = fetch.get(url, timeout=20).decode("utf-8", "replace")
            m = OG_TITLE_RE.search(page) or TITLE_RE.search(page)
            if m:
                t = re.sub(r"\s+", " ", m.group(1)).strip()
                t = re.sub(r"&#x27;|&#39;", "'", t)
                t = re.sub(r"&amp;", "&", t)
                if t:
                    return t
        except fetch.FetchError:
            pass
    slug = url.rstrip("/").rsplit("/", 1)[-1]
    return slug.replace("-", " ").replace("_", " ").strip().capitalize()


def collect():
    """(items, report) 를 돌려준다. report 는 [(key, 신규건수, 비고), ...]."""
    cfg = config.sources().get("index_pollers") or {}
    if not cfg.get("enabled", True):
        return [], [("index", 0, "비활성")]

    stale_days = cfg.get("staleness_alert_days", 14)
    shrink_ratio = cfg.get("index_shrink_alert_ratio", 0.5)
    now = datetime.now(timezone.utc)
    state = _load_state()
    items, report = [], []

    for target in cfg.get("targets") or []:
        key = target["key"]
        try:
            raw = fetch.get(target["index_url"], timeout=30)
        except fetch.FetchError as e:
            report.append((key, 0, "{} {}".format(e.status or "ERR", e.message[:40])))
            continue

        urls = _extract_urls(raw, target.get("index_type", "sitemap"),
                             target["index_url"], target.get("path_patterns") or [])
        prev = state.get(key) or {}
        known = set(prev.get("urls") or [])
        notes = []

        # 조용한 실패 감시 — 인덱스가 갑자기 쪼그라들면 패턴이 깨진 것이다
        if known and len(urls) < len(known) * shrink_ratio:
            notes.append("!! 인덱스 급감 {}→{} (패턴 깨졌을 가능성)".format(len(known), len(urls)))

        if not known:
            # 첫 실행 — 저장만 하고 내보내지 않는다
            state[key] = {"urls": sorted(urls), "seeded_at": now.isoformat(),
                          "last_new_at": now.isoformat(), "last_count": len(urls)}
            report.append((key, 0, "첫 실행 — {}개 URL 기록, 다음 실행부터 신규 판정".format(len(urls))))
            continue

        new = urls - known
        for url in sorted(new):
            items.append(Item(
                source_class="official",
                source_key=key,
                source_tier=target.get("tier", "tier1_lab"),
                url=url,
                title=_title_for(url, target.get("title_from", "slug")),
                published_at=now,           # 최초 발견 시각으로 근사
            ))

        last_new = prev.get("last_new_at")
        if new:
            last_new = now.isoformat()
        elif last_new:
            try:
                idle = (now - datetime.fromisoformat(last_new)).days
                if idle >= stale_days:
                    notes.append("!! {}일째 신규 0건 (침묵 감시)".format(idle))
            except ValueError:
                pass

        state[key] = {"urls": sorted(urls | known), "seeded_at": prev.get("seeded_at"),
                      "last_new_at": last_new, "last_count": len(urls)}
        report.append((key, len(new), " · ".join(notes) or None))

    _save_state(state)
    return items, report
