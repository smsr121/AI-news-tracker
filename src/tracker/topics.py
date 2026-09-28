"""주제 판정 (T 변수) — "무엇에 관한 것인가".

    T = topics.classify_all(clusters, variables_by_id)

D/P/V 는 "얼마나 퍼졌나"만 잰다. 그래서 소스 1곳이면 내용과 무관하게 44점
근처에 갇힌다 (실측: Altman 의 UN 연설 · GPT-6 Astra 발표 · "1Password
생산성 21% 향상" 이 셋 다 43.7점). T 는 그 빈자리를 메운다.

T 는 방정식에 들어가지 않는다. scoring.yaml 의 단독 돌파 규칙에서만 쓴다.

판정 순서:
  1. data/topics.json 캐시 — 같은 항목을 다시 묻지 않는다 (하루 3회 실행)
  2. LLM 한 번 — 후보만 모아서 한 호출
  3. 키워드 폴백 — LLM 이 실패하거나 응답에서 빠진 항목

**채점 단계에서 LLM 을 쓰는 유일한 곳이다.** 그래서 실패해도 채점이
멈추지 않게 만들었다. LLM 이 죽으면 키워드로, 키워드도 없으면 0.3(기타)이
되어 기존 규칙(확산·커뮤니티)만 남는다 — 즉 T 도입 전과 같아진다.
"""

import json
import re

from . import config
from .expr import ExprError, evaluate

CACHE = config.ROOT / "data" / "topics.json"
MAX_CANDIDATES = 40          # 한 번에 물어보는 최대 건수. 초과분은 키워드로.


def _cfg():
    return config.load("topics") or {}


