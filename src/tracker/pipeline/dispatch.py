"""발행 판정 → 보고서 → Notion 발행 → 이력 기록. 무인 실행의 마지막 단계.

    from tracker.pipeline import dispatch
    done = dispatch.run(results)          # results = score.score_all(...)

이력은 data/published.json (publish.LEDGER). 한 항목 = 사건 하나:

    "<cluster_id>": {
      "page_id": ..., "title": ..., "score": ..., "published_at": ISO,
      "urls": [정규화 URL ...],            ← 재발행·후속 판단의 기준
      "followups": [{"page_id", "label", "at"}],
      "last_activity": ISO
    }

같은 사건인지는 cluster.id 가 아니라 **URL 겹침**으로 본다. cluster.id 는
씨앗 항목의 id 라 실행마다 다른 항목이 씨앗이 되면 바뀔 수 있다.

후속(followup)은 이력에 없던 URL 이 min_new_items 개 이상 늘고, 마지막
발행(원본이든 후속이든)에서 min_interval_hours 가 지났을 때만 만든다.

실패 격리: 사건 하나가 실패해도(LLM 503, Notion 400) 다음 사건은 계속
간다. 실패한 건은 이력에 안 남으므로 다음 실행에서 다시 시도된다.
"""

import sys
import time
from datetime import datetime, timedelta, timezone

from .. import config, llm, notion as nl
from . import extract, publish, report

KST = timezone(timedelta(hours=9))


def _now():
    return datetime.now(KST).replace(microsecond=0)


def _find_entry(ledger, cluster):
    if cluster.id in ledger:
        return cluster.id, ledger[cluster.id]
    urls = {i.url_canonical for i in cluster.items}
    for cid, entry in ledger.items():
        if urls & set(entry.get("urls", [])):
            return cid, entry
    return None, None


def _last_activity(entry):
    raw = entry.get("last_activity") or entry.get("published_at")
    try:
        return datetime.fromisoformat(raw)
    except (TypeError, ValueError):
        return datetime(2000, 1, 1, tzinfo=KST)


def _log(msg):
    print("  " + msg)
    sys.stdout.flush()


def _publish_original(scored, ledger):
    c = scored.cluster
    t0 = time.perf_counter()
    bodies = extract.extract_cluster(c)
    rep = report.build(scored, bodies)
    t1 = time.perf_counter()
    page_id = publish.publish_original(scored, rep)
    ledger[c.id] = {
        "page_id": page_id,
        "title": (rep.get("title") or c.title)[:190],
        "title_en": c.title[:190],
        "score": round(scored.score, 1),
        "published_by": str(scored.published_by),
        "published_at": _now().isoformat(),
        "tldr": rep.get("tldr", ""),
        "urls": sorted({i.url_canonical for i in c.items}),
        "followups": [],
        "last_activity": _now().isoformat(),
    }
    publish.save_ledger(ledger)
    _log("원본 발행  {:.1f}점  {}  (LLM {:.0f}s · {})".format(
        scored.score, nl.page_url(page_id), t1 - t0, llm.last_model))


def _publish_followup(scored, cid, entry, ledger, new_items):
    c = scored.cluster
    label = _now().strftime("%-m/%-d") if sys.platform != "win32" else _now().strftime("%#m/%#d")
    # 후속 자료는 새로 들어온 항목만 — 원본에 이미 쓴 자료를 다시 읽히지 않는다
    bodies = extract.extract_cluster(_Subset(c, new_items), limit=3)
    rep = report.followup(scored, bodies, original_summary=entry.get("tldr", ""))
    page_id = publish.publish_followup(scored, rep, entry["page_id"], label,
                                       original_title=entry.get("title"))
    entry.setdefault("followups", []).append(
        {"page_id": page_id, "label": label, "at": _now().isoformat()})
    entry["urls"] = sorted(set(entry.get("urls", [])) | {i.url_canonical for i in c.items})
    entry["last_activity"] = _now().isoformat()
    publish.save_ledger(ledger)
    try:
        publish.refresh_status(entry["page_id"], scored, entry["followups"])
    except nl.NotionError as e:        # 원본 callout 갱신 실패는 치명적이지 않다
        _log("원본 상태 갱신 실패 (후속은 발행됨): {}".format(e))
    _log("후속 발행  {}  새 자료 {}건".format(nl.page_url(page_id), len(new_items)))


class _Subset:
    """extract_cluster 에 넘길 얇은 클러스터 — 항목만 바꿔치기."""
    def __init__(self, cluster, items):
        self.items = items
        self.title = cluster.title
        self.id = cluster.id


def run(results, ledger=None, dry=False):
    """발행 판정된 클러스터를 처리한다. 돌려주는 값: (원본 수, 후속 수, 실패 수).

    **시간 예산**(llm.budget_seconds)을 지킨다. 요청 타임아웃을 300초로 올리면
    체인 3개가 모두 느릴 때 한 건이 15분을 먹어 Actions 20분 제한에 걸린다.
    예산이 먼저 멈추게 해서 "느린 모델도 기다린다"와 "실행은 안 죽는다"를
    둘 다 얻는다. 남은 건은 **실패가 아니라 미룬 것**이다 — 이력에 남지 않으니
    다음 실행이 자동으로 이어받는다. 점수 높은 것부터 처리하므로 큰 사건이
    먼저 나간다.
    """
    ledger = publish.load_ledger() if ledger is None else ledger
    fcfg = config.report().get("followup") or {}
    min_new = int(fcfg.get("min_new_items", 2))
    min_hours = float(fcfg.get("min_interval_hours", 24))
    budget = llm.budget_seconds()
    started = time.monotonic()

    n_orig = n_fu = n_fail = n_defer = 0
    for scored in sorted((r for r in results if r.published), key=lambda r: -r.score):
        spent = time.monotonic() - started
        if not dry and spent >= budget:
            n_defer += 1
            continue
        c = scored.cluster
        cid, entry = _find_entry(ledger, c)
        try:
            if entry is None:
                if dry:
                    _log("[dry] 원본 발행 대상  {:.1f}점  {}".format(scored.score, c.title[:50]))
                else:
                    _publish_original(scored, ledger)
                n_orig += 1
                continue

            known = set(entry.get("urls", []))
            new_items = [i for i in c.items if i.url_canonical not in known]
            hours = (_now() - _last_activity(entry)).total_seconds() / 3600
            if len(new_items) < min_new or hours < min_hours:
                continue
            if dry:
                _log("[dry] 후속 발행 대상  새 자료 {}건 · {:.0f}h 경과  {}".format(
                    len(new_items), hours, c.title[:50]))
            else:
                _publish_followup(scored, cid, entry, ledger, new_items)
            n_fu += 1
        except (llm.LLMError, nl.NotionError) as e:
            n_fail += 1
            _log("실패 ({}): {}  — 다음 실행에서 재시도".format(type(e).__name__, str(e)[:120]))
        except Exception as e:                      # noqa: BLE001 — 한 건 때문에 전체를 죽이지 않는다
            n_fail += 1
            _log("예상 못 한 실패 ({}): {}".format(type(e).__name__, str(e)[:120]))
    if n_defer:
        _log("예산 {:.0f}분 소진 — {}건은 다음 실행으로 미룸 (실패 아님)".format(
            budget / 60, n_defer))
    if not dry and (n_orig or n_fu):
        publish.sort_period_options()
    return n_orig, n_fu, n_fail
