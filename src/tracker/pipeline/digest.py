"""주간 다이제스트 — 임계값 아래에 머문 것을 놓치지 않기 위한 안전망.

심층 보고서는 "여러 곳이 다루는 큰 사건"만 다룬다. 그러면 이런 것이 빠진다:
  - 작지만 흥미로운 기술 출시 (HN 에서만 잠깐 뜨거웠던 것)
  - 소스 2곳까지는 붙었지만 임계값엔 못 미친 것
  - 점수는 높았는데 단독 돌파도 임계값도 살짝 못 넘은 것

2026-09-17 의 "Jev Ultrafast" 가 그 예다. browser-use 의 브라우저 에이전트로
HN 77→89점, 첫날 V_ratio 13.8배였지만 다른 소스가 다루지 않아 44→23점으로
내려갔고 아무 데도 표시되지 않았다. 사용자는 다른 경로로 알았다.

이 모듈은 **수집하지 않는다.** 이미 쌓인 채점 로그만 읽는다.
LLM 은 딱 한 번 — 항목 전체에 "무엇에 관한 것인지" 한 줄씩 붙일 때만
(describe). 실패해도 다이제스트는 나간다.

핵심 설계: 채점 로그는 하루 한 스냅샷이라 **날짜별 파일을 전부 훑으면
그 사건의 일별 이력이 나온다.** V_ratio 같은 순간 신호는 최신 값이 아니라
이력 중 최댓값으로 봐야 잡힌다. 백테스트(replay)가 최신 행만 쓰는 것과 다르다.
"""

import json
from datetime import datetime, timedelta, timezone

from .. import config

KST = timezone(timedelta(hours=9))


def _log_dir():
    cfg = config.scoring().get("logging") or {}
    pattern = cfg.get("path", "logs/scores/{date}.jsonl")
    return (config.ROOT / pattern.format(date="x")).parent


def _published_ids():
    """실제로 Notion 에 발행된 클러스터 (data/published.json)."""
    path = config.ROOT / "data" / "published.json"
    if not path.exists():
        return set()
    try:
        return set(json.loads(path.read_text(encoding="utf-8")).keys())
    except (json.JSONDecodeError, OSError):
        return set()


def load_history(days=7, until=None):
    """{cluster_id: [(date, row), ...]} — 날짜별 이력. 최신 행만 남기지 않는다.

    until 은 창의 마지막 날(date). 지나간 주를 다시 만들 때 쓴다.
    """
    log_dir = _log_dir()
    if not log_dir.exists():
        return {}
    end = until or datetime.now(timezone.utc).date()
    cutoff = (end - timedelta(days=days - 1)).strftime("%Y-%m-%d")
    last = end.strftime("%Y-%m-%d")
    hist = {}
    for path in sorted(log_dir.glob("*.jsonl")):
        day = path.stem
        if day < cutoff or day > last:
            continue
        with open(path, encoding="utf-8") as f:
            for line in f:
                try:
                    r = json.loads(line)
                except json.JSONDecodeError:
                    continue
                hist.setdefault(r["cluster_id"], []).append((day, r))
    return hist


