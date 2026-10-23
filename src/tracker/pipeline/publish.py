"""Notion 발행 — 허브(랜딩) 페이지의 뷰가 기대하는 형태로 페이지를 만든다.

허브 페이지(2026-09-11 디자인 세션)는 보고서 DB 위에 얹은 한 장이고,
다섯 섹션이 각각 DB 뷰를 끼워 쓴다. 파이프라인이 채워야 할 것은 둘이다:

  진행 중  갤러리 · 카드 미리보기 없음 — 제목·근거·점수만 보여주는 텍스트 카드다
  관찰 중  리스트 · 제목 contains 「다이제스트」   →  다이제스트 제목 규칙 (digest.py)

나머지(발행순 표, 근거별 차트)는 기존 속성(점수·발행 근거·발행일)으로 된다.

레이아웃은 디자인 세션의 v2 안(scripts/preview_notion.py)을 그대로 옮겼다:
  - 아이콘: 발행 근거별 Notion 내장 아이콘
  - 상단: 세로 막대 3개(컬럼) + 상태 callout + TL;DR + 출처 메타
  - 본문: 무슨 일/왜 중요 펼침 · 반론은 ⇄ callout · 세부·출처는 토글
  - 출처: 공식 발표 1건은 bookmark 카드, 나머지는 bullet

핵심 제약 (실측):
  Notion API 는 블록을 페이지 맨 앞에 삽입할 수 없다. 그래서 후속 링크가 들어갈
  상태 callout 을 생성 시점부터 만들어 두고, 후속이 생기면 그 블록만 교체한다.
  v2 에서는 이 callout 이 컬럼 안에 있어 재귀적으로 찾아야 한다.

  표는 열 최소 폭(약 120px)이 고정이라 좁게 못 만든다. 세로 막대는 컬럼으로 만든다.
"""

import json
import re
from datetime import datetime, timedelta, timezone

from .. import config, notion as nl

KST = timezone(timedelta(hours=9))
LEDGER = config.ROOT / "data" / "published.json"

# 발행 근거 → (Notion 내장 아이콘, 색). 페이지 아이콘과 상태 callout 에 쓴다.
TRIGGER_ICON = {
    "확산": ("globe", "blue"),
    "확산 우세": ("globe", "blue"),
    "1차출처": ("megaphone", "purple"),
    "반응속도": ("fire", "orange"),
    "가속도": ("fire", "orange"),
    "단독 돌파": ("flash", "red"),
}

READABLE = {"D": "여러 곳이\n다룸", "P": "공식\n발표", "V": "커뮤니티\n반응"}

STACK_LEVELS = 8
EMOJI = {"blue": "🟦", "yellow": "🟨", "orange": "🟧", "red": "🟥", "gray": "⬜"}
EMOJI_WIDTH = 2
NBSP = " "
BAR_COL = 0.16          # 막대 컬럼 하나의 폭 비율. 셋이면 0.48

_INLINE = re.compile(r"(\*\*[^*]+\*\*|`[^`]+`)")


def month_week(when):
    """(연, 월, 월 안에서 몇째 주) — ISO 규칙: **그 주의 목요일이 속한 달**이 기준.

    월 경계에서 한 주가 두 달에 걸칠 때 어느 쪽으로 보낼지가 문제다.
    목요일 기준이면 한 주가 정확히 한 달에만 속하고 주가 쪼개지지 않는다
    (ISO 8601 이 연도를 정하는 방식과 같다). 대신 11/1(일)에 발행된 글이
    "10월 5주"에 들어갈 수 있다 — 그 주의 목요일이 10/29 이기 때문이다.
    "이 주에 무슨 일이 있었나"를 묶어 보는 것이 목적이라 이쪽을 택했다
    (사용자 결정, 2026-10-24).
    """
    d = when.date() if hasattr(when, "date") else when
    thursday = d + timedelta(days=3 - d.weekday())      # 월=0 … 목=3
    first = thursday.replace(day=1)
    first_thursday = first + timedelta(days=(3 - first.weekday()) % 7)
    return thursday.year, thursday.month, (thursday - first_thursday).days // 7 + 1


