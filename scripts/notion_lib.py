"""Notion API 공통 헬퍼.

표준 라이브러리만 쓴다 — 가상환경이나 pip 설치 없이 돌아간다.
토큰 값은 어떤 경우에도 출력하지 않는다.
"""

import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
API = "https://api.notion.com/v1"
API_VERSION = "2022-06-28"

# Windows 콘솔 기본 코드페이지에서 한글이 깨지므로 UTF-8 로 강제한다.
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

_TTY = sys.stdout.isatty()
GREEN = "\033[32m" if _TTY else ""
RED = "\033[31m" if _TTY else ""
DIM = "\033[2m" if _TTY else ""
OFF = "\033[0m" if _TTY else ""


def ok(msg):
    print(f"  {GREEN}OK{OFF}   {msg}")


def fail(msg):
    print(f"  {RED}FAIL{OFF} {msg}")


def info(msg):
    print(f"  {DIM}·{OFF}    {msg}")


def load_env():
    """.env 를 읽어 os.environ 에 넣는다. 이미 설정된 값은 덮지 않는다."""
    path = ROOT / ".env"
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, val = line.partition("=")
        key, val = key.strip(), val.strip().strip('"').strip("'")
        if val and key not in os.environ:
            os.environ[key] = val


def token():
    load_env()
    t = os.environ.get("NOTION_TOKEN", "").strip()
    if not t:
        fail("NOTION_TOKEN 을 찾을 수 없다. .env 를 확인할 것.")
        sys.exit(1)
    return t


def config(key, default=None):
    """config/notion.yaml 에서 값을 꺼낸다 (yaml 의존성 없이 단순 파싱)."""
    text = (ROOT / "config" / "notion.yaml").read_text(encoding="utf-8")
    m = re.search(rf'^\s*{re.escape(key)}:\s*"?([^"\n#]+)"?', text, re.M)
    if not m:
        return default
    val = m.group(1).strip()
    return default if val == "null" else val


def call(method, path, payload=None, retries=4):
    """Notion API 호출. 429/5xx 는 지수 백오프로 재시도한다."""
    body = json.dumps(payload).encode() if payload is not None else None
    delay = 1
    for attempt in range(retries):
        req = urllib.request.Request(
            f"{API}{path}",
            method=method,
            data=body,
            headers={
                "Authorization": f"Bearer {token()}",
                "Notion-Version": API_VERSION,
                "Content-Type": "application/json",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            raw = e.read()
            try:
                err = json.loads(raw)
            except Exception:
                err = {"message": raw[:300].decode("utf-8", "replace")}
            if e.code in (429, 500, 502, 503) and attempt < retries - 1:
                info(f"{e.code} 응답 — {delay}초 후 재시도")
                time.sleep(delay)
                delay *= 2
                continue
            raise NotionError(e.code, err.get("message", ""), err)
        except Exception as e:
            if attempt < retries - 1:
                time.sleep(delay)
                delay *= 2
                continue
            raise NotionError(0, str(e), {})
    raise NotionError(0, "재시도 소진", {})


class NotionError(Exception):
    def __init__(self, status, message, body):
        self.status, self.message, self.body = status, message, body
        super().__init__(f"[{status}] {message}")


# ── 블록 생성 헬퍼 (DESIGN.md 5장 구현 계약) ──────────────────

def rt(content, link=None, bold=False):
    """rich_text 객체 하나. 2000자 제한은 호출부에서 처리한다."""
    o = {"type": "text", "text": {"content": content}}
    if link:
        o["text"]["link"] = {"url": link}
    if bold:
        o["annotations"] = {"bold": True}
    return o


def paragraph(*rich):
    return {"object": "block", "type": "paragraph",
            "paragraph": {"rich_text": list(rich)}}


def heading(text, level=2):
    key = f"heading_{level}"
    return {"object": "block", "type": key, key: {"rich_text": [rt(text)]}}


def divider():
    return {"object": "block", "type": "divider", "divider": {}}


def quote(text):
    return {"object": "block", "type": "quote", "quote": {"rich_text": [rt(text)]}}


def bullet(*rich):
    return {"object": "block", "type": "bulleted_list_item",
            "bulleted_list_item": {"rich_text": list(rich)}}


def callout(rich, emoji="📌", color="gray_background"):
    return {"object": "block", "type": "callout",
            "callout": {"rich_text": rich if isinstance(rich, list) else [rt(rich)],
                        "icon": {"type": "emoji", "emoji": emoji},
                        "color": color}}


def code(text, language="plain text"):
    return {"object": "block", "type": "code",
            "code": {"rich_text": [rt(text)], "language": language}}


def table(rows, width):
    """rows: [[cell_text, ...], ...] — 각 셀은 문자열."""
    children = []
    for row in rows:
        cells = [[rt(c)] if c else [] for c in row]
        while len(cells) < width:
            cells.append([])
        children.append({"object": "block", "type": "table_row",
                         "table_row": {"cells": cells[:width]}})
    return {"object": "block", "type": "table",
            "table": {"table_width": width, "has_column_header": False,
                      "has_row_header": False, "children": children}}


def page_url(page_id):
    return "https://www.notion.so/" + page_id.replace("-", "")
