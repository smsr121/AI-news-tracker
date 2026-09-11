"""Notion 발행 — DESIGN.md 4장(레이아웃)과 5장(블록 JSON 계약)의 구현.

LLM 을 쓰지 않는다. 보고서 본문은 인자로 받는다 — 그걸 만드는 것은
report.py 의 일이고, 아직 모델이 정해지지 않았다(CHECKLIST A-1).
본문 없이도 이 모듈만으로 발행 경로 전체를 시험할 수 있다.

핵심 제약 (실측으로 확인):
  Notion API 는 블록을 페이지 맨 앞에 삽입할 수 없다. append 는 항상 끝,
  `after` 는 특정 블록 뒤에만 넣는다. 그래서 후속 링크를 나중에 위에
  붙이는 것이 불가능하다. 대신 **생성 시점부터 상단 상태 callout 을
  만들어 두고** 후속이 생기면 그 블록만 교체한다.
"""

import json
from datetime import datetime, timedelta, timezone

from .. import config, notion as nl

KST = timezone(timedelta(hours=9))

# 발행 이력. DB 가 없으므로 파일로 둔다.
# 작고 텍스트라 저장소에 커밋해도 부담이 없고, Actions 가 로그를 커밋하는
# 흐름에 그대로 얹힌다.
LEDGER = config.ROOT / "data" / "published.json"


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
    LEDGER.write_text(json.dumps(ledger, ensure_ascii=False, indent=2),
                      encoding="utf-8")


# ── 점수 그래프 ───────────────────────────────────────────────
#
# 표현 방식은 아직 미결이다 (CHECKLIST B-1). 설정으로 바꿀 수 있게 두고
# 기본값만 정해둔다. 결정되면 config/report.yaml 한 줄만 고치면 된다.

STEPS_DEFAULT = 8
FILL = {"bg": "   ", "vivid": "███"}
EMOJI = {"blue": "🟦", "yellow": "🟨", "orange": "🟧", "red": "🟥", "gray": "⬜"}

READABLE = {
    "D": "여러 곳이 다룸",
    "P": "공식 발표",
    "V": "커뮤니티 반응",
}


def _level_color(level, levels):
    ratio = level / levels
    if ratio <= 0.25:
        return "blue"
    if ratio <= 0.50:
        return "yellow"
    if ratio <= 0.75:
        return "orange"
    return "red"


def score_chart(variables, style="bg", levels=STEPS_DEFAULT):
    """세로 막대 그래프. 표 2행 — 막대 줄과 라벨 줄.

    막대 하나가 셀 하나 안에 들어간다. 단계마다 셀을 나누면 Notion 이
    셀 경계선을 그려서 막대가 토막난다.
    숫자는 넣지 않는다 — 점수와 임계값은 상단 callout 에 있다.
    """
    axes = [(k, variables.get(k, 0.0)) for k in ("D", "P", "V")]

    def cell(value):
        filled_to = round(value * levels)
        runs = []
        for level in range(levels, 0, -1):
            tail = "" if level == 1 else "\n"
            if level <= filled_to:
                color = _level_color(level, levels)
                if style == "emoji":
                    runs.append(nl.rt(EMOJI[color] * 2 + tail))
                elif style == "vivid":
                    runs.append(nl.rt(FILL["vivid"] + tail, color=color))
                else:
                    runs.append(nl.rt(FILL["bg"] + tail, color=color + "_background"))
            elif level == 1 and value <= 0:
                runs.append(nl.rt(FILL["bg"] + tail, color="gray_background"))
            else:
                runs.append(nl.rt(FILL["bg"] + tail))
        return runs

    bars = [cell(v) for _k, v in axes]
    labels = [[nl.rt(READABLE.get(k, k))] for k, _v in axes]
    return nl.table([bars, labels], len(axes))


# ── 블록 조립 ─────────────────────────────────────────────────

def status_callout(scored, followups=None, color="gray_background"):
    """페이지 최상단 상태 바. 생성 시점부터 존재해야 한다 (모듈 설명 참조)."""
    threshold = ((config.scoring().get("profiles") or {})
                 .get(config.scoring().get("active_profile", "a"), {})
                 .get("threshold", 65))
    line = "발행 근거: {}  ·  {}점 / 임계값 {}".format(
        scored.trigger, round(scored.score, 1), threshold)

    if followups:
        rich = [nl.rt("후속 보고서 {}건 → ".format(len(followups)))]
        for i, fu in enumerate(followups[:3]):
            if i:
                rich.append(nl.rt(" · "))
            rich.append(nl.rt(fu["label"], link=nl.page_url(fu["page_id"])))
        if len(followups) > 3:
            rich.append(nl.rt(" 외 {}건".format(len(followups) - 3)))
        rich.append(nl.rt("\n" + line))
        return nl.callout(rich, emoji="📌", color=color)
    return nl.callout([nl.rt(line)], emoji="📊", color=color)


