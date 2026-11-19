"""변경 로그 항목을 한글로 정리해 「내 도구 변경사항」 DB 에 올린다.

    n, skipped = changes.publish(items)

보고서 파이프라인과 다른 점:
  - 심층 서술이 없다. 항목 하나 = DB 한 행이고 페이지 본문은 비어 있다.
  - 채점이 없다. 내가 쓰는 도구의 변경 로그에 올랐으면 그것으로 충분하다.
  - LLM 은 번역·분류만 한다 (제목 한 줄, 종류, 영향). 한 번에 전부 묻는다.

원문(영어)을 속성에 함께 저장한다. 한 줄 요약이 틀렸을 때 대조할 수 있어야
하고, 요약은 LLM 이 만든 것이라 항상 의심 가능해야 한다.
"""

import re
from datetime import datetime, timedelta, timezone

from .. import config, llm, notion as nl
from ..collectors import changelog
from . import publish

KST = timezone(timedelta(hours=9))

KINDS = ["모델 교체", "폐기 예고", "가격", "신기능", "UI 변경", "한도", "기타"]
IMPACTS = ["바로 영향", "알아둘 것", "참고"]


def _database_id():
    text = (config.ROOT / "config" / "notion.yaml").read_text(encoding="utf-8")
    m = re.search(r'changes_database:\s*\n\s*id:\s*"([^"]+)"', text)
    if not m:
        raise RuntimeError("config/notion.yaml 에 changes_database.id 가 없다. "
                           "scripts/create_changes_db.py 를 먼저 돌릴 것.")
    return m.group(1)


def _system_prompt():
    return "\n".join([
        "너는 AI 도구를 쓰는 사람의 비서다. 공식 변경 로그 항목을 한국어로 정리한다.",
        "",
        "읽는 사람은 **개발자가 아니다.** ChatGPT·Claude·Gemini 를 앱으로 쓰는 사람이다.",
        "- 전문용어를 그대로 옮기지 않는다. 풀어서 쓴다.",
        "  (예: \"엔드포인트가 deprecated 됐다\" → \"이 기능은 더 이상 쓸 수 없다\")",
        "- 제품명·모델명은 원문 그대로 두되, 그 외 영어는 한국어로 옮긴다.",
        "- 개발자만 쓰는 기능이면 그 사실을 한 줄로 밝힌다",
        "  (예: \"직접 API 를 연결해 쓰는 사람에게만 해당한다\").",
        "",
        "각 항목에 대해:",
        '  "title" — 한국어 한 줄, 40자 이내. 무엇이 어떻게 바뀌었는지가 드러나게.',
        "            제품명·모델 ID·숫자는 원문 그대로 둔다. 음차하지 않는다.",
        '  "before" — 변경 **전** 상태. 25자 이내.',
        "            원문에 전 상태가 적혀 있으면 그대로 (예: \"$0.20/백만 토큰\", \"4단계\").",
        "            새로 생긴 기능이라 전 상태가 없으면 \"없음\".",
        "            원문만으로 알 수 없으면 빈 문자열. 추측해서 적지 않는다.",
        '  "after" — 변경 **후** 상태. 25자 이내. 같은 기준으로.',
        '  "detail" — 무엇이 어떻게 바뀌었는지 2~3문장. **이전에는 어땠는지부터 쓴다.**',
        "            \"이전에는 ~했다. 이제는 ~한다.\" 꼴로 대비가 드러나게.",
        "            마지막 문장에 이것이 **나에게** 무슨 뜻인지 한 줄 — 뭘 할 수 있게 됐는지,",
        "            뭘 못 하게 됐는지, 아무 영향 없으면 그렇다고.",
        "            원문에 없는 것을 지어내지 않는다. 모르면 바뀐 사실만 쓴다.",
        "            제품명·모델 ID·API 이름·숫자·단위는 원문 그대로. 영어 일반 단어"
        "(five, beta 등)는 한국어로 옮긴다.",
        "            before 와 after 는 같은 축을 재야 한다 — 가격이면 둘 다 가격,",
        "            단계 수면 둘 다 단계 수. 한쪽만 단위가 다르면 비교가 안 된다.",
        '  "kind"  — ' + " / ".join(KINDS),
        '  "impact" — ' + " / ".join(IMPACTS),
        "",
        "kind 고르는 법:",
        "- 모델이 다른 모델로 바뀌거나 기본값이 교체되면 '모델 교체'",
        "- 폐기(deprecated)·종료 예정·마이그레이션 권고는 '폐기 예고'",
        "- 가격·토큰 비용·무료 한도 변화는 '가격'",
        "- 쓸 수 있는 기능이 늘면 '신기능', 화면·조작이 바뀌면 'UI 변경'",
        "- 요청 한도·컨텍스트 길이·동시 실행 수는 '한도'",
        "",
        "impact 고르는 법:",
        "- 지금 쓰는 설정이나 코드를 고쳐야 하면 '바로 영향'",
        "- 곧 그래야 하거나 알고 있어야 하면 '알아둘 것'",
        "- 내가 안 쓰는 기능이거나 참고용이면 '참고'",
        "",
        "SDK 내부 변경·버그 수정·사소한 문구 수정은 '기타' + '참고' 로 둔다.",
        "",
        'JSON 으로만 답한다: {"1": {"title": "...", "before": "...", "after": "...", "detail": "...", "kind": "...", "impact": "..."}, "2": ...}',
    ])