def period_props(when):
    """연·월·주차·주 속성. 수식이 아니라 값으로 넣는다 — Notion 뷰 DSL 이 수식
    속성으로는 그룹화를 못 한다 (2026-09-21 실측).

    네 칸을 두는 이유:
      연    2026년          연 단위로 접기
      월    2026-10         월 단위
      주차   2026-W43        ISO 주차. 외부 도구와 맞출 때 쓴다
      주    2026-10 4주      사람이 읽는 n째주. 앞에 연-월을 두어 사전순 = 시간순
    이 함수 하나가 원본·후속·다이제스트·변경사항 전 경로의 분류를 만든다.
    """
    iso = when.isocalendar()
    y, m, w = month_week(when)
    # 연·월도 주와 같은 목요일 기준으로 맞춘다. 발행일 기준으로 두면 계층이
    # 어긋난다 — 2027-01-01 이 "연 2027년 · 주 2026-12 5주" 가 되어 연을 펴도
    # 그 주가 없다. 분류의 목적이 "연 > 월 > 주 로 접었다 펴며 위치 찾기"라서
    # 세 칸이 같은 기준을 써야 한다. 실제 날짜는 `발행일` 에 그대로 있다.
    return {"연": {"select": {"name": "{}년".format(y)}},
            "월": {"select": {"name": "{}-{:02d}".format(y, m)}},
            "주차": {"select": {"name": "{}-W{:02d}".format(iso[0], iso[1])}},
            "주": {"select": {"name": "{}-{:02d} {}주".format(y, m, w)}}}


def sort_period_options(db_id=None):
    """월·주차 선택지를 최신순으로 정렬한다. db_id 를 주면 그 DB 를. 그룹화된 뷰의 그룹 순서가 선택지
    순서를 따르는데, 새 선택지는 맨 뒤에 붙는다 → 새 주가 맨 아래로 간다.
    발행 뒤 한 번 부른다. 실패해도 발행은 이미 끝났으니 조용히 넘어간다."""
    try:
        target = db_id or _database_id()
        db = nl.call("GET", "/databases/{}".format(target))
        props = {}
        for name in ("월", "주차"):
            opts = (db["properties"].get(name) or {}).get("select", {}).get("options") or []
            ordered = sorted(opts, key=lambda o: o["name"], reverse=True)
            if [o["name"] for o in ordered] != [o["name"] for o in opts]:
                props[name] = {"select": {"options": [{"name": o["name"], "color": o.get("color", "default")}
                                                      for o in ordered]}}
        if props:
            nl.call("PATCH", "/databases/{}".format(target), {"properties": props})
    except nl.NotionError:
        pass


# ── 발행 이력 ─────────────────────────────────────────────────

