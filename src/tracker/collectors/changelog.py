"""변경 로그 폴러 — 공식 릴리스노트에서 새 항목만 집어낸다.

    items, report = changelog.collect()
    # items = [{source, product, label, text, url, fingerprint}]

RSS·HN 이 못 잡는 것을 담당한다. "Gemini 무료 기본 모델이 바뀌었다" 같은
변경은 블로그 글이 되지 않고 변경 로그에만 적힌다.

index_poller 와 같은 원리다: 매번 전체를 읽고 **지난번에 없던 것**만
새 항목으로 본다. 다른 점은 URL 집합이 아니라 본문 조각을 비교한다는 것 —
변경 로그는 페이지 하나가 계속 길어지는 형태라 URL 로는 변화를 알 수 없다.

지문은 항목 본문의 sha256 앞 16자다. 날짜 라벨을 쓰지 않는 이유는 같은
날짜에 항목이 추가되는 경우가 있어서다 (Anthropic 이 그렇게 한다).

첫 실행은 조용히 시드한다 — 과거 전체를 발행하면 수십 건이 쏟아진다.
"""

import hashlib
import json
import re

from .. import config, fetch
from ..pipeline import extract

STATE = config.ROOT / "data" / "changelog_state.json"

# "October 9, 2026" · "Oct 6, 2026" · "Sep 3" (OpenAI 는 연도를 쓰지 않는다)
_MONTH = r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[a-z]*\.?"
DATE = re.compile(r"\b(" + _MONTH + r"\s+\d{1,2}(?:,\s+20\d\d)?)\b")
VERSION = re.compile(r"^##\s+v?(\d+\.\d+[\w.\-]*)\s*$", re.M)

MIN_ITEM_CHARS = 40          # 이보다 짧은 조각은 제목 잔해다


def _cfg():
    return config.load("changelogs") or {}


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


def parse_label(label):
    """날짜 라벨을 date 로. 연도가 없으면 올해로 본다. 못 읽으면 None."""
    from datetime import date, datetime
    s = (label or "").strip()
    for fmt in ("%b %d, %Y", "%B %d, %Y", "%b. %d, %Y", "%b %d", "%B %d"):
        try:
            d = datetime.strptime(s, fmt).date()
            return d.replace(year=date.today().year) if "%Y" not in fmt else d
        except ValueError:
            continue
    return None


def _within(label, days):
    from datetime import date, timedelta
    d = parse_label(label)
    return bool(d and d >= date.today() - timedelta(days=days))


def fingerprint(text):
    norm = " ".join((text or "").split())[:400]
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()[:16]


# ── 본문 가져오기 ─────────────────────────────────────────────

def _body(source, limit):
    """소스의 본문 텍스트. 마크다운은 그대로, HTML 은 추출해서."""
    limit = int(source.get("max_chars") or limit)
    url = source["url"]
    if url.endswith(".md"):
        raw = fetch.get(url, timeout=30)
        return raw.decode("utf-8", "replace")[:limit], "markdown"
    text, note = extract.extract(url, timeout=30, max_chars=limit)
    return text or "", note


# ── 항목으로 자르기 ───────────────────────────────────────────

def _split_by(pattern, body):
    """pattern 의 매치를 경계로 [(라벨, 본문)] 로 자른다."""
    out = []
    marks = list(pattern.finditer(body))
    for i, m in enumerate(marks):
        start = m.end()
        end = marks[i + 1].start() if i + 1 < len(marks) else len(body)
        chunk = body[start:end].strip(" .·—-\n\t")
        if len(chunk) >= MIN_ITEM_CHARS:
            out.append((m.group(1), " ".join(chunk.split())))
    return out


def split_items(source, body):
    how = source.get("split", "date")
    if how == "version":
        return _split_by(VERSION, body)
    return _split_by(DATE, body)


# ── 진입점 ────────────────────────────────────────────────────

def collect(verbose=False, backfill_days=0, commit_state=True):
    """(새 항목 목록, 소스별 보고) 를 돌려준다.

    report = [(key, 새 항목 수, 비고)]

    backfill_days > 0 이면 첫 실행에서도 그 기간 안의 항목을 발행 대상으로
    넘긴다 (날짜 라벨이 있는 소스만 — version 방식은 날짜를 모른다).
    """
    cfg = _cfg()
    if not cfg.get("enabled", True):
        return [], [("changelog", 0, "설정에서 꺼져 있다")]

    limit = int(cfg.get("max_chars", 12000))
    cap = int(cfg.get("max_new_per_run", 12))
    if backfill_days:
        cap = int(cfg.get("max_backfill", 40))   # 첫 채움은 한 번뿐이라 넉넉하게
    state = load_state()
    items, report = [], []

    for source in cfg.get("sources") or []:
        key = source["key"]
        try:
            body, note = _body(source, limit)
        except fetch.FetchError as e:
            report.append((key, 0, "{} {}".format(e.status or "ERR", e.message[:40])))
            continue
        except Exception as e:                       # noqa: BLE001 — 한 소스가 전체를 막지 않는다
            report.append((key, 0, "실패: {}".format(str(e)[:40])))
            continue

        parsed = split_items(source, body)
        if not parsed:
            # 침묵 감시: 패턴이 깨지면 예외가 아니라 "0건"으로 나타난다
            report.append((key, 0, "항목 0개 — 페이지 구조가 바뀐 듯 ({}자)".format(len(body))))
            continue

        seen = set(state.get(key, {}).get("seen") or [])
        first_run = not seen
        fresh = []
        for label, text in parsed:
            fp = fingerprint(text)
            if fp in seen:
                continue
            seen.add(fp)
            fresh.append({
                "source": key,
                "product": source.get("product", "기타"),
                "source_name": source.get("name", key),
                "label": label,
                "text": text[:1200],
                "url": source["url"],
                "fingerprint": fp,
            })

        # 지문 목록이 무한히 자라지 않게 최근 것만 남긴다
        state[key] = {"seen": list(seen)[-400:], "last_count": len(parsed)}

        if first_run:
            if backfill_days and source.get("split") == "version":
                # 버전 라벨에는 날짜가 없다. 변경 로그는 위가 최신이므로 앞쪽 몇 개.
                recent = fresh[:3]
            else:
                recent = [f for f in fresh if backfill_days and _within(f["label"], backfill_days)]
            if recent:
                items += recent
                report.append((key, len(recent),
                               "첫 실행 — {}개 중 최근 {}건만".format(len(parsed), len(recent))))
            else:
                report.append((key, 0, "첫 실행 — {}개 조용히 기록".format(len(parsed))))
            continue
        items += fresh
        report.append((key, len(fresh), note if len(fresh) == 0 else None))

    if commit_state:
        save_state(state)

    # 상한을 넘으면 소스별로 번갈아 고른다. 앞에서부터 자르면 첫 소스가
    # 독식한다 (2026-10-13: 12건 중 11건이 Anthropic 이고 OpenAI 9건이 전부
    # 잘렸다). 변경 로그는 위가 최신이므로 각 소스의 앞쪽이 먼저 뽑힌다.
    if cap and len(items) > cap:
        buckets = {}
        for it in items:
            buckets.setdefault(it["source"], []).append(it)
        picked, order = [], list(buckets)
        while len(picked) < cap and any(buckets.values()):
            for key in order:
                if buckets[key] and len(picked) < cap:
                    picked.append(buckets[key].pop(0))
        report.append(("(상한)", 0, "{}건 중 {}건만 — max_new_per_run".format(len(items), cap)))
        items = picked
    return items, report