def body_blocks(report):
    """report: [(제목, [문단 또는 ('quote', 문단)]), ...]"""
    blocks = []
    for heading, paragraphs in report:
        blocks.append(nl.heading(heading, 2))
        for p in paragraphs:
            if isinstance(p, tuple) and p[0] == "quote":
                blocks.append(nl.quote(p[1]))
            else:
                blocks.append(nl.paragraph(nl.rt(str(p))))
    return blocks


def source_blocks(cluster):
    blocks = [nl.heading("출처", 2)]
    seen = set()
    for item in sorted(cluster.items,
                       key=lambda i: i.published_at or i.fetched_at):
        if item.url_canonical in seen:
            continue
        seen.add(item.url_canonical)
        blocks.append(nl.bullet(
            nl.rt("[{}] ".format(item.source_key)),
            nl.rt(item.title[:180] or item.url, link=item.url),
        ))
    return blocks


def _chart_style():
    return ((config.report().get("issue_report") or {})
            .get("chart_style", "bg"))


# ── 발행 ──────────────────────────────────────────────────────

def _database_id():
    import re
    text = (config.ROOT / "config" / "notion.yaml").read_text(encoding="utf-8")
    m = re.search(r'database:\s*\n\s*id:\s*"([^"]+)"', text)
    if not m:
        raise RuntimeError("config/notion.yaml 에 database.id 가 없다. "
                           "먼저 scripts/create_db.py 를 실행할 것.")
    return m.group(1)


def _tags(cluster):
    classes = {c for c, _k in cluster.source_pairs}
    return sorted(classes)


def publish_original(scored, report, title_prefix=""):
    """원본 보고서를 발행하고 page_id 를 돌려준다.

    실패하면 예외를 올린다 — 이력에 기록하지 않아야 다음 실행에서 재시도된다.
    """
    cluster = scored.cluster
    now = datetime.now(KST).replace(microsecond=0)

    children = ([status_callout(scored)]
                + [score_chart(scored.vars, _chart_style())]
                + [nl.divider()]
                + body_blocks(report)
                + source_blocks(cluster))

    trigger = scored.trigger
    if trigger.startswith("단독 돌파"):
        trigger = "단독 돌파"

    page = nl.call("POST", "/pages", {
        "parent": {"database_id": _database_id()},
        "properties": {
            "제목": {"title": [nl.rt(title_prefix + cluster.title[:190])]},
            "발행일": {"date": {"start": now.isoformat()}},
            "최종 활동일": {"date": {"start": now.isoformat()}},
            "유형": {"select": {"name": "원본"}},
            "점수": {"number": round(scored.score, 1)},
            "발행 근거": {"select": {"name": trigger}},
            "소스": {"multi_select": [{"name": c} for c in _tags(cluster)]},
            "출처 수": {"number": cluster.n_sources_raw},
        },
        "children": children[:100],
    })

    # 100 블록을 넘으면 나머지를 이어 붙인다 (Notion 생성 시 제한).
    rest = children[100:]
    while rest:
        nl.call("PATCH", "/blocks/{}/children".format(page["id"]),
                {"children": rest[:100]})
        rest = rest[100:]
    return page["id"]


def publish_followup(scored, report, original_page_id, label, title_prefix=""):
    """후속 보고서를 **별도 페이지**로 발행한다.

    원본에 append 하지 않는 이유: DB 목록에서 원본의 옛 발행일 자리에
    그대로 머물러, 새 내용이 붙어도 알아챌 방법이 없기 때문이다.
    """
    cluster = scored.cluster
    now = datetime.now(KST).replace(microsecond=0)

    children = ([nl.callout([nl.rt("원본 보고서: "),
                             nl.rt(cluster.title[:80],
                                   link=nl.page_url(original_page_id))],
                            emoji="⬅️")]
                + [nl.divider()]
                + body_blocks(report)
                + source_blocks(cluster))

    page = nl.call("POST", "/pages", {
        "parent": {"database_id": _database_id()},
        "properties": {
            "제목": {"title": [nl.rt("{}↳ 후속 · {} ({})".format(
                title_prefix, cluster.title[:150], label))]},
            "발행일": {"date": {"start": now.isoformat()}},
            "유형": {"select": {"name": "후속"}},
            "관련 사건": {"relation": [{"id": original_page_id}]},
        },
        "children": children[:100],
    })
    return page["id"]


def refresh_status(original_page_id, scored, followups):
    """원본 최상단 상태 callout 을 후속 링크가 포함된 내용으로 교체한다.

    '추가'가 아니라 '교체'다 — Notion 은 맨 앞 삽입을 지원하지 않는다.
    """
    first = nl.call("GET", "/blocks/{}/children?page_size=1".format(
        original_page_id)).get("results", [])
    if not first or first[0]["type"] != "callout":
        return False
    block = status_callout(scored, followups)
    nl.call("PATCH", "/blocks/{}".format(first[0]["id"]),
            {"callout": block["callout"]})
    # 최종 활동일도 갱신한다 — 이 속성으로 정렬해야 진행 중인 사건이 위로 온다
    nl.call("PATCH", "/pages/{}".format(original_page_id), {
        "properties": {"최종 활동일": {
            "date": {"start": datetime.now(KST).replace(microsecond=0).isoformat()}}}
    })
    return True