def summarize(items):
    """items 에 title_ko / kind / impact 를 채운다. 실패하면 원문 기반으로 채운다."""
    if not items:
        return
    lines = []
    for i, it in enumerate(items, 1):
        lines.append("{}. [{} · {}] {}\n   {}".format(
            i, it["product"], it["source_name"], it["label"], it["text"][:700]))
    try:
        data = llm.generate_json(_system_prompt(), "\n\n".join(lines))
    except llm.LLMError as e:
        print("  요약 실패 ({}) — 원문 앞부분을 제목으로 쓴다".format(str(e)[:60]))
        data = {}
    if not isinstance(data, dict):
        data = {}
    for i, it in enumerate(items, 1):
        got = data.get(str(i)) if isinstance(data.get(str(i)), dict) else {}
        title = (got.get("title") or "").strip()
        kind = (got.get("kind") or "").strip()
        impact = (got.get("impact") or "").strip()
        it["before"] = (got.get("before") or "").strip()[:80]
        it["after"] = (got.get("after") or "").strip()[:80]
        it["detail"] = (got.get("detail") or "").strip()[:900]
        it["title_ko"] = title[:120] or " ".join(it["text"].split())[:80]
        it["kind"] = kind if kind in KINDS else "기타"
        it["impact"] = impact if impact in IMPACTS else "참고"


def publish_items(items, dry=False):
    """DB 에 행을 추가한다. 발행한 건수를 돌려준다."""
    if not items:
        return 0
    db_id = _database_id()
    n = 0
    for it in items:
        when = changelog.parse_label(it["label"]) or datetime.now(KST).date()
        props = {
            "제목": {"title": [nl.rt(it["title_ko"])]},
            "제품": {"select": {"name": it["product"]}},
            "종류": {"select": {"name": it["kind"]}},
            "영향": {"select": {"name": it["impact"]}},
            "날짜": {"date": {"start": when.isoformat()}},
            "이전": {"rich_text": [nl.rt(it.get("before") or "—")]},
            "이후": {"rich_text": [nl.rt(it.get("after") or "—")]},
            "출처": {"url": it["url"]},
            "원문": {"rich_text": [nl.rt(it["text"][:1900])]},
        }
        props.update(publish.period_props(datetime(when.year, when.month, when.day)))
        if dry:
            print("  [dry] {:9} {:8} {}".format(it["product"], it["kind"], it["title_ko"][:42]))
            print("          {} → {}".format(it.get("before") or "—", it.get("after") or "—"))
            if it.get("detail"):
                print("          {}".format(it["detail"][:90]))
            n += 1
            continue
        # 속성은 훑어보기용(표), 페이지 본문은 읽기용. 표만 두면 "뭐가 어떻게
        # 바뀌었는지"가 두 칸짜리 토막으로만 남는다 (사용자 지적, 2026-11-19).
        children = []
        if it.get("detail"):
            children.append(nl.paragraph(nl.rt(it["detail"])))
        children.append(nl.paragraph(
            nl.rt("이전  ", color="gray"), nl.rt(it.get("before") or "—"),
            nl.rt("   →   ", color="gray"), nl.rt(it.get("after") or "—", bold=True)))
        # 원문(영어)은 본문에 넣지 않는다 (사용자 지시, 2026-11-19).
        # 속성에는 남겨 둔다 — 요약 방식을 바꿀 때 재수집 없이 다시 쓰기 위해서다.
        children.append(nl.divider())
        children.append(nl.bookmark(it["url"], caption=it["source_name"]))
        nl.call("POST", "/pages", {"parent": {"database_id": db_id},
                                   "properties": props, "children": children})
        print("  {:9} {:8} {}".format(it["product"], it["kind"], it["title_ko"][:42]))
        print("          {} → {}".format(it.get("before") or "—", it.get("after") or "—"))
        n += 1
    if not dry and n:
        publish.sort_period_options(db_id)
    return n
