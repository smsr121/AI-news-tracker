#!/usr/bin/env python3
"""샘플 보고서를 실제 Notion 페이지로 발행한다 — 디자인 결정을 눈으로 하기 위한 도구.

    python scripts/preview_notion.py                    # 권장안(table + block bars)
    python scripts/preview_notion.py --variant code     # D-1 후보 비교
    python scripts/preview_notion.py --variant callout
    python scripts/preview_notion.py --bars emoji       # D-2 후보 비교
    python scripts/preview_notion.py --colored          # D-5: 근거별 callout 색
    python scripts/preview_notion.py --layout v2        # 2026-09-11 컨설팅안 (아이콘·커버·2열·토글)
    python scripts/preview_notion.py --cleanup          # 만든 샘플 전부 삭제

LLM 을 쓰지 않는다. 본문은 PRD 15장 예시를 하드코딩한 것이다.
파이프라인과 독립적이라 수집기가 없어도 돌아간다 — 디자인을 데이터보다 먼저 끝내기 위한 설계다.
"""

import argparse
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
from tracker import config, notion as nl  # noqa: E402
from tracker import chart  # noqa: E402  (scripts/chart.py — 커버 PNG)

THRESHOLD = ((config.scoring().get("profiles") or {})
             .get(config.scoring().get("active_profile", "a"), {})
             .get("threshold", 65))

KST = timezone(timedelta(hours=9))
MARK = "[미리보기]"          # 정리할 때 이 표식으로 찾는다

BARS = {
    "block": ("█", "░"),
    "shade": ("▓", "░"),
    "emoji": ("🟦", "⬜"),
}

# 그래프 라벨 — 내부 변수명(D/P/V)은 우리끼리 정한 기호라
# 처음 보는 사람에게 아무 의미가 없다. 읽어서 바로 이해되는 말로 바꾼다.
READABLE = {
    "확산 D": "여러 곳이 다룸",
    "1차출처 P": "공식 발표",
    "반응속도 V": "커뮤니티 반응",
}

# 발행 근거별 callout 색 (D-5 후보)
TRIGGER_COLOR = {
    "확산 우세": "green_background",
    "1차출처": "purple_background",
    "반응속도": "orange_background",
    "단독 돌파": "red_background",
}


# ── 샘플 데이터 (PRD 15장) ────────────────────────────────────

SAMPLE_MAIN = {
    "title": "OpenAI, GPT-5 발표",
    "score": 88.1,
    "trigger": "확산 우세",
    "sources": ["official", "news", "community"],
    "tags": ["모델"],
    "n_sources": 5,
    # (라벨, 정규화값, 기여점수, 비중%)
    "breakdown": [("확산 D", 0.92, 50.6, 57),
                  ("1차출처 P", 1.00, 25.0, 28),
                  ("반응속도 V", 0.62, 12.4, 14)],
    "bypass": None,
    "tldr": "GPT-5 공개. 성능보다 가격 구조 변화가 핵심 — 장문 생성 비용이 실행 가능 범위로.",
    # 인라인 표기: **굵게**  `코드`  문단 앞 __CAVEAT__ = 유보·경고 (회색)
    "body": [
        ("무슨 일인가", [
            "OpenAI가 새 대형 모델 `GPT-5`를 공개했다. 컨텍스트 창은 이전 세대보다 늘었고, "
            "추론 시간 확장(inference-time scaling)을 기본으로 적용했다고 밝혔다. "
            "API는 발표 당일부터 열렸으며 가격은 입력 100만 토큰당 **$X**, 출력 **$Y**로 공지됐다.",
        ]),
        ("왜 중요한가", [
            "이 발표가 바꾸는 것은 성능 수치보다 **가격 구조**다. 같은 성능대의 기존 모델 대비 "
            "출력 단가가 낮아지면서, 그동안 비용 때문에 미뤄졌던 장문 생성 작업이 실행 가능한 "
            "범위로 들어온다.",
            "__CAVEAT__다만 발표된 벤치마크는 자체 측정치다. 독립 검증이 나오기 전까지는 판단을 유보할 "
            "필요가 있다.",
        ]),
        ("세부 내용", [
            "컨텍스트 창은 **1M 토큰**. 최대 출력은 **128K**.",
            "기존 세대에서 쓰이던 고정 사고 예산 방식은 제거됐고, 노력 수준(`effort`)을 "
            "단계로 지정하는 방식으로 대체됐다.",
        ]),
        ("엇갈리는 시각", [
            "__QUOTE__벤치마크가 자체 측정이라 비교 기준이 불명확하다는 지적이 나왔다.",
            "__QUOTE__반면 초기 사용자들은 장문 작업에서 체감 차이가 크다는 반응을 보였다.",
        ]),
    ],
    "sources_list": [
        ("OpenAI", "Introducing GPT-5", "https://openai.com/index/introducing-gpt-5", True),
        ("Ars Technica", "OpenAI launches GPT-5", "https://arstechnica.com/ai/"),
        ("The Verge", "What GPT-5 changes", "https://www.theverge.com/ai-artificial-intelligence"),
    ],
}

