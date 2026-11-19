"""LLM 어댑터 — provider 를 설정 한 줄로 갈아끼운다 (CHECKLIST A-3).

    config/report.yaml
      llm:
        provider: gemini          # gemini | anthropic
        model: gemini-2.5-flash

무료(Gemini)로 시작하기로 했다 (2026-09-20). 나중에 품질이 아쉬우면
provider 만 바꾼다. 보고서 생성 코드(report.py)는 provider 를 모른다.

의존성 없이 REST 를 직접 호출한다. 프로젝트 전체가 그렇게 돼 있고
(Notion 도 urllib), 호출하는 엔드포인트가 하나뿐이라 SDK 가 과하다.

키는 환경변수에서만 읽는다. 코드·설정·로그 어디에도 값이 나타나지 않는다.
"""

import json
import os
import time
import urllib.error
import urllib.request

from . import config


def _timeout():
    """한 요청을 기다릴 초. config/report.yaml 의 llm.request_timeout_seconds."""
    return int((config.report().get("llm") or {}).get("request_timeout_seconds", 300))


def budget_seconds():
    """한 실행이 LLM 에 쓸 총 예산(초). dispatch 가 읽는다."""
    return float((config.report().get("llm") or {}).get("budget_seconds", 720))


class LLMError(Exception):
    def __init__(self, status, message):
        self.status, self.message = status, message
        super().__init__("[{}] {}".format(status, message))


def _post(url, payload, headers, timeout=None, retries=3):
    timeout = timeout or _timeout()
    body = json.dumps(payload).encode("utf-8")
    delay = 2
    for attempt in range(retries):
        req = urllib.request.Request(url, method="POST", data=body,
                                     headers=dict(headers, **{"Content-Type": "application/json"}))
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            raw = e.read()
            try:
                msg = json.loads(raw).get("error", {}).get("message", "")
            except Exception:
                msg = raw[:200].decode("utf-8", "replace")
            # 503/502/500 은 "이 모델이 지금 과부하"라는 뜻이다. 2초 뒤에 같은
            # 모델을 다시 찔러도 대개 또 503 이고, 폴백 체인에 모델이 네 개 있으니
            # 다음 모델로 넘기는 것이 더 나은 재시도다. 즉시 올린다.
            # 재시도로 풀리는 것은 429(한도)뿐이다.
            # 2026-10-24 전까지는 모델마다 3회씩 찔러 한 번 생성에 최대 12회
            # 요청 · 24초 대기가 나갔다. 발행 7건이 전부 503 이면 84회였다.
            if e.code == 429 and attempt < retries - 1:
                time.sleep(delay)
                delay *= 2
                continue
            raise LLMError(e.code, msg)
        except Exception as e:
            if attempt < retries - 1:
                time.sleep(delay)
                delay *= 2
                continue
            raise LLMError(0, str(e))
    raise LLMError(0, "재시도 소진")


# ── Gemini ────────────────────────────────────────────────────

def _gemini(system, user, model, json_output=True, timeout=None):
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not key:
        raise LLMError(0, "GEMINI_API_KEY 가 없다. .env 또는 GitHub Secrets 를 확인할 것.")
    url = "https://generativelanguage.googleapis.com/v1beta/models/{}:generateContent".format(model)
    payload = {
        "system_instruction": {"parts": [{"text": system}]},
        "contents": [{"role": "user", "parts": [{"text": user}]}],
        # 한국어는 토큰이 많이 든다. 1,500자 보고서 + JSON 껍데기가 4096 을 넘길 수 있다.
        "generationConfig": {"temperature": 0.4, "maxOutputTokens": 8192},
    }
    if json_output:
        payload["generationConfig"]["responseMimeType"] = "application/json"
    # 키는 헤더로 보낸다 — URL 에 넣으면 로그에 남을 수 있다
    res = _post(url, payload, {"x-goog-api-key": key}, timeout=timeout)
    try:
        parts = res["candidates"][0]["content"]["parts"]
        return "".join(p.get("text", "") for p in parts)
    except (KeyError, IndexError):
        reason = (res.get("candidates") or [{}])[0].get("finishReason")
        raise LLMError(0, "응답에 본문이 없다 (finishReason={})".format(reason))


def gemini_models():
    """이 키로 쓸 수 있는 모델 목록. 모델 ID 를 추측하지 않기 위한 도구."""
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not key:
        raise LLMError(0, "GEMINI_API_KEY 가 없다")
    req = urllib.request.Request(
        "https://generativelanguage.googleapis.com/v1beta/models?pageSize=100",
        headers={"x-goog-api-key": key})
    with urllib.request.urlopen(req, timeout=30) as r:
        data = json.loads(r.read())
    out = []
    for m in data.get("models", []):
        if "generateContent" in (m.get("supportedGenerationMethods") or []):
            out.append((m["name"].split("/")[-1], m.get("displayName", "")))
    return out


