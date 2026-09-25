"""한글 심층 보고서 생성 — 파이프라인에서 LLM 을 쓰는 유일한 단계.

입력: 채점된 클러스터 + 본문 추출 결과
출력: {"title": 한국어 제목, "tldr": str, "sections": [(섹션 제목, [문단, ...]), ...]}  — publish.py 가 그대로 받는다

프롬프트의 톤·구조·규칙은 코드가 아니라 config/report.yaml 에 있다.
문장 하나 고치려고 파이썬 파일을 열지 않게 하려는 것이다.

provider 는 llm.py 가 숨긴다. 이 모듈은 Gemini 인지 Claude 인지 모른다.

LLM 없이 발행 경로만 검증하던 임시 생성기(report_stub, 2026-09-11)를 대체했다.
"""

import json

from .. import config, llm
from . import extract

def _system_prompt():
    cfg = config.report().get("issue_report") or {}
    sections = [s for s in cfg.get("sections") or [] if s["key"] != "sources"]
    lines = [
        (cfg.get("role") or "너는 AI 산업 동향을 추적하는 한국어 보고서 작성자다.").strip(),
        "",
        "아래 자료를 읽고 지정된 구조의 JSON 으로만 답한다. JSON 밖에 아무것도 쓰지 않는다.",
        "",
        "## 출력 JSON 구조",
        "{",
        '  "title": "한국어 제목. 40자 이내. 누가 무엇을 했는지가 드러나게. 제품명·회사명은 원문 그대로. 낚시 금지.",',
        '  "tldr": "한 줄 요약. 60자 이내. 무슨 일인지와 왜 중요한지를 한 문장에.",',
    ]
    for sec in sections:
        lines.append('  "{}": "...",'.format(sec["key"]))
    lines[-1] = lines[-1].rstrip(",")
    lines += ["}", "", "## 각 섹션이 답해야 할 것"]
    for sec in sections:
        guide = " ".join((sec.get("guide") or "").split())
        cap = sec.get("max_chars")
        tail = []
        if cap:
            tail.append("{}자 이내".format(cap))
        if sec.get("optional"):
            tail.append("해당 없으면 빈 문자열")
        lines.append("- {} ({}): {}{}".format(
            sec["key"], sec["heading"], guide, "  [{}]".format(" · ".join(tail)) if tail else ""))
    lines += ["",
              "각 값은 한국어 문단이다. 문단을 나누려면 \\n\\n 을 쓴다.",
              "",
              "## 배경지식 규칙",
              "- knowledge 가 허용된 섹션(배경)에서만 자료 밖의 지식을 쓴다. 그 문단 끝에 (배경지식) 을 붙인다.",
              "- 배경지식으로는 수치·날짜·인용을 쓰지 않는다. 확신이 없으면 쓰지 않는다.",
              "- 그 외 섹션은 자료에 있는 것만. 자료에 없으면 '자료에 없다'고 쓴다.",
              "",
              "## 인라인 표기 (Notion 에서 서식으로 바뀐다)",
              "- 핵심 수치·제품명·결정적 단어는 **굵게** 로 감싼다. 한 문단에 1~2개만.",
              "- 코드·모델 ID·API 이름·파일명은 `백틱` 으로 감싼다.",
              "- 유보·경고·한계를 말하는 문단은 맨 앞에 __CAVEAT__ 를 붙인다 (회색으로 낮춰 보인다).",
              "", "## 문체 규칙"]
    for rule in cfg.get("style") or []:
        lines.append("- " + rule)
    lines += ["", "## 저작권"]
    for rule in cfg.get("copyright") or []:
        lines.append("- " + rule)
    lines += ["", "## 절대 규칙",
              "- 자료에 없는 사실을 만들지 않는다 (배경지식 규칙의 예외만 허용).",
              "- 자료가 영어면 한국어로 옮기되 고유명사·제품명은 원문 그대로 둔다.",
              "- 수치는 자료의 값을 그대로 쓴다."]
    return "\n".join(lines)