SAMPLE_BYPASS = {
    "title": "오픈소스 모델 공개 — 커뮤니티 급확산",
    "score": 51.1,
    "trigger": "단독 돌파",
    "sources": ["community", "blogs"],
    "tags": ["모델"],
    "n_sources": 2,
    "breakdown": [("확산 D", 0.565, 31.1, 61),
                  ("반응속도 V", 1.00, 20.0, 39),
                  ("1차출처 P", 0.00, 0.0, 0)],
    "bypass": "커뮤니티 폭발",
    "tldr": "공식 발표 없는 가중치 공개. 점수 미달이지만 커뮤니티 반응이 중앙값의 7배라 단독 돌파.",
    "body": [
        ("무슨 일인가", [
            "공식 발표 없이 Hugging Face에 모델 가중치가 올라왔다. 게시 **3시간** 만에 "
            "r/LocalLLaMA와 Hacker News에서 동시에 상위권에 올랐다.",
        ]),
        ("왜 중요한가", [
            "점수는 51.1점으로 임계값에 한참 못 미친다. 그럼에도 발행된 이유는 "
            "반응 속도가 30일 중앙값의 **7.3배**로 단독 돌파 조건(5배)을 넘겼기 때문이다.",
            "__CAVEAT__정규화된 V는 1.0에서 천장을 치기 때문에, 이런 아웃라이어는 점수만으로는 "
            "걸러낼 수 없다. 이 사례가 단독 돌파 규칙이 필요한 이유를 보여준다.",
        ]),
    ],
    "sources_list": [
        ("Hacker News", "Show HN: new open weights model", "https://news.ycombinator.com/"),
        ("r/LocalLLaMA", "New model dropped", "https://www.reddit.com/r/LocalLLaMA/"),
    ],
}

SAMPLE_FOLLOWUP = {
    "title_suffix": "9/11",
    "body": [
        "발표 다음 날 독립 벤치마크 결과가 나왔다. 공개된 수치 중 두 항목에서 "
        "자체 측정치와 차이가 확인됐다.",
        "가격 정책도 일부 조정됐다. 배치 처리 할인율이 발표 시점과 다르게 공지됐다.",
    ],
    "sources_list": [
        ("Ars Technica", "Independent benchmarks of GPT-5", "https://arstechnica.com/ai/"),
    ],
}


# ── 렌더링 ────────────────────────────────────────────────────

def bar(value, style, width=10):
    filled_ch, empty_ch = BARS[style]
    n = max(0, min(width, round(value * width)))
    return filled_ch * n + empty_ch * (width - n)


# ── 세로 막대 그래프 ──────────────────────────────────────────
#
# Notion 에는 차트 블록이 없고 CSS 도 못 넣는다. 대신 rich_text 는
# 고정 팔레트 색을 지원하므로, 표의 각 칸에 색을 입힌 블록 문자를 쌓아
# 세로 막대를 만든다.
#
# 핵심: 블록 요소 문자(U+2581~U+2588)는 한 글자 안에서 아래부터 높이가 차오른다.
# 그래서 표의 행을 쌓지 않아도 한 줄에 세로 막대가 만들어진다.
STEPS = "▁▂▃▄▅▆▇█"   # 1/8 높이 → 꽉 참
BAR_WIDTH = 3         # 막대 하나의 가로 두께 (문자 반복 수)


def value_color(value):
    """값이 클수록 빨강. 파랑 → 노랑 → 빨강."""
    if value < 0.4:
        return "blue"
    if value < 0.7:
        return "yellow"
    return "red"


def bar_glyph(value):
    """값(0~1)을 높이 문자 하나로 바꾼다."""
    if value <= 0:
        return "▁", "gray"
    idx = min(len(STEPS) - 1, max(0, round(value * len(STEPS)) - 1))
    return STEPS[idx], value_color(value)


