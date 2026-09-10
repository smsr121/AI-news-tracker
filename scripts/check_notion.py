#!/usr/bin/env python3
"""Notion 연동이 실제로 되는지 확인한다.

의존성 없음 — 표준 라이브러리만 쓴다. 가상환경 없이 바로 돌아간다.

    python scripts/check_notion.py

확인 항목:
  1. .env 에서 NOTION_TOKEN 을 읽을 수 있는가
  2. 토큰이 유효한가
  3. 대상 페이지에 통합이 연결되어 있는가   ← 가장 흔한 실패 지점
  4. 그 페이지 아래에 DB 를 만들 권한이 있는가

토큰 값은 어떤 경우에도 출력하지 않는다.
"""

import json
import os
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
API = "https://api.notion.com/v1"
API_VERSION = "2022-06-28"

# Windows 콘솔 기본 코드페이지에서 한글이 깨지므로 UTF-8 로 강제한다.
for stream in (sys.stdout, sys.stderr):
    try:
        stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

# 색은 터미널일 때만 쓴다. 파이프로 넘기면 제어문자가 섞이지 않도록.
_TTY = sys.stdout.isatty()
GREEN = "\033[32m" if _TTY else ""
RED = "\033[31m" if _TTY else ""
OFF = "\033[0m" if _TTY else ""


def load_env():
    """.env 를 읽어 os.environ 에 넣는다. 이미 설정된 값은 덮지 않는다."""
    path = ROOT / ".env"
    if not path.exists():
        return False
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, val = line.partition("=")
        key, val = key.strip(), val.strip().strip('"').strip("'")
        if val and key not in os.environ:
            os.environ[key] = val
    return True


def read_page_id():
    """config/notion.yaml 에서 parent_page.id 를 꺼낸다 (yaml 의존성 없이)."""
    text = (ROOT / "config" / "notion.yaml").read_text(encoding="utf-8")
    block = text.split("parent_page:", 1)[1]
    m = re.search(r'id:\s*"([0-9a-fA-F-]+)"', block)
    return m.group(1) if m else None


def call(method, path, token, payload=None):
    """Notion API 를 호출해 (status, body) 를 돌려준다."""
    req = urllib.request.Request(
        f"{API}{path}",
        method=method,
        data=json.dumps(payload).encode() if payload else None,
        headers={
            "Authorization": f"Bearer {token}",
            "Notion-Version": API_VERSION,
            "Content-Type": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            return e.code, json.loads(raw)
        except Exception:
            return e.code, {"message": raw[:200].decode("utf-8", "replace")}
    except Exception as e:
        return 0, {"message": str(e)}


def title_of(page):
    """페이지 응답에서 제목 문자열을 뽑는다."""
    for prop in (page.get("properties") or {}).values():
        if prop.get("type") == "title":
            return "".join(t.get("plain_text", "") for t in prop["title"]) or "(제목 없음)"
    return "(제목 없음)"


def main():
    ok = lambda m: print(f"  {GREEN}OK{OFF}   {m}")
    bad = lambda m: print(f"  {RED}FAIL{OFF} {m}")

    print("\nNotion 연동 확인\n" + "─" * 52)

    # 1. 토큰
    load_env()
    token = os.environ.get("NOTION_TOKEN", "").strip()
    if not token:
        bad("NOTION_TOKEN 을 찾을 수 없다")
        print("\n  해결:")
        print("    1) cp .env.example .env")
        print("    2) .env 를 열어 NOTION_TOKEN= 뒤에 토큰을 붙여넣는다")
        print("    3) 토큰은 https://www.notion.so/my-integrations 에서 발급")
        return 1
    ok(f"NOTION_TOKEN 읽음 (길이 {len(token)}자, 값은 출력하지 않음)")

    # 2. 페이지 ID
    page_id = read_page_id()
    if not page_id:
        bad("config/notion.yaml 에서 parent_page.id 를 읽지 못했다")
        return 1
    ok(f"대상 페이지 ID: {page_id}")

    # 3. 토큰 유효성
    status, body = call("GET", "/users/me", token)
    if status == 401:
        bad("토큰이 유효하지 않다 (401)")
        print("\n  해결: 토큰을 다시 복사한다. 'ntn_' 또는 'secret_' 으로 시작해야 한다.")
        return 1
    if status != 200:
        bad(f"토큰 확인 실패 ({status}): {body.get('message', '')}")
        return 1
    ok(f"토큰 유효 — 통합 이름 '{body.get('name', '?')}'")

    # 4. 페이지 접근 — 가장 흔한 실패 지점
    status, body = call("GET", f"/pages/{page_id}", token)
    if status == 404:
        bad("페이지를 찾을 수 없다 (404)")
        print("\n  거의 확실히 '통합 연결'을 안 한 것이다. 토큰이 유효해도")
        print("  Notion 은 페이지마다 명시적으로 연결해야 접근을 허용한다.")
        print("\n  해결:")
        print("    1) Notion 에서 대상 페이지를 연다")
        print("    2) 우측 상단 ⋯ → 연결(Connections)")
        print("    3) 3번에서 확인된 통합을 추가한다")
        print("    4) 이 스크립트를 다시 돌린다")
        return 1
    if status != 200:
        bad(f"페이지 접근 실패 ({status}): {body.get('message', '')}")
        return 1
    ok(f"페이지 접근 가능 — 제목 '{title_of(body)}'")

    # 쓰기 권한은 여기서 시험하지 않는다.
    # 부작용 없이 확인할 방법이 없어(빈 DB 가 실제로 만들어질 수 있다)
    # 다음 단계의 DB 생성에서 자연히 드러난다.
    # 만약 그때 403 이 나면 통합을 편집 권한으로 다시 연결하면 된다.

    print("─" * 52)
    print("연결 확인 완료. DB 생성 단계로 넘어가도 된다.\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