# ── Anthropic (나중에 provider 를 바꿀 때) ─────────────────────

def _anthropic(system, user, model, json_output=True, timeout=None):
    key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    if not key:
        raise LLMError(0, "ANTHROPIC_API_KEY 가 없다.")
    payload = {
        "model": model,
        "max_tokens": 4096,
        "system": system + ("\n\n반드시 JSON 만 출력한다." if json_output else ""),
        "messages": [{"role": "user", "content": user}],
    }
    res = _post("https://api.anthropic.com/v1/messages", payload,
                {"x-api-key": key, "anthropic-version": "2023-06-01"}, timeout=timeout)
    return "".join(b.get("text", "") for b in res.get("content", []) if b.get("type") == "text")


PROVIDERS = {"gemini": _gemini, "anthropic": _anthropic}

# 마지막으로 실제 응답한 모델. 폴백 체인에서 어느 것이 답했는지 알기 위해.
last_model = None


def generate(system, user, json_output=True):
    """설정된 provider 로 생성한다. 문자열을 돌려준다.

    모델은 목록이다. 앞 모델이 과부하(503)·한도(429)면 다음 모델로 넘어간다.
    2026-09-20 실측: gemini-3.8-flash 와 3.7-flash 가 연달아 503 이었다.
    무인 실행(Actions)에서 이걸 안 넘기면 보고서가 그냥 빠진다.
    """
    cfg = config.report().get("llm") or {}
    provider = cfg.get("provider", "gemini")
    models = cfg.get("models") or ([cfg["model"]] if cfg.get("model") else [])
    if provider not in PROVIDERS:
        raise LLMError(0, "알 수 없는 provider: {}".format(provider))
    if not models:
        raise LLMError(0, "config/report.yaml 의 llm.models 가 비어 있다")

    # 두 바퀴 돈다: 짧은 타임아웃으로 **빠른 모델을 먼저** 잡고, 전부 느리면
    # 긴 타임아웃으로 다시 돈다.
    # 2026-11-19 실측 — 모델별 속도가 시시각각 뒤집힌다:
    #     아침  3.6 = 91초,  3.5 = 351초
    #     저녁  3.6 = 332초, 3.5 = 48초
    # 한 바퀴만 돌면 체인 앞쪽(3.6)에서 매번 타임아웃을 다 쓰고 뒤로 간다.
    # 짧은 바퀴를 먼저 돌면 그날 한가한 모델이 알아서 먼저 걸린다.
    fast = float(cfg.get("fast_timeout_seconds", 60))
    slow = float(cfg.get("request_timeout_seconds", 300))

    global last_model
    last = None
    for timeout in (fast, slow):
        for model in models:
            try:
                out = PROVIDERS[provider](system, user, model, json_output, timeout=timeout)
                last_model = model
                return out
            except LLMError as e:
                last = e
                if e.status in (429, 503, 502, 500, 404) or e.status == 0:
                    continue      # 과부하·한도·모델 소멸·타임아웃 — 다음 모델
                raise             # 키 오류·400 등은 넘겨도 소용없다
    raise LLMError(last.status if last else 0,
                   "모든 모델 실패 ({}) — 마지막: {}".format(", ".join(models), last.message if last else ""))


def generate_json(system, user, retries=1):
    """JSON 을 요청하고 파싱해서 돌려준다. 코드펜스가 섞여 와도 벗겨낸다.

    파싱에 실패하면 한 번 더 생성한다 (2026-09-20: 긴 보고서에서 따옴표
    이스케이프가 깨진 응답이 나왔다. 같은 입력이라도 다음 응답은 대개 멀쩡하다).
    """
    last = None
    for _attempt in range(retries + 1):
        try:
            return _generate_json_once(system, user)
        except LLMError as e:
            if not e.message.startswith("JSON 파싱 실패"):
                raise
            last = e
    raise last


def _generate_json_once(system, user):
    text = generate(system, user, json_output=True).strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[1] if "\n" in text else text[3:]
        if text.rstrip().endswith("```"):
            text = text.rstrip()[:-3]
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    # 모델이 문자열 안에 개행을 이스케이프 없이 넣는 경우가 있다.
    # strict=False 는 문자열 안의 제어 문자를 허용한다.
    try:
        return json.loads(text, strict=False)
    except json.JSONDecodeError as e:
        raise LLMError(0, "JSON 파싱 실패: {} — 앞부분: {!r}".format(e, text[:120]))