def vbar_table(breakdown):
    """세로 막대 그래프 (mini). 표 2행 — 막대 줄과 라벨 줄.

    가장 컴팩트하지만 표 셀은 본문 크기로 고정이라 막대가 작다.
    """
    bars, labels = [], []
    for label, value, _pts, _share in breakdown:
        glyph, color = bar_glyph(value)
        bars.append([nl.rt(glyph * BAR_WIDTH, color=color)])
        labels.append([nl.rt(label)])
    return nl.table([bars, labels], len(breakdown))


def vbar_big(breakdown):
    """세로 막대 그래프 (big). heading 블록으로 글자 자체를 키운다.

    표 셀은 폰트 크기를 못 바꾸므로 표를 쓰지 않는다.
    대신 비례폭 폰트라 라벨과 막대의 좌우 정렬은 정확하지 않다.
    """
    bar_rich, label_rich = [], []
    for i, (label, value, _pts, _share) in enumerate(breakdown):
        glyph, color = bar_glyph(value)
        if i:
            bar_rich.append(nl.rt("  "))
            label_rich.append(nl.rt("   "))
        bar_rich.append(nl.rt(glyph * BAR_WIDTH, color=color))
        label_rich.append(nl.rt(label))
    return [
        {"object": "block", "type": "heading_1",
         "heading_1": {"rich_text": bar_rich}},
        nl.paragraph(*label_rich),
    ]


# 세로로 보이려면 높이 > 폭 이어야 한다.
# 표 행 하나가 약 32px 이므로 8행이면 약 256px.
# 막대 폭은 좁게 가져가야 비율이 산다 — 3글자면 약 24px.
STACK_LEVELS = 8      # 픽셀 방식의 높이 단계
STACK_CELL = "███"    # 좁게. 넓히면 다시 가로 줄처럼 보인다


def stack_color(level):
    """막대 안에서 아래→위로 파랑 → 노랑 → 주황 → 빨강.

    Notion 팔레트는 10색 고정이고 임의 색상도 그라데이션도 못 넣는다.
    부드럽게 보이게 하려면 쓸 수 있는 색을 최대한 촘촘히 끼워 넣는 수밖에 없다.
    이 램프에 쓸 만한 건 blue / yellow / orange / red 넷이다.
    """
    ratio = level / STACK_LEVELS
    if ratio <= 0.25:
        return "blue"
    if ratio <= 0.50:
        return "yellow"
    if ratio <= 0.75:
        return "orange"
    return "red"


NBSP = " "       # 일반 공백은 줄 끝에서 잘릴 수 있어 non-breaking space 를 쓴다

# 이모지 사각형은 '색'이 아니라 '그림'이라 Notion 팔레트 제약을 받지 않는다.
# 배경색(파스텔 고정)이나 글자색으로는 낼 수 없는 진한 원색이 나온다.
EMOJI_SQUARE = {"blue": "🟦", "yellow": "🟨", "orange": "🟧",
                "red": "🟥", "gray": "⬜"}
EMOJI_WIDTH = 2   # 이모지는 글자 두 칸 폭이라 2개면 충분하다


def vbar_stack(breakdown, style="bg"):
    """세로 막대 그래프. 막대 하나가 셀 하나 안에 들어간다.

    단계마다 셀을 나누면 Notion 이 셀 경계선과 여백을 그려서 막대가 토막난다.
    그래서 한 셀 안에서 줄바꿈으로 쌓는다.

    칠하는 방법이 세 가지다. Notion 의 color 속성은 글자색이거나 배경색이거나
    둘 중 하나만 되므로(겹칠 수 없다) 진하기와 매끈함을 동시에 얻을 수 없다:

      style="bg"     배경색.   틈이 없지만 팔레트가 파스텔 고정이라 흐리다.
                               배경색은 형광펜 용도라 진한 값 자체가 존재하지 않는다.
      style="vivid"  글자색.   더 진하지만 줄 사이에 미세한 틈이 남는다.
      style="emoji"  이모지.   색이 아니라 그림이라 팔레트 제약을 안 받는다.
                               가장 진하지만 역시 줄 틈이 있고 크기를 못 줄인다.

    빈 단계도 같은 폭의 투명한 줄로 채워서 모든 막대가 바닥에 정렬되게 한다.
    """
    def fill(color, tail):
        if style == "emoji":
            return nl.rt(EMOJI_SQUARE[color] * EMOJI_WIDTH + tail)
        if style == "vivid":
            return nl.rt(STACK_CELL + tail, color=color)
        return nl.rt(NBSP * len(STACK_CELL) + tail, color=color + "_background")

    def blank(tail):
        pad = EMOJI_WIDTH * 2 if style == "emoji" else len(STACK_CELL)
        return nl.rt(NBSP * pad + tail)

    bar_cells = []
    for _label, value, _pts, _share in breakdown:
        filled_to = round(value * STACK_LEVELS)
        runs = []
        for level in range(STACK_LEVELS, 0, -1):
            tail = "" if level == 1 else "\n"
            if level <= filled_to:
                runs.append(fill(stack_color(level), tail))
            elif level == 1 and value <= 0:
                runs.append(fill("gray", tail))     # 값 0 의 바닥선
            else:
                runs.append(blank(tail))            # 자리만 차지해 바닥 정렬 유지
        bar_cells.append(runs)

    labels = [[nl.rt(READABLE.get(label, label))] for label, *_ in breakdown]
    return nl.table([bar_cells, labels], len(breakdown))


