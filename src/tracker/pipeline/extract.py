"""본문 추출 — 발행이 확정된 사건의 원문을 가져온다.

PRD 5장의 결정: **발행 확정건에 한해서만** 긁는다 (주 2~4건).
채점에는 쓰지 않고 보고서 품질에만 쓴다. 대상이 극소수라 차단 위험과
파서 유지보수 부담이 모두 작다.

의존성 없이 표준 라이브러리 html.parser 로 본문 텍스트를 뽑는다.
사이트별 파서를 만들지 않는다 — <article> / <main> 이 있으면 그 안을,
없으면 <body> 전체에서 script/style/nav 를 뺀 텍스트를 쓴다.
완벽하지 않지만 LLM 이 요약하기엔 충분하고, 실패하면 RSS 요약으로 대체한다.
"""

import re
from html.parser import HTMLParser

from .. import fetch
from ..collectors import hn_thread

MAX_CHARS = 9000          # 항목당 본문 상한. 6건 × 9,000자 ≈ 20K 토큰 — Gemini 무료 등급에서 여유
SKIP_TAGS = {"script", "style", "noscript", "nav", "header", "footer",
             "aside", "form", "svg", "iframe", "button"}
BLOCK_TAGS = {"p", "div", "br", "li", "h1", "h2", "h3", "h4", "tr", "section",
              "article", "blockquote", "pre"}


class _Text(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.article = []          # <article>/<main> 안의 텍스트만 따로 모은다
        self._skip = 0
        self._in_article = 0

    def handle_starttag(self, tag, attrs):
        if tag in SKIP_TAGS:
            self._skip += 1
        if tag in ("article", "main"):
            self._in_article += 1
        if tag in BLOCK_TAGS:
            self._emit("\n")

    def handle_endtag(self, tag):
        if tag in SKIP_TAGS and self._skip:
            self._skip -= 1
        if tag in ("article", "main") and self._in_article:
            self._in_article -= 1
        if tag in BLOCK_TAGS:
            self._emit("\n")

    def handle_data(self, data):
        if not self._skip and data.strip():
            self._emit(data)

    def _emit(self, s):
        self.parts.append(s)
        if self._in_article:
            self.article.append(s)


def _clean(text):
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n\n", text)
    return text.strip()


def extract(url, timeout=25, max_chars=None):
    """(본문 텍스트, 비고). 실패하면 ("", 이유).

    max_chars 로 상한을 바꿀 수 있다 — 변경 로그는 한 페이지에 여러 항목이
    쌓이므로 보고서용 상한(9,000자)보다 길게 읽어야 한다.
    """
    limit = max_chars or MAX_CHARS
    try:
        raw = fetch.get(url, timeout=timeout)
    except fetch.FetchError as e:
        return "", "{} {}".format(e.status or "ERR", e.message[:40])

    html = raw.decode("utf-8", "replace")
    p = _Text()
    try:
        p.feed(html)
    except Exception as e:                          # 깨진 HTML 도 흔하다
        return "", "파싱 실패 {}".format(str(e)[:40])

    article = _clean("".join(p.article))
    body = _clean("".join(p.parts))
    text = article if len(article) > 400 else body
    if len(text) < 200:
        return "", "본문 너무 짧음 ({}자)".format(len(text))
    note = "article" if text is article else "body"
    if len(text) > limit:
        text = text[:limit] + "…"
        note += ", 잘림"
    return text, note


def extract_cluster(cluster, limit=6):
    """클러스터의 주요 항목 본문을 가져온다. [(item, text, note), ...]

    tier 높은 것(공식 발표)을 우선하고, 그 다음 시간순이다.
    limit 개까지만 — 소스가 많아도 전부 긁을 필요는 없다.
    """
    rank = {"tier1_lab": 0, "tier2_company": 1, "none": 2}
    ordered = sorted(cluster.items,
                     key=lambda i: (rank.get(i.source_tier, 2),
                                    i.published_at or i.fetched_at))
    out, seen = [], set()
    for item in ordered:
        if item.url_canonical in seen:
            continue
        seen.add(item.url_canonical)
        text, note = extract(item.url)
        if not text and item.summary:
            text, note = item.summary, "RSS 요약으로 대체"
        out.append((item, text, note))
        if len(out) >= limit:
            break

    # HN 스레드는 별도 자료로 붙인다 — limit 와 무관하게 하나.
    # 기사는 "무슨 일"을 주고 댓글은 "반응과 반론"을 준다. 둘은 다른 재료다.
    for item in cluster.items:
        hn_id = (getattr(item, "meta", None) or {}).get("hn_id")
        if hn_id:
            text, n = hn_thread.digest(hn_id)
            if n:
                out.append((item, text, "HN 댓글 {}개".format(n)))
            break
    return out
