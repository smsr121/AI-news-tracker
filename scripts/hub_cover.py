#!/usr/bin/env python3
"""허브 페이지 커버 — 미니멀 다크, 글자 없음.

    python scripts/hub_cover.py [출력경로]

글자를 넣지 않는 이유: Notion 이 페이지 제목을 커버 바로 아래 크게 보여주므로
커버 안의 제목은 같은 말을 두 번 하는 셈이다. 커버는 분위기만 맡는다.

짙은 바탕 위에 램프 양끝 색(파랑·주황)의 부드러운 빛 두 덩이. 점수 띠·막대
그래프와 같은 색이라 브랜드 표식 역할을 하되, 흐릿해서 사진 커버처럼 읽힌다.
의존성 없음 — tracker.chart 의 PNG 인코더를 쓴다.
"""

import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
from tracker.chart import write_png  # noqa: E402

# 밝은 회색 바탕 (2026-09-21, 보고서 커버와 같은 톤). 빛덩이는 바탕이 밝아
# 세기를 낮춰야 파스텔로 남는다.
BG = (0xF1, 0xF1, 0xEF)
# (중심 x비율, 중심 y비율, 반지름 비율(폭 기준), 세기, 색)
GLOWS = [
    (0.08, 1.05, 0.55, 0.30, (0x4A, 0x90, 0xD9)),   # 파랑 — 왼쪽 아래
    (0.92, -0.10, 0.50, 0.28, (0xF5, 0x8A, 0x1F)),  # 주황 — 오른쪽 위
]


def render(path, width=1500, height=600):
    px = [BG] * (width * height)
    # 각 빛덩이의 감쇠를 열·행으로 분해해 곱한다 (가우시안이라 가능) — 픽셀당 곱셈 두 번
    fields = []
    for cx, cy, r, k, color in GLOWS:
        sig = r * width / 2.2
        fx = [math.exp(-((x - cx * width) ** 2) / (2 * sig * sig)) for x in range(width)]
        fy = [math.exp(-((y - cy * height) ** 2) / (2 * sig * sig)) for y in range(height)]
        fields.append((fx, fy, k, color))
    for y in range(height):
        row = y * width
        for x in range(width):
            r, g, b = BG
            for fx, fy, k, (cr, cg, cb) in fields:
                a = fx[x] * fy[y] * k
                if a > 0.002:
                    r += (cr - r) * a
                    g += (cg - g) * a
                    b += (cb - b) * a
            px[row + x] = (int(r), int(g), int(b))
    return write_png(path, width, height, px)


if __name__ == "__main__":
    out = sys.argv[1] if len(sys.argv) > 1 else "data/_hub_cover.png"
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    print(f"{render(out)} bytes → {out}")