def score_blocks(sample, variant, bar_style):
    """D-1 후보별로 점수 분해를 렌더링한다."""
    bd = sample["breakdown"]
    total = sample["score"]
    thr = 75
    if sample["bypass"]:
        summary = f"{total} / 임계값 {thr} — 단독 돌파 ({sample['bypass']})"
    else:
        summary = f"{total} / 임계값 {thr}"

    if variant == "mini":
        return [vbar_table(bd)]

    if variant == "big":
        return vbar_big(bd)

    if variant in ("bg", "stack"):
        return [vbar_stack(bd, "bg")]

    if variant == "vivid":
        return [vbar_stack(bd, "vivid")]

    if variant == "emoji":
        return [vbar_stack(bd, "emoji")]

    if variant == "table":
        rows = [[label, bar(v, bar_style), f"{v:.2f}", f"{pts}점 ({share}%)"]
                for label, v, pts, share in bd]
        rows.append(["합계", "", "", summary])
        return [nl.table(rows, 4)]

    if variant == "code":
        lines = [f"발행 근거: {sample['trigger']}", ""]
        for label, v, pts, share in bd:
            lines.append(f"  {label:10} {bar(v, bar_style)}  {v:.2f}   {pts:>5}점 ({share:>2}%)")
        lines.append("  " + "─" * 42)
        lines.append(f"  합계 {summary}")
        return [nl.code("\n".join(lines))]

    # callout
    rich = [nl.rt(f"발행 근거: {sample['trigger']}\n", bold=True)]
    for label, v, pts, share in bd:
        rich.append(nl.rt(f"{label}  {bar(v, bar_style)}  {v:.2f}  {pts}점 ({share}%)\n"))
    rich.append(nl.rt(f"합계 {summary}"))
    return [nl.callout(rich, emoji="📊", color="gray_background")]


def body_blocks(sample):
    blocks = []
    for heading, paras in sample["body"]:
        blocks.append(nl.heading(heading, 2))
        for p in paras:
            if p.startswith("__QUOTE__"):
                blocks.append(nl.quote(p.replace("__QUOTE__", "")))
            else:
                blocks.append(nl.paragraph(nl.rt(p)))
    blocks.append(nl.heading("출처", 2))
    for outlet, title, url in sample["sources_list"]:
        blocks.append(nl.bullet(nl.rt(f"[{outlet}] "), nl.rt(title, link=url)))
    return blocks


def status_callout(sample, followups=None, color="gray_background"):
    """페이지 최상단 상태 바.

    Notion API 는 블록을 맨 앞에 삽입할 수 없다 (append 는 항상 끝, after 는
    특정 블록 뒤). 그래서 후속 링크를 나중에 위에 붙이려면 이 블록이
    페이지 생성 시점부터 존재해야 한다. 후속이 생기면 이 블록만 교체한다.
    """
    # 그래프에서 숫자를 뺐으므로 점수와 임계값은 여기로 옮긴다.
    if sample["bypass"]:
        line = (f"발행 근거: 단독 돌파 ({sample['bypass']})"
                f"  ·  {sample['score']}점 / 임계값 75")
    else:
        line = f"발행 근거: {sample['trigger']}  ·  {sample['score']}점 / 임계값 75"

    if followups:
        rich = [nl.rt(f"후속 보고서 {len(followups)}건 → ")]
        for i, (pid, label) in enumerate(followups):
            if i:
                rich.append(nl.rt(" · "))
            rich.append(nl.rt(label, link=nl.page_url(pid)))
        rich.append(nl.rt("\n" + line))
        return nl.callout(rich, emoji="📌", color=color)
    return nl.callout([nl.rt(line)], emoji="📊", color=color)


