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

ROOT = Path(__file__).resolve().parents[2]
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

def rt(content, link=None, bold=False, color=None, code=False, italic=False):
    """rich_text 객체 하나. 2000자 제한은 호출부에서 처리한다.

    color 는 Notion 고정 팔레트만 받는다:
      default gray brown orange yellow green blue purple pink red
      (+ 각각 _background 접미사)
    임의 색상(헥스)은 지원되지 않는다.
    """
    o = {"type": "text", "text": {"content": content}}
    if link:
        o["text"]["link"] = {"url": link}
    ann = {}
    if bold:
        ann["bold"] = True
    if code:
        ann["code"] = True
    if italic:
        ann["italic"] = True
    if color:
        ann["color"] = color
    if ann:
        o["annotations"] = ann
    return o


def paragraph(*rich):
    return {"object": "block", "type": "paragraph",
            "paragraph": {"rich_text": list(rich)}}


def heading(text, level=2, children=None, color=None):
    """children 을 주면 토글 heading 이 된다 (접힌 채로 생성된다)."""
    key = f"heading_{level}"
    body = {"rich_text": [rt(text)] if isinstance(text, str) else list(text)}
    if color:
        body["color"] = color
    if children is not None:
        body["is_toggleable"] = True
        body["children"] = list(children)
    return {"object": "block", "type": key, key: body}


def divider():
    return {"object": "block", "type": "divider", "divider": {}}


def quote(text):
    return {"object": "block", "type": "quote", "quote": {"rich_text": [rt(text)]}}


def bullet(*rich):
    return {"object": "block", "type": "bulleted_list_item",
            "bulleted_list_item": {"rich_text": list(rich)}}


def icon(name, color="gray"):
    """Notion 네이티브 아이콘. 페이지 icon 과 callout icon 양쪽에 쓴다.

    2026-09-11 실측: API 버전 2022-06-28 에서도 동작한다.
    이름은 아이콘 피커 툴팁 이름(대소문자·공백 무관). 없는 이름은 400.
    확인된 이름: globe megaphone fire flash redirect chart bookmark newspaper
                 link alert warning eye clock star target archive document
                 "arrows left right" "speech bubble" gavel question
    색: gray lightgray brown yellow orange green blue purple pink red
    """
    return {"type": "icon", "icon": {"name": name, "color": color}}


def callout(rich, emoji="📌", color="gray_background", icon_obj=None, children=None):
    """icon_obj 를 주면 emoji 대신 그것을 쓴다 (icon() 결과).

    color="default" 는 배경 없이 회색 외곽선만 그린다.
    """
    body = {"rich_text": rich if isinstance(rich, list) else [rt(rich)],
            "icon": icon_obj or {"type": "emoji", "emoji": emoji},
            "color": color}
    if children:
        body["children"] = list(children)
    return {"object": "block", "type": "callout", "callout": body}


def bookmark(url, caption=None):
    b = {"object": "block", "type": "bookmark", "bookmark": {"url": url}}
    if caption:
        b["bookmark"]["caption"] = [rt(caption)]
    return b


def columns(cols):
    """cols: [(width_ratio, [blocks...]), ...]  비율 합은 1.

    모바일 앱에서는 컬럼이 세로로 접힌다 (왼쪽 → 오른쪽 순).
    """
    return {"object": "block", "type": "column_list", "column_list": {
        "children": [{"object": "block", "type": "column",
                      "column": {"width_ratio": ratio, "children": list(blocks)}}
                     for ratio, blocks in cols]}}


def code(text, language="plain text"):
    return {"object": "block", "type": "code",
            "code": {"rich_text": [rt(text)], "language": language}}


def table(rows, width):
    """rows: [[cell, ...], ...]

    각 셀은 문자열이거나 rich_text 객체의 리스트다.
    빈 문자열/None 은 빈 셀이 된다.
    """
    children = []
    for row in rows:
        cells = []
        for c in row:
            if not c:
                cells.append([])
            elif isinstance(c, list):
                cells.append(c)
            else:
                cells.append([rt(c)])
        while len(cells) < width:
            cells.append([])
        children.append({"object": "block", "type": "table_row",
                         "table_row": {"cells": cells[:width]}})
    return {"object": "block", "type": "table",
            "table": {"table_width": width, "has_column_header": False,
                      "has_row_header": False, "children": children}}


def page_url(page_id):
    return "https://www.notion.so/" + page_id.replace("-", "")


# ── 파일 업로드 ───────────────────────────────────────────────

def upload_file(path, content_type="image/png"):
    """로컬 파일을 Notion 에 올리고 file_upload id 를 돌려준다.

    Notion 자체 저장소를 쓰므로 외부 호스팅(S3 등)이 필요 없다.
    비공개 저장소의 raw URL 은 인증이 걸려 Notion 이 못 읽으므로 이 경로가 유일하다.
    """
    import mimetypes  # noqa: F401  (확장 시 사용)
    from pathlib import Path as _P

    name = _P(path).name
    session = call("POST", "/file_uploads",
                   {"mode": "single_part", "filename": name, "content_type": content_type})
    upload_url, fid = session["upload_url"], session["id"]

    boundary = "----notionupload7a3f"
    body = bytearray()
    body.extend(f"--{boundary}\r\n".encode())
    body.extend(f'Content-Disposition: form-data; name="file"; filename="{name}"\r\n'.encode())
    body.extend(f"Content-Type: {content_type}\r\n\r\n".encode())
    body.extend(open(path, "rb").read())
    body.extend(f"\r\n--{boundary}--\r\n".encode())

    req = urllib.request.Request(
        upload_url, method="POST", data=bytes(body),
        headers={"Authorization": f"Bearer {token()}",
                 "Notion-Version": API_VERSION,
                 "Content-Type": f"multipart/form-data; boundary={boundary}"})
    with urllib.request.urlopen(req, timeout=60) as r:
        result = json.loads(r.read())
    if result.get("status") != "uploaded":
        raise NotionError(0, f"업로드 미완료: {result.get('status')}", result)
    return fid


def image_block(file_upload_id, caption=None):
    b = {"object": "block", "type": "image",
         "image": {"type": "file_upload", "file_upload": {"id": file_upload_id}}}
    if caption:
        b["image"]["caption"] = [rt(caption)]
    return b