def _user_prompt(scored, bodies):
    c = scored.cluster
    v = scored.vars
    parts = [
        "# 사건",
        "제목: {}".format(c.title),
        "다룬 소스: {}곳 — {}".format(c.n_sources_raw, ", ".join(sorted(c.source_keys))),
        "채점: 확산 {:.2f} · 공식발표 {:.2f} · 커뮤니티 반응 {:.2f}{}".format(
            v.get("D", 0), v.get("P", 0), v.get("V", 0),
            " · HN {}점/{}댓글".format(v["hn_points"], v.get("hn_comments", 0))
            if v.get("hn_points") else ""),
        "",
        "# 자료",
    ]
    for i, (item, text, note) in enumerate(bodies, 1):
        when = item.published_at.strftime("%Y-%m-%d") if item.published_at else "?"
        kind = "커뮤니티 반응" if note.startswith("HN 댓글") else "기사·발표"
        parts += ["",
                  "## 자료 {} ({}) — [{}] {}".format(i, kind, item.source_key, item.title),
                  "URL: {}  ·  게시: {}  ·  본문: {}".format(item.url, when, note),
                  "",
                  text or "(본문 없음)"]
    return "\n".join(parts)


def build(scored, bodies=None):
    """보고서를 만든다. {"tldr": str, "sections": [(heading, [문단...]), ...]}

    섹션 순서·이름·필수 여부는 config/report.yaml issue_report.sections 가 정한다.
    publish.py 는 같은 설정에서 표시 방식(render)을 읽는다 — 섹션을 추가·삭제·
    재배열할 때 파이썬을 열 필요가 없다.
    """
    cfg = config.report().get("issue_report") or {}
    if bodies is None:
        bodies = extract.extract_cluster(scored.cluster)

    data = llm.generate_json(_system_prompt(), _user_prompt(scored, bodies))
    if not isinstance(data, dict):
        data = {}
    tldr = (data.get("tldr") or "").strip()
    title = (data.get("title") or "").strip()

    sections = []
    for sec in cfg.get("sections") or []:
        key = sec["key"]
        if key == "sources":
            continue                       # 출처는 publish.py 가 항목에서 직접 만든다
        text = (data.get(key) or "").strip()
        if not text:
            if sec.get("optional"):
                continue
            text = "자료에 해당 내용이 없다."
        paragraphs = [p.strip() for p in text.split("\n\n") if p.strip()]
        sections.append((sec["heading"], paragraphs))
    return {"title": title, "tldr": tldr, "sections": sections}


def followup(scored, bodies=None, original_summary=""):
    """후속 보고서 — 새로 밝혀진 것만. 원본에 있는 내용은 반복하지 않는다."""
    cfg = config.report().get("followup") or {}
    if bodies is None:
        bodies = extract.extract_cluster(scored.cluster, limit=3)
    lo, hi = cfg.get("length_chars", [200, 500])
    # 프롬프트에 JSON 예시가 들어가므로 .format 을 쓰지 않는다.
    # 2026-09-25: 인접 문자열 리터럴이 컴파일 타임에 합쳐져 .format 이 예시의
    # '}' 를 만났고, ValueError 로 후속 발행이 3회 연속 실패했다.
    system = ("너는 AI 산업 동향 보고서의 후속 소식 작성자다. JSON 으로만 답한다.\n"
              '{"whats_new": "새로 밝혀진 것만. ' + (cfg.get("guide") or "") + '"}\n'
              "분량 " + str(lo) + "~" + str(hi) + "자. 한국어 평서형.")
    # 문체 규칙은 원본과 공유한다 — 2026-09-25 첫 후속이 "제미나이 3.8 라이브" 로
    # 제품명을 음차했다. 원본 프롬프트에만 있던 규칙이라서다.
    style = (config.report().get("issue_report") or {}).get("style") or []
    if style:
        system += "\n\n## 문체 규칙\n" + "\n".join("- " + s for s in style)

    user = _user_prompt(scored, bodies)
    if original_summary:
        user = "# 원본 보고서에 이미 있는 내용 (반복 금지)\n{}\n\n".format(original_summary) + user
    data = llm.generate_json(system, user)
    text = (data.get("whats_new") or "").strip() if isinstance(data, dict) else ""
    paragraphs = [p.strip() for p in text.split("\n\n") if p.strip()] or ["자료에 새 내용이 없다."]
    return [("새로 밝혀진 것", paragraphs)]