# ── v2 레이아웃 (2026-09-11 컨설팅안) ────────────────────────
#
# 방법론 요지 (Notion VIP · Thomas Frank):
#   위계는 대비로 — 덜 중요한 건 회색 글자나 토글 안으로 "내린다"
#   아이콘은 한 세트로 — 이모지 대신 네이티브 단색 아이콘
#   색은 팔레트 제한 — 근거별 색은 callout 배경이 아니라 아이콘 색으로
#   컬럼은 좁은 콘텐츠에만 — 폭 3글자짜리 막대 그래프가 딱 맞는다
#
# 페이지 아이콘·커버는 본문이 아니라 DB 목록 화면을 바꾼다.

TRIGGER_ICON = {
    "확산 우세": ("globe", "blue"),
    "1차출처": ("megaphone", "purple"),
    "반응속도": ("fire", "orange"),
    "단독 돌파": ("flash", "red"),
}
FOLLOWUP_ICON = ("redirect", "gray")

_INLINE = re.compile(r"(\*\*.+?\*\*|`.+?`)")


def rich(text, color=None):
    """**굵게** 와 `코드` 를 rich_text 로 푼다. color 는 전체에 적용."""
    out = []
    for part in _INLINE.split(text):
        if not part:
            continue
        if part.startswith("**"):
            out.append(nl.rt(part[2:-2], bold=True, color=color))
        elif part.startswith("`"):
            out.append(nl.rt(part[1:-1], code=True, color=color))
        else:
            out.append(nl.rt(part, color=color))
    return out


def para_v2(text):
    """__CAVEAT__ 문단은 회색 — 유보·경고는 위계를 내린다."""
    if text.startswith("__CAVEAT__"):
        return nl.paragraph(*rich(text[len("__CAVEAT__"):], color="gray"))
    return nl.paragraph(*rich(text))


def status_callout_v2(sample, followups=None):
    """상단 상태 callout. 근거는 아이콘 색으로, 배경은 없음(외곽선만)."""
    name, color = TRIGGER_ICON.get(sample["trigger"], ("chart", "gray"))
    trigger = (f"단독 돌파 ({sample['bypass']})" if sample["bypass"]
               else sample["trigger"])
    rich_ = [nl.rt(trigger, bold=True),
             nl.rt(f"  ·  {sample['score']}점 / 임계값 {THRESHOLD}")]
    if followups:
        rich_.append(nl.rt(f"\n후속 {len(followups)}건 → "))
        for i, (pid, label) in enumerate(followups[:3]):
            if i:
                rich_.append(nl.rt(" · "))
            rich_.append(nl.rt(label, link=nl.page_url(pid)))
        if len(followups) > 3:
            rich_.append(nl.rt(f" 외 {len(followups) - 3}건"))
    return nl.callout(rich_, icon_obj=nl.icon(name, color), color="default")


BAR_COL = 0.16   # 막대 컬럼 하나의 폭 비율. 셋이면 0.48. 컬럼 사이 여백 때문에 실제 폭은 비율보다 좁다

# 좁은 컬럼(약 90px)에서 자동 줄바꿈이 "커뮤니/티 반/응" 처럼 깨지므로
# 의미 단위로 미리 끊는다.
LABEL_2LINE = {
    "여러 곳이 다룸": "여러 곳이\n다룸",
    "공식 발표": "공식\n발표",
    "커뮤니티 반응": "커뮤니티\n반응",
}


def vbar_columns(breakdown, style="emoji"):
    """막대 하나 = 컬럼 하나. [(ratio, [blocks]), ...] 를 돌려준다.

    표를 쓰지 않는 이유: Notion 표는 열 최소 폭(약 120px)이 고정이라
    좁은 컬럼 안에 넣으면 가로 스크롤이 생긴다. 컬럼에는 그 제약이 없고
    막대들이 같은 줄 수로 위에서부터 쌓이므로 바닥 정렬도 그대로다.
    """
    def fill(color, tail):
        if style == "emoji":
            return nl.rt(EMOJI_SQUARE[color] * EMOJI_WIDTH + tail)
        if style == "vivid":
            return nl.rt(STACK_CELL + tail, color=color)
        return nl.rt(NBSP * len(STACK_CELL) + tail, color=color + "_background")

    def blank(tail):
        pad = EMOJI_WIDTH * 2 if style == "emoji" else len(STACK_CELL)
        return nl.rt(NBSP * pad + tail)

    cols = []
    for label, value, _pts, _share in breakdown:
        filled_to = round(value * STACK_LEVELS)
        runs = []
        for level in range(STACK_LEVELS, 0, -1):
            tail = "" if level == 1 else "\n"
            if level <= filled_to:
                runs.append(fill(stack_color(level), tail))
            elif level == 1 and value <= 0:
                runs.append(fill("gray", tail))
            else:
                runs.append(blank(tail))
        text = READABLE.get(label, label)
        cols.append((BAR_COL, [nl.paragraph(*runs),
                               nl.paragraph(nl.rt(LABEL_2LINE.get(text, text),
                                                  color="gray"))]))
    return cols