def load_cache():
    if not CACHE.exists():
        return {}
    try:
        return json.loads(CACHE.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {}


def save_cache(cache):
    # 무한히 자라지 않게 최근 것만 남긴다 (클러스터는 계속 새로 생긴다)
    if len(cache) > 3000:
        cache = dict(sorted(cache.items(), key=lambda kv: kv[1].get("at", ""))[-2000:])
    CACHE.parent.mkdir(parents=True, exist_ok=True)
    CACHE.write_text(json.dumps(cache, ensure_ascii=False, indent=1), encoding="utf-8")


# ── 키워드 폴백 ───────────────────────────────────────────────

_COMPILED = {}
_HOW = re.compile(r"^how [\w\s’'&.-]+ (uses?|built|turns?|gives?|improves?|helps?|cut|boosts?|resolves?|ships?|widens?|is \w+ing)", re.I)


def _patterns(name):
    if name not in _COMPILED:
        pats = ((_cfg().get("fallback") or {}).get(name) or [])
        _COMPILED[name] = [re.compile(p, re.I) for p in pats]
    return _COMPILED[name]


def _any(name, text):
    return any(p.search(text) for p in _patterns(name))


def by_keyword(title, is_official=False):
    """키워드만으로 T 를 정한다. LLM 이 없을 때의 폴백."""
    levels = _cfg().get("levels") or {}
    t = title or ""
    # "How <회사>가 <우리 제품>으로 …" 은 거의 항상 홍보다. product_change
    # 패턴("improve" 등)에 걸려도 구제하지 않는다 — 2026-09-28 에
    # "How invideo improves color grading 3x with GPT-6" 가 그렇게 빠져나갔다.
    if _HOW.search(t):
        return levels.get("promo", 0.0)
    if _any("promo", t) and not _any("product_change", t):
        return levels.get("promo", 0.0)
    if _any("leader_voice", t) and _leader_named(t):
        return levels.get("leader_voice", 0.7)
    if is_official and _any("product_change", t):
        return levels.get("product_change", 1.0)
    if _any("new_release", t) or _any("product_change", t):
        return levels.get("new_release", 0.8)
    return levels.get("other", 0.3)


def _leader_named(text):
    low = text.lower()
    for group in (_cfg().get("leaders") or {}).values():
        for name in group:
            # 성(마지막 단어)만으로도 걸리게 — "Altman says ..." 처럼 쓰인다
            if name.lower() in low or name.split()[-1].lower() in low:
                return True
    return False


# ── LLM 판정 ──────────────────────────────────────────────────

def _prompt():
    cfg = _cfg()
    levels = cfg.get("levels") or {}
    tools = ", ".join(cfg.get("my_tools") or [])
    leaders = ", ".join(n for g in (cfg.get("leaders") or {}).values() for n in g)
    return "\n".join([
        "너는 AI 뉴스를 읽는 사람의 비서다. 각 항목이 '무엇에 관한 것인가'를 분류한다.",
        "",
        "분류값과 뜻:",
        '  "product_change" ({}) — 이 사람이 쓰는 도구의 기능·가격·정책이 실제로 바뀐 소식.'
        .format(levels.get("product_change", 1.0)),
        "                     그 도구 목록: {}".format(tools),
        '  "new_release" ({}) — 새 도구·모델·서비스가 처음 나온 소식. 위 목록 밖의 제품도 포함.'
        .format(levels.get("new_release", 0.8)),
        '  "leader_voice" ({}) — 업계 리더가 공개적으로 말한 것 (연설·인터뷰·에세이·증언).'
        .format(levels.get("leader_voice", 0.7)),
        "                     리더 목록: {}".format(leaders),
        '  "other" ({}) — 그 외. 사건·논란·소송·연구 결과·시장 분석 등.'
        .format(levels.get("other", 0.3)),
        '  "promo" ({}) — 홍보. 고객 사례("X사가 우리 걸 써서 생산성 21% 올렸다"), 파트너십,'
        .format(levels.get("promo", 0.0)),
        "             채용·인사, 교육 프로그램, 기금, 정책 캠페인, 기념일.",
        "",
        "판단 기준:",
        "- 회사가 자기 제품을 자랑하는 글이면 promo 다. 제품이 **무엇이 바뀌었는지** 말하면 아니다.",
        "- 제목이 'How <회사>가 <우리 제품>으로 …' 꼴이면 거의 항상 promo 다.",
        "- 새 버전 번호·가격·API·속도·한도가 나오면 product_change 또는 new_release 다.",
        "- 리더 이름이 나오더라도 남이 그를 언급한 것뿐이면 leader_voice 가 아니다.",
        "",
        'JSON 으로만 답한다: {"1": "promo", "2": "new_release", ...}',
    ])


def _ask_llm(rows):
    """rows = [(key, title, is_official)]. {key: kind} 를 돌려준다."""
    from . import llm

    lines = []
    for i, (_k, title, official) in enumerate(rows, 1):
        lines.append("{}. {}{}".format(i, title, "  [공식 발표]" if official else ""))
    data = llm.generate_json(_prompt(), "\n".join(lines))
    if not isinstance(data, dict):
        return {}
    out = {}
    for i, (key, _t, _o) in enumerate(rows, 1):
        kind = data.get(str(i))
        if isinstance(kind, str) and kind.strip():
            out[key] = kind.strip()
    return out


# ── 진입점 ────────────────────────────────────────────────────

def _is_candidate(variables):
    for cond in (_cfg().get("candidate_when") or []):
        try:
            if evaluate(cond, variables):
                return True
        except ExprError:
            continue
    return False


def classify_all(pairs, verbose=False):
    """pairs = [(key, title, variables)] → {key: T}

    key 는 캐시 키다. 클러스터 id 를 쓰면 씨앗이 바뀔 때 다시 묻게 되므로
    제목을 정규화해서 쓴다 (같은 사건이면 제목이 같다).
    """
    cfg = _cfg()
    levels = cfg.get("levels") or {}
    if not cfg.get("enabled", True):
        return {}

    cache = load_cache()
    out, ask = {}, []
    for key, title, variables in pairs:
        official = (variables.get("P") or 0) >= 1.0
        hit = cache.get(key)
        if hit:
            out[key] = hit["T"]
            continue
        if not _is_candidate(variables):
            out[key] = levels.get("other", 0.3)      # 후보가 아니면 묻지 않는다
            continue
        ask.append((key, title, official))

    got = {}
    if ask and cfg.get("use_llm", True):
        try:
            got = _ask_llm(ask[:MAX_CANDIDATES])
        except Exception as e:                        # noqa: BLE001 — 채점을 멈추지 않는다
            if verbose:
                print("  주제 판정 LLM 실패 → 키워드로 폴백: {}".format(str(e)[:80]))

    from datetime import datetime, timezone
    now = datetime.now(timezone.utc).isoformat()
    n_llm = n_kw = 0
    for key, title, official in ask:
        kind = got.get(key)
        if kind in levels:
            value = levels[kind]
            n_llm += 1
        else:
            value = by_keyword(title, official)
            kind = "(키워드)"
            n_kw += 1
        out[key] = value
        cache[key] = {"T": value, "kind": kind, "title": title[:120], "at": now}

    if ask:
        save_cache(cache)
        if verbose:
            print("  주제 판정: 후보 {}건 (LLM {} · 키워드 {}) · 캐시 {}건".format(
                len(ask), n_llm, n_kw, len(cache)))
    return out


def key_for(title):
    """캐시 키 — 제목을 정규화한다."""
    return re.sub(r"\s+", " ", (title or "").strip().lower())[:120]
