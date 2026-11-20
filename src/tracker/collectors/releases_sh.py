"""releases.sh — 여러 제품의 릴리스노트를 한 곳에서 받는다.

    items, report = releases_sh.collect()

직접 긁던 방식(collectors/changelog.py)을 대체한다. 바꾼 이유 (2026-11-19):

  1. 우리가 고른 5곳이 **전부 개발자 문서**였다. "변경 로그"를 찾으면서
     API 문서만 뒤진 탓에, 쌓인 141건 중 57건(40%)이 SDK·엔드포인트·
     베타 헤더 같은 쓸 일 없는 내용이었다. 정작 Cowork 통합, Opal 폐지,
     Gems→Skills 같은 **앱 변화는 통로가 아예 없었다.**
  2. ChatGPT 릴리스노트는 403 이라 두 달 내내 못 가져왔는데 여기엔 있다.
  3. 제품이 분리돼 있다 — `Claude`(앱) / `Claude Code`(CLI) /
     `Claude Platform`(API). 앱만 골라 받으면 1번 문제가 구조적으로 사라진다.
  4. summary·importance·breaking 이 이미 붙어 와서 LLM 이 할 일이 줄어든다.
  5. JSON 고정 스키마라 페이지 구조가 바뀌어도 안 깨진다. 직접 긁던 방식은
     날짜 정규식에 기대고 있었다.

대가: 외부 서비스에 의존한다. 그쪽이 멈추면 우리도 멈춘다. 그래서 옛
수집기와 설정을 지우지 않고 enabled: false 로 남겨 뒀다.

인증은 필요 없다 (2026-11-19 확인).
"""

import json

from .. import config, fetch

STATE = config.ROOT / "data" / "changelog_state.json"   # 옛 수집기와 같은 파일을 쓴다
KEY = "releases.sh"


def _cfg():
    return (config.load("changelogs") or {}).get("releases_sh") or {}


def load_state():
    if not STATE.exists():
        return {}
    try:
        return json.loads(STATE.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {}


def save_state(state):
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")


def _fetch(api, path):
    raw = fetch.get(api + path, timeout=30)
    return json.loads(raw)


def collect(verbose=False, backfill_days=0, commit_state=True):
    """(새 항목, 소스별 보고). 항목 모양은 changelog.collect() 와 같다
    — changes.py 가 양쪽을 구분하지 않아도 되게 맞췄다."""
    cfg = _cfg()
    if not cfg.get("enabled", True):
        return [], [(KEY, 0, "설정에서 꺼져 있다")]

    api = cfg.get("api", "https://api.releases.sh/v1")
    limit = int(cfg.get("limit", 50))
    cap = int(cfg.get("max_backfill", 40) if backfill_days else cfg.get("max_new_per_run", 12))

    state = load_state()
    seen = set((state.get(KEY) or {}).get("seen") or [])
    first_run = not seen

    items, report = [], []
    for spec in cfg.get("orgs") or []:
        org = spec["org"]
        wanted = set(spec.get("products") or [])
        label = spec.get("as") or org
        try:
            data = _fetch(api, "/orgs/{}/releases?limit={}".format(org, limit))
        except fetch.FetchError as e:
            report.append((label, 0, "{} {}".format(e.status or "ERR", e.message[:40])))
            continue
        except Exception as e:                       # noqa: BLE001
            report.append((label, 0, "실패: {}".format(str(e)[:40])))
            continue

        rows = data.get("releases") or []
        if not rows:
            report.append((label, 0, "응답에 releases 가 없다 — 스키마 변경?"))
            continue

        fresh, skipped = [], 0
        for r in rows:
            product = (r.get("product") or {}).get("name") or ""
            src_name = (r.get("source") or {}).get("name") or ""
            # 제품 분류가 없는 org 가 있다 — microsoft 는 product 가 None 이고
            # source 이름이 "Microsoft 365 Copilot Release Notes" 다 (2026-11-19).
            # 제품이 있으면 정확히, 없으면 소스 이름에 들어 있는지로 본다.
            if wanted:
                hit = (product in wanted) if product else any(w in src_name for w in wanted)
                if not hit:
                    skipped += 1
                    continue
            rid = str(r.get("id") or "")
            if not rid or rid in seen:
                continue
            seen.add(rid)
            body = (r.get("summary") or r.get("title") or "").strip()
            fresh.append({
                "source": KEY,
                "product": spec.get("map") or product or "기타",
                "source_name": product or src_name or label,
                "label": (r.get("publishedAt") or "")[:10],
                "text": body[:1200],
                "url": r.get("webUrl") or r.get("url") or "",
                "fingerprint": rid,
                # releases.sh 가 매긴 값. 우리 LLM 판정의 참고로만 쓴다.
                "importance": r.get("importance"),
                "breaking": bool(r.get("breaking")),
            })

        note = "제품 밖 {}건 제외".format(skipped) if skipped else None
        if first_run and not backfill_days:
            report.append((label, 0, "첫 실행 — {}건 조용히 기록".format(len(fresh))))
            continue
        items += fresh
        report.append((label, len(fresh), note))

    # 미리보기(발행 안 함)는 상태를 바꾸지 않는다. 바꿔 버리면 다음에 진짜
    # 발행할 때 "이미 본 것"이 되어 아무것도 안 나간다 (2026-11-19 실측).
    if commit_state:
        state[KEY] = {"seen": list(seen)[-1500:], "last_count": len(items)}
        save_state(state)

    # 최신이 위다. 상한을 넘으면 제품별로 번갈아 고른다 — 앞에서 자르면
    # 첫 제품이 독식한다 (2026-10-13 에 직접 긁던 수집기에서 겪었다).
    if cap and len(items) > cap:
        buckets = {}
        for it in items:
            buckets.setdefault(it["product"], []).append(it)
        picked, order = [], list(buckets)
        while len(picked) < cap and any(buckets.values()):
            for k in order:
                if buckets[k] and len(picked) < cap:
                    picked.append(buckets[k].pop(0))
        report.append(("(상한)", 0, "{}건 중 {}건만".format(len(items), cap)))
        items = picked
    return items, report