def head_v2(sample, followups=None, style="emoji"):
    """상단 한 줄: 막대 3개(컬럼 3개) + 오른쪽 상태·요약·출처 수."""
    meta = f"출처 {sample['n_sources']}곳  ·  " + "  ·  ".join(sample["sources"])
    right = [
        status_callout_v2(sample, followups),
        nl.paragraph(*rich(sample["tldr"])),
        nl.paragraph(nl.rt(meta, color="gray")),
    ]
    bars = vbar_columns(sample["breakdown"], style)
    return nl.columns(bars + [(round(1 - BAR_COL * len(bars), 2), right)])


def body_v2(sample):
    """무슨 일 / 왜 중요 은 펼침. 반론은 ⇄ callout. 세부·출처는 토글로 내린다."""
    sections = dict(sample["body"])
    blocks = []
    for key in ("무슨 일인가", "왜 중요한가"):
        if key in sections:
            blocks.append(nl.heading(key, 2))
            blocks += [para_v2(p) for p in sections[key]]

    if "엇갈리는 시각" in sections:
        blocks.append(nl.heading("엇갈리는 시각", 2))
        lines = [p.replace("__QUOTE__", "") for p in sections["엇갈리는 시각"]]
        rich_ = []
        for i, line in enumerate(lines):
            if i:
                rich_.append(nl.rt("\n"))
            rich_.append(nl.rt("— "))
            rich_ += rich(line)
        blocks.append(nl.callout(rich_, icon_obj=nl.icon("arrows left right", "gray"),
                                 color="default"))

    if "세부 내용" in sections:
        blocks.append(nl.heading("세부 내용", 2,
                                 children=[para_v2(p) for p in sections["세부 내용"]]))

    # 출처: 공식 발표 1건만 bookmark 카드, 나머지는 bullet
    src = []
    for entry in sample["sources_list"]:
        outlet, title, url = entry[:3]
        official = len(entry) > 3 and entry[3]
        if official:
            src.append(nl.bookmark(url, caption=f"공식 발표 · {outlet}"))
        else:
            src.append(nl.bullet(nl.rt(f"[{outlet}] ", color="gray"),
                                 nl.rt(title, link=url)))
    blocks.append(nl.heading("출처", 2, children=src))
    return blocks


def upload_cover(sample):
    """점수 온도 띠 PNG 를 만들어 올리고 file_upload id 를 돌려준다."""
    tmp = nl.ROOT / "data" / "_cover.png"
    chart.render_cover(str(tmp), sample["score"], THRESHOLD)
    return nl.upload_file(str(tmp))


def create_page_v2(db_id, sample, now, style="emoji"):
    name, color = TRIGGER_ICON.get(sample["trigger"], ("chart", "gray"))
    children = [head_v2(sample, style=style), nl.divider()] + body_v2(sample)
    page = nl.call("POST", "/pages", {
        "parent": {"database_id": db_id},
        "icon": nl.icon(name, color),
        "cover": {"type": "file_upload", "file_upload": {"id": upload_cover(sample)}},
        "properties": {
            "제목": {"title": [nl.rt(f"{MARK} {sample['title']}")]},
            "발행일": {"date": {"start": now.isoformat()}},
            "최종 활동일": {"date": {"start": now.isoformat()}},
            "유형": {"select": {"name": "원본"}},
            "점수": {"number": sample["score"]},
            "발행 근거": {"select": {"name": sample["trigger"]}},
            "소스": {"multi_select": [{"name": s} for s in sample["sources"]]},
            "태그": {"multi_select": [{"name": t} for t in sample["tags"]]},
            "출처 수": {"number": sample["n_sources"]},
        },
        "children": children[:100],
    })
    return page["id"]


