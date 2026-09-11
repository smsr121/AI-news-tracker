"""설정 파일 로더.

설정은 수정 빈도에 따라 파일이 나뉘어 있다 (PRD 12장):

    config/sources.yaml   피드 URL, 소스 등급, 인덱스 폴러   [낮음]
    config/scoring.yaml   가중치, 임계값, 단독돌파, 클러스터링 [높음] ★
    config/report.yaml    보고서 톤·구조·프롬프트           [중간]
    config/notion.yaml    Notion 연동                      [낮음]

고칠 때 읽어야 할 컨텍스트를 줄이는 것이 목적이다.
"""

import functools
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
CONFIG_DIR = ROOT / "config"


@functools.lru_cache(maxsize=None)
def load(name):
    """config/<name>.yaml 을 읽어 dict 로 돌려준다."""
    path = CONFIG_DIR / f"{name}.yaml"
    if not path.exists():
        raise FileNotFoundError(f"설정 파일이 없다: {path}")
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def sources():
    return load("sources")


def scoring():
    return load("scoring")


def report():
    return load("report")


def notion():
    return load("notion")


def fetch_options():
    """sources.yaml 의 fetch 블록. 수집기 전체가 공유한다."""
    return sources().get("fetch", {})


def enabled_feeds(klass):
    """소스 클래스(official/news/blogs)의 활성 피드만 돌려준다.

    각 항목에 tier 를 채워서 내보낸다 — 클래스 기본값이 있으면 그것을,
    항목별로 지정돼 있으면 그것을 쓴다. tier 는 P 변수를 결정한다.
    """
    block = sources().get(klass) or {}
    if not block.get("enabled", True):
        return []
    default_tier = block.get("tier", "none")
    out = []
    for feed in block.get("feeds") or []:
        if not feed.get("enabled", True):
            continue
        if not (feed.get("url") or "").strip():
            continue
        out.append({
            "key": feed["key"],
            "url": feed["url"],
            "tier": feed.get("tier", default_tier),
            "source_class": klass,
        })
    return out
