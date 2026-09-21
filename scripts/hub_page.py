#!/usr/bin/env python3
"""허브(대시보드) 페이지의 뼈대를 만든다 — 미니멀 다크.

    python scripts/hub_page.py            # 뼈대 생성 (커버·아이콘·섹션·자리표시)
    python scripts/hub_page.py --cleanup  # 이 스크립트가 만든 허브 페이지 삭제
    python scripts/hub_page.py --recover <page_id>   # 커버만 다시 그려 교체

허브는 보고서 DB **위에** 얹는 한 장의 페이지다. 파이프라인은 DB 에 페이지를
넣기만 하고, 허브는 구조가 바뀌지 않으므로 최초 1회만 만들면 된다.

공개 REST API 로 **못 만드는 것**: 연결된 DB 뷰(linked view), 뷰 설정, 블록 이동.
그래서 그 자리에 안내 callout 을 놓아둔다. 뷰는 두 길 중 하나로 끼운다:

  (a) Notion UI 에서 `/linked` — 단, **callout 바깥**에 넣고 callout 을 지울 것.
      안에 넣으면 회색 테두리 상자에 갇힌다 (2026-09-20 실제로 그렇게 됐다).
  (b) Claude 의 Notion 커넥터(MCP) — `notion-create-view` 가 linked view 를
      만들고 DSL 로 필터·정렬·갤러리 커버까지 설정한다. `notion-update-page`
      의 update_content 로 블록을 callout 밖으로 꺼낼 수도 있다.
      2026-09-21 에 이 길로 허브를 완성했다. 갤러리 카드 미리보기는 페이지
      커버가 아니라 **`커버` 파일 속성**만 받는다 (publish.cover_props 참조).

'다크'는 페이지 속성이 아니라 사용자 테마다 (설정 → 테마 → 다크).
페이지가 할 수 있는 건 다크 테마에서 자연스러운 커버·색 선택뿐이다.
"""

import argparse
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
from tracker import notion as nl  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
TITLE = "AI Issue Tracker"
MARK = "hub_page.py"        # 안내 callout 에 남겨 cleanup 이 식별한다


def parent_page_id():
    text = (ROOT / "config" / "notion.yaml").read_text(encoding="utf-8")
    block = text.split("parent_page:", 1)[1]
    return re.search(r'id:\s*"([0-9a-fA-F-]+)"', block).group(1)


def db_url():
    text = (ROOT / "config" / "notion.yaml").read_text(encoding="utf-8")
    m = re.search(r'database:\s*\n\s*id:\s*"([^"]+)"', text)
    return nl.page_url(m.group(1)) if m else None


def render_cover():
    import hub_cover
    out = ROOT / "data" / "_hub_cover.png"
    hub_cover.render(str(out))
    return out


def recover(page_id):
    """기존 허브의 커버만 갈아끼운다 (--recover)."""
    fid = nl.upload_file(str(render_cover()))
    nl.call("PATCH", f"/pages/{page_id}",
            {"cover": {"type": "file_upload", "file_upload": {"id": fid}}})


# ── 블록 ──────────────────────────────────────────────────────

def section(title):
    """'— 제목' 형태의 작은 회색 heading. 참고한 대시보드들의 관례다."""
    return nl.heading([nl.rt(f"—  {title}", color="gray")], 3)


def placeholder(view, steps):
    """연결된 뷰를 끼울 자리. 끼운 뒤 이 블록은 지운다."""
    rich = [nl.rt(f"여기에 「{view}」 뷰를 끼운다", bold=True),
            nl.rt("\n/linked 입력 → 「AI 이슈 보고서」 선택 → "),
            nl.rt(steps),
            nl.rt(f"\n끼운 뒤 이 블록은 지운다.  ({MARK})", color="gray")]
    return nl.callout(rich, icon_obj=nl.icon("chart", "gray"), color="default")


def build_children():
    return [
        # 한 줄 안내 — 허브의 존재 이유
        nl.paragraph(nl.rt("임계값을 넘은 사건만 발행한다. 조용한 주에는 0건이 정상이다.",
                           color="gray")),
        nl.divider(),

        section("진행 중"),
        placeholder("진행 중",
                    "갤러리 · 카드 미리보기: 페이지 커버 · 카드 크기: 소 · "
                    "필터 유형 = 원본 · 정렬 최종 활동일 ↓"),
        nl.divider(),

        nl.columns([
            (0.5, [section("발행순"),
                   placeholder("발행순",
                               "표 · 속성: 제목·점수·발행 근거·발행일 · "
                               "점수 → 표시: 막대(÷100) · 정렬 발행일 ↓")]),
            (0.5, [section("근거별"),
                   placeholder("근거별 (차트)",
                               "차트 · 세로 막대 · X축 발행일(주) · 세분화: 발행 근거")]),
        ]),
        nl.divider(),

        section("관찰 중"),
        placeholder("주간 다이제스트",
                    "리스트 · 필터 제목 contains 「다이제스트」 · 정렬 발행일 ↓ · 표시 3건"),
        nl.divider(),

        section("바로가기"),
        nl.paragraph(nl.rt("보고서 DB", link=db_url()),
                     nl.rt("  ·  ", color="gray"),
                     nl.rt("저장소", link="https://github.com/smsr121/AI-news-tracker")),
    ]


def create():
    cover = render_cover()
    fid = nl.upload_file(str(cover))
    page = nl.call("POST", "/pages", {
        "parent": {"page_id": parent_page_id()},
        "icon": nl.icon("activity", "gray"),
        "cover": {"type": "file_upload", "file_upload": {"id": fid}},
        "properties": {"title": {"title": [nl.rt(TITLE)]}},
        "children": build_children(),
    })
    return page["id"]


def cleanup():
    res = nl.call("GET", f"/blocks/{parent_page_id()}/children?page_size=100")
    n = 0
    for b in res.get("results", []):
        if b["type"] != "child_page" or b["child_page"]["title"] != TITLE:
            continue
        nl.call("PATCH", f"/pages/{b['id']}", {"archived": True})
        nl.ok(f"삭제: {TITLE}")
        n += 1
    print(f"{n}건 정리됨.")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--cleanup", action="store_true")
    ap.add_argument("--recover", metavar="PAGE_ID", help="커버만 교체")
    args = ap.parse_args()
    if args.cleanup:
        cleanup()
        return 0
    if args.recover:
        recover(args.recover)
        nl.ok("커버 교체")
        return 0
    print("\n허브 페이지 생성\n" + "─" * 52)
    pid = create()
    nl.ok(f"{TITLE}  →  {nl.page_url(pid)}")
    print("─" * 52)
    print("다음: Notion 에서 안내 callout 자리에 /linked 뷰를 끼우고 callout 을 지운다.")
    print("다크 테마: 설정 → 테마 → 다크 (페이지 속성이 아니라 사용자 설정이다)\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