def create_followup_v2(db_id, parent_id, parent_title, now):
    fu = SAMPLE_FOLLOWUP
    src = [nl.bullet(nl.rt(f"[{o}] ", color="gray"), nl.rt(t, link=u))
           for o, t, u in fu["sources_list"]]
    children = [
        nl.callout([nl.rt("원본 보고서: "),
                    nl.rt(parent_title, link=nl.page_url(parent_id)),
                    nl.rt(" (9/10)", color="gray")],
                   icon_obj=nl.icon(*FOLLOWUP_ICON), color="default"),
        nl.divider(),
        nl.heading("새로 밝혀진 것", 2),
        *[para_v2(p) for p in fu["body"]],
        nl.heading("출처", 2, children=src),
    ]
    page = nl.call("POST", "/pages", {
        "parent": {"database_id": db_id},
        "icon": nl.icon(*FOLLOWUP_ICON),
        "properties": {
            "제목": {"title": [nl.rt(f"{MARK} ↳ 후속 · {parent_title} ({fu['title_suffix']})")]},
            "발행일": {"date": {"start": (now + timedelta(days=1)).isoformat()}},
            "유형": {"select": {"name": "후속"}},
            "관련 사건": {"relation": [{"id": parent_id}]},
        },
        "children": children,
    })
    return page["id"]


def find_status_callout(page_id):
    """v1 은 첫 블록이 callout, v2 는 column_list 안 오른쪽 컬럼의 첫 callout."""
    first = nl.call("GET", f"/blocks/{page_id}/children?page_size=1").get("results", [])
    if not first:
        return None
    if first[0]["type"] == "callout":
        return first[0]["id"]
    if first[0]["type"] == "column_list":
        cols = nl.call("GET", f"/blocks/{first[0]['id']}/children").get("results", [])
        for col in cols:
            for b in nl.call("GET", f"/blocks/{col['id']}/children").get("results", []):
                if b["type"] == "callout":
                    return b["id"]
    return None


def refresh_status_callout_v2(parent_id, sample, followups):
    bid = find_status_callout(parent_id)
    if not bid:
        raise RuntimeError("상태 callout 을 찾지 못했다 — 페이지 구조가 예상과 다르다")
    block = status_callout_v2(sample, followups)
    nl.call("PATCH", f"/blocks/{bid}", {"callout": block["callout"]})


def create_page(db_id, sample, variant, bar_style, colored, now):
    color = (TRIGGER_COLOR.get(sample["trigger"], "gray_background")
             if colored else "gray_background")
    children = ([status_callout(sample, None, color)]
                + score_blocks(sample, variant, bar_style)
                + [nl.divider()] + body_blocks(sample))

    trigger = sample["trigger"]
    page = nl.call("POST", "/pages", {
        "parent": {"database_id": db_id},
        "properties": {
            "제목": {"title": [nl.rt(f"{MARK} {sample['title']}")]},
            "발행일": {"date": {"start": now.isoformat()}},
            "최종 활동일": {"date": {"start": now.isoformat()}},
            "유형": {"select": {"name": "원본"}},
            "점수": {"number": sample["score"]},
            "발행 근거": {"select": {"name": trigger}},
            "소스": {"multi_select": [{"name": s} for s in sample["sources"]]},
            "태그": {"multi_select": [{"name": t} for t in sample["tags"]]},
            "출처 수": {"number": sample["n_sources"]},
        },
        "children": children[:100],
    })
    return page["id"], color


def create_followup(db_id, parent_id, parent_title, now):
    fu = SAMPLE_FOLLOWUP
    children = [
        nl.callout([nl.rt("원본 보고서: "),
                    nl.rt(parent_title, link=nl.page_url(parent_id)),
                    nl.rt(" (9/10)")], emoji="⬅️"),
        nl.divider(),
        nl.heading("새로 밝혀진 것", 2),
    ]
    for p in fu["body"]:
        children.append(nl.paragraph(nl.rt(p)))
    children.append(nl.heading("출처", 2))
    for outlet, title, url in fu["sources_list"]:
        children.append(nl.bullet(nl.rt(f"[{outlet}] "), nl.rt(title, link=url)))

    page = nl.call("POST", "/pages", {
        "parent": {"database_id": db_id},
        "properties": {
            "제목": {"title": [nl.rt(f"{MARK} ↳ 후속 · {parent_title} ({fu['title_suffix']})")]},
            "발행일": {"date": {"start": (now + timedelta(days=1)).isoformat()}},
            "유형": {"select": {"name": "후속"}},
            "관련 사건": {"relation": [{"id": parent_id}]},
        },
        "children": children,
    })
    return page["id"]


