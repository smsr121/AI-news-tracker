"""HN 댓글 스레드 — 보고서의 "반응과 반론" 재료.

    text, n = hn_thread.digest(hn_id)

발행이 확정된 사건에 한해서만 부른다 (본문 추출과 같은 원칙, PRD 5장).
Algolia items API 는 댓글 트리를 한 번에 준다. 점수는 안 주므로 HN 이
정렬한 순서(대체로 평가순)를 그대로 쓴다.

2026-09-20 실측: AGENTS.md 건의 첫 댓글이 "Shopify CEO 트윗과 Astra 때문에
Codex 로 대거 옮겨가고 나서야 마지못해…" — 기사 어디에도 없던 맥락이다.
"""

import html
import json
import re

from .. import fetch

MAX_COMMENTS = 20
MAX_CHARS = 3500          # 전체 상한. LLM 입력 예산 안에서 본문 하나 값
PER_COMMENT = 400
MIN_LEN = 40              # "Finally." 같은 한 줄은 뺀다
MAX_DEPTH = 2             # 답글의 답글까지만

_TAG = re.compile(r"<[^>]+>")


def _clean(raw):
    s = raw.replace("<p>", "\n").replace("</p>", "")
    s = _TAG.sub("", s)
    s = html.unescape(s)
    return re.sub(r"[ \t]+", " ", s).strip()


def _flatten(node, depth, out):
    if len(out) >= MAX_COMMENTS:
        return
    text = _clean(node.get("text") or "")
    if len(text) >= MIN_LEN and not text.startswith("http"):
        out.append((depth, node.get("author") or "?", text[:PER_COMMENT]))
    if depth < MAX_DEPTH:
        for child in node.get("children") or []:
            _flatten(child, depth + 1, out)


def digest(hn_id):
    """(정리된 스레드 텍스트, 댓글 수). 실패하면 ("", 0)."""
    try:
        data = json.loads(fetch.get("https://hn.algolia.com/api/v1/items/{}".format(hn_id)))
    except (fetch.FetchError, ValueError):
        return "", 0
    rows = []
    for top in data.get("children") or []:
        _flatten(top, 0, rows)
        if len(rows) >= MAX_COMMENTS:
            break
    if not rows:
        return "", 0
    lines, total = [], 0
    for depth, author, text in rows:
        line = "{}[{}] {}".format("  ↳ " * depth, author, text)
        if total + len(line) > MAX_CHARS:
            break
        lines.append(line)
        total += len(line)
    head = "HN 스레드 (글 {}점 · 댓글 {}개 중 {}개)\n".format(
        data.get("points") or 0, _count(data), len(lines))
    return head + "\n".join(lines), len(lines)


def _count(node):
    return sum(1 + _count(c) for c in node.get("children") or [])
