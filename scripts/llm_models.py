#!/usr/bin/env python3
"""이 키로 쓸 수 있는 Gemini 모델을 나열한다. 모델 ID 를 추측하지 않기 위한 도구.

    python scripts/llm_models.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

from tracker import config, llm, notion as nl  # noqa: E402  (notion: .env 로더 재사용)

nl.load_env()
try:
    models = llm.gemini_models()
except llm.LLMError as e:
    print("\n  실패: {}\n".format(e.message))
    sys.exit(1)

cfg = config.report().get("llm") or {}
current_list = cfg.get("models") or ([cfg["model"]] if cfg.get("model") else [])
current = set(current_list)
print("\n사용 가능한 Gemini 모델 ({}개)\n".format(len(models)))
for mid, name in sorted(models):
    mark = "  ◀ 설정 {}순위".format(current_list.index(mid)+1) if mid in current else ""
    print("  {:36} {}{}".format(mid, name, mark))
# 집합을 원소처럼 비교하던 버그 — 설정이 멀쩡해도 항상 경고가 떴다 (2026-10-13).
missing = [m for m in current_list if m not in {mid for mid, _ in models}]
if missing:
    print("\n  !! 설정된 모델이 목록에 없다: {}".format(", ".join(missing)))
    print("     config/report.yaml 의 llm.models 를 고칠 것.")
print()