def refresh_status_callout(parent_id, sample, followups, color="gray_background"):
    """원본 최상단 상태 callout 을 후속 링크가 포함된 내용으로 교체한다.

    맨 앞 삽입이 불가능하므로 '추가'가 아니라 '교체'다 — 그래서 페이지 생성 시
    이 블록을 미리 만들어 둔다 (status_callout 참조).
    """
    first = nl.call("GET", f"/blocks/{parent_id}/children?page_size=1").get("results", [])
    if not first or first[0]["type"] != "callout":
        raise RuntimeError("최상단 callout 을 찾지 못했다 — 페이지 구조가 예상과 다르다")
    block = status_callout(sample, followups, color)
    nl.call("PATCH", f"/blocks/{first[0]['id']}", {"callout": block["callout"]})


def cleanup(db_id):
    print("\n미리보기 페이지 정리\n" + "─" * 52)
    res = nl.call("POST", f"/databases/{db_id}/query", {"page_size": 100})
    n = 0
    for page in res.get("results", []):
        title = "".join(t.get("plain_text", "")
                        for t in page["properties"]["제목"]["title"])
        if MARK in title:
            nl.call("PATCH", f"/pages/{page['id']}", {"archived": True})
            nl.ok(f"삭제: {title[:50]}")
            n += 1
    print("─" * 52)
    print(f"{n}건 정리됨.\n")
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--variant",
                    choices=["emoji", "vivid", "bg", "big", "mini", "table", "code", "callout"],
                    default="emoji", help="D-1: 점수 분해 표현 방식")
    ap.add_argument("--bars", choices=list(BARS), default="block",
                    help="D-2: 막대 문자")
    ap.add_argument("--colored", action="store_true",
                    help="D-5: 발행 근거별 callout 색 적용")
    ap.add_argument("--layout", choices=["v1", "v2"], default="v1",
                    help="v2: 아이콘·커버·2열·토글 (2026-09-11 컨설팅안)")
    ap.add_argument("--cleanup", action="store_true", help="만든 샘플 전부 삭제")
    args = ap.parse_args()

    text = (nl.ROOT / "config" / "notion.yaml").read_text(encoding="utf-8")
    m = re.search(r'database:\s*\n\s*id:\s*"([^"]+)"', text)
    if not m:
        nl.fail("config/notion.yaml 에 database.id 가 없다. 먼저 create_db.py 를 실행할 것.")
        return 1
    db_id = m.group(1)

    if args.cleanup:
        return cleanup(db_id)

    now = datetime.now(KST).replace(microsecond=0)

    if args.layout == "v2":
        print("\n미리보기 발행  (layout=v2)\n" + "─" * 52)
        style = args.variant if args.variant in ("emoji", "vivid", "bg") else "emoji"
        main_id = create_page_v2(db_id, SAMPLE_MAIN, now, style)
        nl.ok(f"원본 — {SAMPLE_MAIN['title']} ({SAMPLE_MAIN['score']}점)")
        create_page_v2(db_id, SAMPLE_BYPASS, now, style)
        nl.ok(f"단독 돌파 — {SAMPLE_BYPASS['title']} ({SAMPLE_BYPASS['score']}점)")
        fu_id = create_followup_v2(db_id, main_id, SAMPLE_MAIN["title"], now)
        nl.ok("후속 — 별도 페이지 + Relation 연결")
        refresh_status_callout_v2(main_id, SAMPLE_MAIN, [(fu_id, "9/11 벤치마크 반박")])
        nl.ok("원본 상태 callout 을 후속 링크 포함으로 교체")
        print("─" * 52)
        print(f"DB:  {nl.page_url(db_id)}")
        print("\n확인 후 정리:  python scripts/preview_notion.py --cleanup\n")
        return 0

    print(f"\n미리보기 발행  (variant={args.variant}, bars={args.bars},"
          f" colored={args.colored})\n" + "─" * 52)

    main_id, color = create_page(db_id, SAMPLE_MAIN, args.variant, args.bars, args.colored, now)
    nl.ok(f"원본 — {SAMPLE_MAIN['title']} ({SAMPLE_MAIN['score']}점)")

    bypass_id, _ = create_page(db_id, SAMPLE_BYPASS, args.variant, args.bars, args.colored, now)
    nl.ok(f"단독 돌파 — {SAMPLE_BYPASS['title']} ({SAMPLE_BYPASS['score']}점)")

    fu_id = create_followup(db_id, main_id, SAMPLE_MAIN["title"], now)
    nl.ok("후속 — 별도 페이지 + Relation 연결")

    refresh_status_callout(main_id, SAMPLE_MAIN, [(fu_id, "9/11 벤치마크 반박")], color)
    nl.ok("원본 최상단 상태 callout 을 후속 링크 포함으로 교체")

    print("─" * 52)
    print(f"DB:  {nl.page_url(db_id)}")
    print("\n확인 후 정리:  python scripts/preview_notion.py --cleanup\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
