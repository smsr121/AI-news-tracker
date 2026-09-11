"""HTTP 가져오기 — 수집기 전체가 공유한다.

검증(2026-09-10)에서 드러난 실제 제약을 반영한다:

  - 일부 사이트가 기본 UA 를 거부한다  → 브라우저 UA 로 폴백
  - Mistral 은 content-type 을 text/plain 으로 보낸다 → content-type 으로 거부하지 않는다
  - VentureBeat 는 429 고정 → 재시도해도 소용없으므로 빨리 포기한다
  - 소스 하나가 실패해도 나머지는 계속 진행한다 (fail_open)
"""

import gzip
import time
import urllib.error
import urllib.request
import zlib

from . import config


class FetchError(Exception):
    def __init__(self, url, status, message):
        self.url, self.status, self.message = url, status, message
        super().__init__(f"[{status}] {url} — {message}")


def _decompress(raw, encoding):
    if encoding == "gzip":
        return gzip.decompress(raw)
    if encoding == "deflate":
        return zlib.decompress(raw, -zlib.MAX_WBITS)
    return raw


def _request(url, user_agent, timeout):
    req = urllib.request.Request(url, headers={
        "User-Agent": user_agent,
        "Accept": "application/rss+xml, application/atom+xml, application/xml, "
                  "text/xml, application/json, text/html;q=0.8, */*;q=0.5",
        "Accept-Encoding": "gzip, deflate",
    })
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = _decompress(r.read(), r.headers.get("Content-Encoding"))
        return raw, r.status, dict(r.headers)


def get(url, timeout=None, retries=None):
    """URL 을 가져와 bytes 를 돌려준다. 실패하면 FetchError 를 던진다.

    기본 UA 가 거부당하면(403/406) 브라우저 UA 로 한 번 더 시도한다.
    """
    opts = config.fetch_options()
    timeout = timeout or opts.get("timeout_seconds", 25)
    retries = retries if retries is not None else opts.get("retries", 2)
    agents = [opts.get("user_agent", "ai-issue-tracker/0.1")]
    fallback = opts.get("browser_ua_fallback")
    if fallback:
        agents.append(fallback)

    last = None
    for agent in agents:
        delay = 1
        for attempt in range(retries + 1):
            try:
                raw, status, _ = _request(url, agent, timeout)
                return raw
            except urllib.error.HTTPError as e:
                last = FetchError(url, e.code, e.reason)
                if e.code in (403, 406) and agent is not agents[-1]:
                    break                      # 다음 UA 로 넘어간다
                if e.code == 429:
                    # 검증에서 VentureBeat 가 429 고정이었다.
                    # 재시도해도 안 풀리는 경우가 많아 한 번만 더 본다.
                    if attempt == 0:
                        time.sleep(delay)
                        continue
                    raise last
                if e.code in (500, 502, 503, 504) and attempt < retries:
                    time.sleep(delay)
                    delay *= 2
                    continue
                raise last
            except Exception as e:                     # 연결 실패·타임아웃
                last = FetchError(url, 0, str(e))
                if attempt < retries:
                    time.sleep(delay)
                    delay *= 2
                    continue
    raise last if last else FetchError(url, 0, "알 수 없는 실패")