def build(days=7, until=None):
    """다이제스트 항목을 고른다.

    돌려주는 것: {"window": (시작, 끝), "sections": [(제목, [항목...]), ...]}
    항목: {"title", "url", "score", "peak_score", "sources", "why", "date"}
    """
    cfg = (config.report().get("weekly_digest") or {})
    min_score = cfg.get("min_score", 40)
    min_vratio = cfg.get("min_v_ratio", 5)
    max_items = cfg.get("max_items", 15)

    hist = load_history(days, until)
    published = _published_ids()

    launch, talk, near, spread = [], [], [], []
    for cid, rows in hist.items():
        # 심층 보고서로 갈 것(발행 판정)은 다이제스트에서 뺀다
        if cid in published or any(r.get("published_by") for _d, r in rows):
            continue
        latest_day, latest = rows[-1]
        peak_day, peak = max(rows, key=lambda x: x[1]["scores"].get("a", 0))
        peak_score = peak["scores"].get("a", 0)
        peak_vr = max(r["vars"].get("V_ratio", 0) for _d, r in rows)
        peak_vr_day = max(rows, key=lambda x: x[1]["vars"].get("V_ratio", 0))[0]
        hn = max(r["vars"].get("hn_points", 0) for _d, r in rows)
        n_raw = max(r["vars"].get("n_sources_raw", 0) for _d, r in rows)

        item = {
            "title": latest["title"],
            "url": (latest.get("urls") or [""])[0],
            "score": latest["scores"].get("a", 0),
            "peak_score": peak_score,
            "sources": sorted(set(s for _d, r in rows for s in r.get("sources", []))),
            "hn": hn,
            "date": peak_day,
        }

        # 우선순위: 순간 폭발 > 확산 > 점수. 하나에만 넣는다.
        if peak_vr >= min_vratio:
            item["why"] = "{} 에 반응 속도 {:.0f}배 (HN {}점)".format(
                peak_vr_day[5:].replace("-", "/"), peak_vr, hn)
            # 순간 폭발은 한 주에 40건 가까이 나온다 (중앙값이 낮아 게시 직후
            # 20점만 받아도 100배). 배수로 줄 세우면 의견글이 위에 깔리고
            # 도구 출시가 밀린다. 성격을 나누고 HN 점수로 줄 세운다.
            if _is_launch(item):
                launch.append((hn, item))
            else:
                talk.append((hn, item))
        elif n_raw >= 2:
            item["why"] = "{}곳이 다룸 — 임계값 미달 ({:.0f}점)".format(n_raw, peak_score)
            spread.append((n_raw, peak_score, item))
        elif peak_score >= min_score:
            item["why"] = "최고 {:.0f}점 — 임계값 미달".format(peak_score)
            near.append((peak_score, item))

    launch.sort(key=lambda x: -x[0])
    talk.sort(key=lambda x: -x[0])
    spread.sort(key=lambda x: (-x[0], -x[1]))
    near.sort(key=lambda x: -x[0])

    # 섹션마다 칸을 따로 둔다. 한 섹션이 전부 먹으면 나머지가 0건이 된다.
    # 출시 칸을 넓게 둔다. 다이제스트의 목적은 "놓쳤나 확인"이라
    # 간결함보다 완전성이 우선이다. 한 줄씩이라 20건도 2분이면 훑는다.
    # (2026-09-20: Jev Ultrafast 가 HN 89점으로 출시 후보 11건 중 7위 — 6칸이면 잘렸다)
    caps = cfg.get("section_caps") or {"launch": 20, "talk": 5, "spread": 4, "near": 3}
    sections = [
        ("출시·도구", [i for _h, i in launch][:caps["launch"]]),
        ("논의·의견", [i for _h, i in talk][:caps["talk"]]),
        ("여러 곳이 다뤘지만 미달", [i for _n, _s, i in spread][:caps["spread"]]),
        ("점수 상위 미발행", [i for _s, i in near][:caps["near"]]),
    ]
    out = [(n, items) for n, items in sections if items]

    end = until or datetime.now(KST).date()
    start = end - timedelta(days=days - 1)
    return {"window": (start, end), "sections": out,
            "counts": {"launch": len(launch), "talk": len(talk),
                       "spread": len(spread), "near": len(near)}}


# LLM 분류(describe 의 kind)가 주 경로이고 이 목록은 **폴백**이다.
# 2026-09-25: "agent" 때문에 "AI critics as foreign agents" 가 출시로 갔다.
# "model" "api" "flash" 도 같은 위험이 있어 뺐다 — 문맥 없이 걸리는 단어는
# 출시 신호가 아니다. 남긴 것은 출시문에서만 쓰는 표현들이다.
_LAUNCH_WORDS = ("show hn", "introducing", "launch", "release", "announc",
                 "open source", "open-sources", "open-source", "now available",
                 " v1", " v2", " v3", "beta", "preview", "sdk",
                 "benchmark", "a language", "a tool", "a library",
                 "framework", "compiler", "runtime")