def load_ledger():
    if not LEDGER.exists():
        return {}
    try:
        return json.loads(LEDGER.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {}


def save_ledger(ledger):
    LEDGER.parent.mkdir(parents=True, exist_ok=True)
    LEDGER.write_text(json.dumps(ledger, ensure_ascii=False, indent=2), encoding="utf-8")


# ── 인라인 서식 ───────────────────────────────────────────────

def rich(text, color=None):
    """**굵게** 와 `코드` 를 rich_text 로 푼다."""
    out = []
    for part in _INLINE.split(text):
        if not part:
            continue
        if part.startswith("**") and part.endswith("**"):
            out.append(nl.rt(part[2:-2], bold=True, color=color))
        elif part.startswith("`") and part.endswith("`"):
            out.append(nl.rt(part[1:-1], code=True, color=color))
        else:
            out.append(nl.rt(part, color=color))
    return out


CAVEAT = "__CAVEAT__"
_BULLET = re.compile(r"^\s*(?:[-*•]|\d+[.)])\s+")


def _strip_caveat(text):
    """맨 앞 __CAVEAT__ 표식을 떼고 (본문, 회색 여부) 를 돌려준다."""
    s = text.strip()
    if s.startswith(CAVEAT):
        return s[len(CAVEAT):].strip(), True
    return s, False


def para(text):
    """문단 하나 → paragraph 블록. __CAVEAT__ 는 회색."""
    body, gray = _strip_caveat(text)
    return nl.paragraph(*rich(body, color="gray" if gray else None))


def md_blocks(text):
    """모델이 쓴 문단(마크다운 비슷한 것)을 Notion 블록 목록으로.

    다루는 것: "### 소제목", "- 목록" / "1. 목록", 빈 줄로 나뉜 문단, __CAVEAT__.
    모델은 프롬프트가 뭐라 하든 이 정도는 섞어 쓴다. 그대로 두면 글자
    "### " 와 "- " 가 본문에 보인다 (2026-09-20 첫 자동 발행에서 실제로 그랬다).
    """
    blocks, buf = [], []

    def flush():
        if buf:
            blocks.append(para(" ".join(buf)))
            del buf[:]

    for line in text.split("\n"):
        s = line.strip()
        if not s:
            flush()
        elif s.startswith("### ") or s.startswith("## "):
            flush()
            blocks.append(nl.heading(s.lstrip("#").strip(), 3))
        elif _BULLET.match(s):
            flush()
            body, gray = _strip_caveat(_BULLET.sub("", s, 1))
            blocks.append(nl.bullet(*rich(body, color="gray" if gray else None)))
        else:
            buf.append(s)
    flush()
    return blocks


def paras(text):
    return md_blocks(text)


# ── 상단 ──────────────────────────────────────────────────────

def _threshold():
    cfg = config.scoring()
    return ((cfg.get("profiles") or {}).get(cfg.get("active_profile", "a"), {})
            .get("threshold", 65))


def _trigger_name(scored):
    t = scored.trigger or ""
    return "단독 돌파" if t.startswith("단독 돌파") else t


def _level_color(level):
    ratio = level / STACK_LEVELS
    if ratio <= 0.25:
        return "blue"
    if ratio <= 0.50:
        return "yellow"
    if ratio <= 0.75:
        return "orange"
    return "red"


def vbar_columns(variables, style=None):
    """세로 막대 하나 = 컬럼 하나. [(비율, [블록]), ...]

    표를 쓰지 않는 이유: 표는 열 최소 폭이 고정이라 좁은 컬럼 안에서
    가로 스크롤이 생긴다. 컬럼에는 그 제약이 없다.
    """
    style = style or ((config.report().get("issue_report") or {}).get("chart_style", "emoji"))
    cols = []
    for key in ("D", "P", "V"):
        value = max(0.0, min(1.0, variables.get(key, 0.0)))
        filled_to = round(value * STACK_LEVELS)
        runs = []
        for level in range(STACK_LEVELS, 0, -1):
            tail = "" if level == 1 else "\n"
            if level <= filled_to:
                c = _level_color(level)
                if style == "emoji":
                    runs.append(nl.rt(EMOJI[c] * EMOJI_WIDTH + tail))
                elif style == "vivid":
                    runs.append(nl.rt("███" + tail, color=c))
                else:
                    runs.append(nl.rt(NBSP * 3 + tail, color=c + "_background"))
            elif level == 1 and value <= 0:
                runs.append(nl.rt((EMOJI["gray"] * EMOJI_WIDTH if style == "emoji" else NBSP * 3) + tail,
                                  color=None if style == "emoji" else "gray_background"))
            else:
                runs.append(nl.rt(NBSP * (EMOJI_WIDTH * 2 if style == "emoji" else 3) + tail))
        cols.append((BAR_COL, [nl.paragraph(*runs),
                               nl.paragraph(nl.rt(READABLE[key], color="gray"))]))
    return cols


def status_callout(scored, followups=None):
    """상단 상태 callout. 근거는 아이콘 색으로, 배경 없이 외곽선만.

    생성 시점부터 존재해야 한다 — 후속이 생기면 이 블록만 교체한다.
    """
    name, color = TRIGGER_ICON.get(_trigger_name(scored), ("chart", "gray"))
    parts = [nl.rt(scored.trigger, bold=True),
             nl.rt("  ·  {}점 / 임계값 {}".format(round(scored.score, 1), _threshold()))]
    if followups:
        parts.append(nl.rt("\n후속 {}건 → ".format(len(followups))))
        for i, fu in enumerate(followups[:3]):
            if i:
                parts.append(nl.rt(" · "))
            parts.append(nl.rt(fu["label"], link=nl.page_url(fu["page_id"])))
        if len(followups) > 3:
            parts.append(nl.rt(" 외 {}건".format(len(followups) - 3)))
    return nl.callout(parts, icon_obj=nl.icon(name, color), color="default")


def head(scored, tldr, followups=None):
    c = scored.cluster
    meta = "출처 {}곳  ·  ".format(c.n_sources_raw) + "  ·  ".join(sorted(c.source_keys)[:5])
    right = [status_callout(scored, followups)]
    if tldr:
        right.append(nl.paragraph(*rich(tldr)))
    right.append(nl.paragraph(nl.rt(meta, color="gray")))
    bars = vbar_columns(scored.vars)
    return nl.columns(bars + [(round(1 - BAR_COL * len(bars), 2), right)])


# ── 본문 ──────────────────────────────────────────────────────

def _section_styles():
    """report.yaml 의 sections 에서 heading → render 방식. 모르는 섹션은 open."""
    cfg = config.report().get("issue_report") or {}
    return {s["heading"]: s.get("render", "open") for s in cfg.get("sections") or []}


def body(sections):
    """섹션을 report.yaml 이 정한 순서·방식으로 그린다.

    render 값 (config/report.yaml issue_report.sections[].render):
      open     제목 + 본문 펼침                       (기본)
      toggle   제목을 토글로, 본문은 접힘             — 세부 내용
      callout  ⇄ 아이콘 callout 하나에 문단을 모음    — 반응과 반론
    섹션 순서는 sections 의 순서다. report.py 가 그 순서로 넘겨준다.
    """
    styles = _section_styles()
    blocks = []
    for heading, paragraphs in sections:
        texts = [p[1] if isinstance(p, tuple) else p for p in paragraphs]
        style = styles.get(heading, "open")
        if style == "callout":
            blocks.append(nl.heading(heading, 2))
            parts = []
            for i, text in enumerate(texts):
                body_, gray = _strip_caveat(text)
                if i:
                    parts.append(nl.rt("\n"))
                parts.append(nl.rt("— "))
                parts += rich(body_, color="gray" if gray else None)
            blocks.append(nl.callout(parts, icon_obj=nl.icon("arrows left right", "gray"),
                                     color="default"))
        elif style == "toggle":
            blocks.append(nl.heading(heading, 2,
                                     children=[b for t in texts for b in md_blocks(t)]))
        else:
            blocks.append(nl.heading(heading, 2))
            for t in texts:
                blocks += md_blocks(t)
    return blocks


def sources(cluster):
    """맨 아래 펼쳐진 출처 목록. 공식 발표 1건은 bookmark 카드, 나머지는 링크 bullet.

    처음엔 토글로 접었는데 링크가 있는지조차 안 보였다 (2026-09-20). 펼친다.
    """
    rank = {"tier1_lab": 0, "tier2_company": 1, "none": 2}
    ordered = sorted(cluster.items, key=lambda i: (rank.get(i.source_tier, 2),
                                                   i.published_at or i.fetched_at))
    seen, blocks, used_bookmark = set(), [], False
    for item in ordered:
        if item.url_canonical in seen:
            continue
        seen.add(item.url_canonical)
        if item.source_tier == "tier1_lab" and not used_bookmark:
            blocks.append(nl.bookmark(item.url, caption="공식 발표 · {}".format(item.source_key)))
            used_bookmark = True
        else:
            blocks.append(nl.bullet(nl.rt("[{}] ".format(item.source_key), color="gray"),
                                    nl.rt(item.title[:180] or item.url, link=item.url)))
    return [nl.divider(), nl.heading("출처", 2)] + blocks


# ── 발행 ──────────────────────────────────────────────────────

def _database_id():
    text = (config.ROOT / "config" / "notion.yaml").read_text(encoding="utf-8")
    m = re.search(r'database:\s*\n\s*id:\s*"([^"]+)"', text)
    if not m:
        raise RuntimeError("config/notion.yaml 에 database.id 가 없다. scripts/create_db.py 를 먼저.")
    return m.group(1)


def publish_original(scored, report, title_prefix=""):
    """원본 보고서를 발행한다. report = {"tldr": str, "sections": [...]} 또는 섹션 리스트.

    실패하면 예외를 올린다 — 이력에 기록하지 않아야 다음 실행에서 재시도된다.
    """
    if isinstance(report, dict):
        tldr, sections = report.get("tldr", ""), report.get("sections", [])
        title = report.get("title") or ""
    else:
        tldr, sections, title = "", report, ""

    c = scored.cluster
    title = title or c.title            # 모델이 제목을 못 냈으면 원문 제목
    now = datetime.now(KST).replace(microsecond=0)
    name, color = TRIGGER_ICON.get(_trigger_name(scored), ("chart", "gray"))

    children = [head(scored, tldr), nl.divider()] + body(sections) + sources(c)

    page = nl.call("POST", "/pages", {
        "parent": {"database_id": _database_id()},
        "icon": nl.icon(name, color),
        "properties": {
            "제목": {"title": [nl.rt(title_prefix + title[:190])]},
            "발행일": {"date": {"start": now.isoformat()}},
            "최종 활동일": {"date": {"start": now.isoformat()}},
            "유형": {"select": {"name": "원본"}},
            "점수": {"number": round(scored.score, 1)},
            "발행 근거": {"select": {"name": _trigger_name(scored)}},
            "소스": {"multi_select": [{"name": k} for k in sorted({k for k, _ in c.source_pairs})]},
            "출처 수": {"number": c.n_sources_raw},
            **period_props(now),
        },
        "children": children[:100],
    })
    rest = children[100:]
    while rest:
        nl.call("PATCH", "/blocks/{}/children".format(page["id"]), {"children": rest[:100]})
        rest = rest[100:]
    return page["id"]


def publish_followup(scored, report, original_page_id, label, title_prefix="",
                     original_title=None):
    """후속은 **별도 페이지**. 원본에 붙이면 옛 발행일 자리에 묻혀 알아챌 수 없다."""
    sections = report.get("sections", report) if isinstance(report, dict) else report
    c = scored.cluster
    otitle = original_title or c.title
    now = datetime.now(KST).replace(microsecond=0)
    children = ([nl.callout([nl.rt("원본 보고서: "),
                             nl.rt(otitle[:80], link=nl.page_url(original_page_id))],
                            icon_obj=nl.icon("arrow left", "gray"), color="default"),
                 nl.divider()]
                + [b for h, ps in sections for b in [nl.heading(h, 2)] + [para(p if isinstance(p, str) else p[1]) for p in ps]]
                + sources(c))
    page = nl.call("POST", "/pages", {
        "parent": {"database_id": _database_id()},
        "icon": nl.icon("arrow right", "gray"),
        "properties": {
            "제목": {"title": [nl.rt("{}↳ 후속 · {} ({})".format(title_prefix, otitle[:150], label))]},
            "발행일": {"date": {"start": now.isoformat()}},
            "유형": {"select": {"name": "후속"}},
            "관련 사건": {"relation": [{"id": original_page_id}]},
            **period_props(now),
        },
        "children": children[:100],
    })
    return page["id"]


def _find_status_callout(page_id):
    """상단 상태 callout 을 찾는다. v2 에서는 column_list → column 안에 있다."""
    top = nl.call("GET", "/blocks/{}/children?page_size=5".format(page_id)).get("results", [])
    for b in top:
        if b["type"] == "callout":
            return b["id"]
        if b["type"] == "column_list":
            for col in nl.call("GET", "/blocks/{}/children".format(b["id"])).get("results", []):
                for inner in nl.call("GET", "/blocks/{}/children".format(col["id"])).get("results", []):
                    if inner["type"] == "callout":
                        return inner["id"]
    return None


def refresh_status(original_page_id, scored, followups):
    """원본의 상태 callout 을 후속 링크 포함으로 교체하고 최종 활동일을 갱신한다."""
    bid = _find_status_callout(original_page_id)
    if not bid:
        return False
    block = status_callout(scored, followups)
    nl.call("PATCH", "/blocks/{}".format(bid), {"callout": block["callout"]})
    nl.call("PATCH", "/pages/{}".format(original_page_id), {"properties": {
        "최종 활동일": {"date": {"start": datetime.now(KST).replace(microsecond=0).isoformat()}}}})
    return True