# 사건·논란·주장 신호. 이쪽이 먼저 걸리면 출시로 보지 않는다.
_TALK_WORDS = ("i think", "why ", "should", "is mostly", "opinion", "thoughts",
               "the case for", "against", "?", "says", "labels", "accus",
               "sues", "lawsuit", "ban ", "bans ", "critic", "warns",
               "scandal", "probe", "investigat", "blocks", "hacked")


def _is_launch(item):
    """도구·모델·제품 출시인가, 아니면 논의·의견인가.

    사용자가 흥미롭게 본 것은 "Jev Ultrafast" 같은 도구 출시였다.
    의견글("AI safety is mostly a sex cult")과 같은 칸에서 HN 점수로 경쟁하면
    출시 소식이 밀린다. 완벽한 분류는 아니고 줄 세우기용 휴리스틱이다.
    """
    t = item["title"].lower()
    u = (item["url"] or "").lower()
    if "github.com" in u or "huggingface.co" in u:
        return True
    if any(w in t for w in _TALK_WORDS):
        return False
    return any(w in t for w in _LAUNCH_WORDS)


# ── 한 줄 설명 ────────────────────────────────────────────────

# 본문 추출이 실패했을 때 모델이 내놓는 "설명 아닌 설명"을 걸러낸다.
# 2026-09-25 실측: "관련 본문 내용이 존재하지 않아 구체적인 설명이나 세부
# 정보를 확인할 수 없다." — 한 줄을 차지하면서 아무것도 알려주지 않는다.
_EMPTY_DESC = ("본문", "자료가", "자료에", "확인할 수 없", "알 수 없",
               "정보가 없", "내용이 없", "제공되지 않")


def _useless(desc):
    return any(w in desc for w in _EMPTY_DESC)


def describe(digest):
    """항목마다 한국어 제목(title_ko)·한 줄 설명(desc)·성격(kind)을 붙인다.

    제목이 영어라 훑기만으로는 뭔지 모른다 (사용자 요청, 2026-09-20).
    항목당 본문 앞부분을 조금 가져와 LLM 한 번에 전부 묻는다. 실패하면
    그대로 발행한다 — 다이제스트가 LLM 때문에 빠지면 안 된다.

    kind 를 같이 받는 이유 (2026-09-25): 키워드 휴리스틱(_is_launch)이
    "AI critics as foreign agents" 를 `agent` 때문에 출시로 분류했다.
    `model` `api` `flash` 같은 단어도 같은 문제를 안고 있다. 이미 LLM 을
    부르는 자리라서 필드 하나를 더 받는 것이 계속 단어를 덧대는 것보다 낫다.
    휴리스틱은 LLM 실패 시 폴백으로 남는다.
    """
    from .. import llm
    from . import extract

    cfg = (config.report().get("weekly_digest") or {})
    if not cfg.get("describe", True):
        return
    max_chars = int(cfg.get("desc_max_chars", 60))
    items = [it for _n, its in digest["sections"] for it in its]
    if not items:
        return

    lines = []
    for i, it in enumerate(items, 1):
        snippet = ""
        if it.get("url"):
            text, _note = extract.extract(it["url"], timeout=12)
            snippet = " ".join((text or "")[:700].split())
        it["_had_body"] = bool(snippet)
        lines.append("{}. {}\n   {}".format(i, it["title"], snippet or "(본문 없음)"))

    system = ("아래 항목 각각에 한국어 제목(title), 한 문장 설명(desc), 성격(kind)을 단다. "
              "title: 30자 이내, 무엇을 했는지 드러나게, 낚시 금지. "
              "desc: {}자 이내, 평서형, 번역투 금지, 제목을 그대로 옮기지 않는다. "
              "제품명·회사명·모델명은 음차하지 않고 원문 그대로 쓴다 (Qwen, Astra). "
              "kind: 도구·모델·제품·서비스가 새로 나온 소식이면 \"출시\", "
              "주장·의견·사건·논란·정책이면 \"논의\". 둘 중 하나만 쓴다. "
              "본문이 \"(본문 없음)\" 인 항목은 desc 를 빈 문자열로 두고 title 과 kind 만 낸다. "
              "본문이 없다는 말 자체를 desc 에 쓰지 않는다. "
              'JSON 으로만 답한다: {{"1": {{"title": "...", "desc": "...", "kind": "출시"}}, "2": ...}}'
              .format(max_chars))
    try:
        data = llm.generate_json(system, "\n\n".join(lines))
    except llm.LLMError as e:
        print("  한 줄 설명 생략 (LLM 실패): {}".format(str(e)[:80]))
        return
    if not isinstance(data, dict):
        return

    for i, it in enumerate(items, 1):
        got = data.get(str(i))
        if isinstance(got, str):                       # 옛 형식 대비
            got = {"desc": got}
        if not isinstance(got, dict):
            continue
        desc = (got.get("desc") or "").strip()
        title = (got.get("title") or "").strip()
        kind = (got.get("kind") or "").strip()
        if desc and not _useless(desc):
            it["desc"] = desc[:max_chars + 20]
        if title:
            it["title_ko"] = title[:60]
        if kind in ("출시", "논의"):
            it["kind"] = kind

    _resort(digest)


def _resort(digest):
    """LLM 이 매긴 kind 로 「출시·도구」와 「논의·의견」 사이를 다시 나눈다.

    두 섹션의 항목만 맞바꾸므로 총 건수는 변하지 않는다 — 칸 수(section_caps)를
    다시 적용할 필요가 없고, 칸에 잘려 빠진 항목이 되살아나지도 않는다.
    """
    names = {"출시·도구": [], "논의·의견": []}
    others, moved = [], 0
    for name, items in digest["sections"]:
        if name in names:
            for it in items:
                kind = it.get("kind")
                target = "출시·도구" if kind == "출시" else "논의·의견" if kind == "논의" else name
                if target != name:
                    moved += 1
                names[target].append(it)
        else:
            others.append((name, items))

    for key in names:
        names[key].sort(key=lambda it: -(it.get("hn") or 0))
    rebuilt = [(n, names[n]) for n in ("출시·도구", "논의·의견") if names[n]] + others
    digest["sections"] = rebuilt
    if moved:
        print("  성격 재분류 {}건 (출시 {} · 논의 {})".format(
            moved, len(names["출시·도구"]), len(names["논의·의견"])))


def render_blocks(digest):
    """Notion 블록 — DESIGN 4.3: callout 도 table 도 없이 가볍게."""
    from .. import notion as nl

    blocks = []
    for name, items in digest["sections"]:
        blocks.append(nl.heading(name, 2))
        for it in items:
            src = ", ".join(it["sources"][:3])
            parts = [nl.rt((it.get("title_ko") or it["title"])[:120], link=it["url"] or None, bold=True)]
            if it.get("desc"):
                parts.append(nl.rt("  " + it["desc"]))
            parts.append(nl.rt("  —  {}  ·  {}".format(it["why"], src), color="gray"))
            blocks.append(nl.bullet(*parts))
    if not blocks:
        blocks.append(nl.paragraph(nl.rt("이번 주는 임계값 아래에 눈여겨볼 것이 없었다.")))
    return blocks


def title_for(digest):
    s, e = digest["window"]
    return "주간 다이제스트 ({}/{} – {}/{})".format(s.month, s.day, e.month, e.day)
