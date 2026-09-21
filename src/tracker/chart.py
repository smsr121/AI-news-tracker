"""점수 분해 막대 그래프를 PNG 로 그린다.

의존성 없음 — zlib/struct 만으로 PNG 를 직접 인코딩한다.
PIL 도 matplotlib 도 필요 없다.

픽셀을 직접 칠하므로 Notion 팔레트 제약(파스텔 10색, 그라데이션 불가)에서
완전히 벗어난다. 진짜 그라데이션을 그릴 수 있다.
"""

import struct
import zlib

# 열지도 램프 — 아래(차가움) → 위(뜨거움). (위치, R, G, B)
RAMP = [
    (0.00, 0x4A, 0x90, 0xD9),   # 파랑
    (0.45, 0xF5, 0xC2, 0x42),   # 노랑
    (0.72, 0xF5, 0x8A, 0x1F),   # 주황
    (1.00, 0xE8, 0x2C, 0x1F),   # 빨강
]

BG = (0xFF, 0xFF, 0xFF)         # 배경 (투명 대신 흰색 — 다크모드 대응은 아래 주석 참조)
EMPTY = (0xEC, 0xEC, 0xEC)      # 막대의 빈 구간


def lerp_color(t):
    """0~1 위치를 램프 위의 색으로 보간한다."""
    t = max(0.0, min(1.0, t))
    for i in range(len(RAMP) - 1):
        p0, r0, g0, b0 = RAMP[i]
        p1, r1, g1, b1 = RAMP[i + 1]
        if t <= p1:
            f = 0 if p1 == p0 else (t - p0) / (p1 - p0)
            return (round(r0 + (r1 - r0) * f),
                    round(g0 + (g1 - g0) * f),
                    round(b0 + (b1 - b0) * f))
    return RAMP[-1][1:]


def write_png(path, width, height, pixels):
    """RGB 픽셀 배열(row-major, [(r,g,b), ...])을 PNG 로 저장한다."""
    raw = bytearray()
    for y in range(height):
        raw.append(0)                                  # 필터 타입: None
        for x in range(width):
            raw.extend(pixels[y * width + x])

    def chunk(tag, data):
        c = struct.pack(">I", len(data)) + tag + data
        return c + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    png = (b"\x89PNG\r\n\x1a\n"
           + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
           + chunk(b"IDAT", zlib.compress(bytes(raw), 6))
           + chunk(b"IEND", b""))
    with open(path, "wb") as f:
        f.write(png)
    return len(png)


def render(path, values, width=480, height=300, bar_w=64, gap=56, pad_bottom=8):
    """values: [0~1, ...] 막대 높이. 라벨은 Notion 쪽 캡션으로 넣는다."""
    n = len(values)
    total_w = n * bar_w + (n - 1) * gap
    x0 = (width - total_w) // 2
    usable_h = height - pad_bottom

    px = [BG] * (width * height)
    for i, v in enumerate(values):
        left = x0 + i * (bar_w + gap)
        filled_h = int(round(max(0.0, min(1.0, v)) * usable_h))
        for y in range(usable_h):
            from_bottom = usable_h - y          # 1 = 바닥
            if from_bottom <= filled_h:
                color = lerp_color(from_bottom / usable_h)
            elif filled_h == 0 and from_bottom <= 3:
                color = EMPTY                    # 값 0 의 바닥선
            else:
                continue
            row = y * width
            for x in range(left, left + bar_w):
                px[row + x] = color
    return write_png(path, width, height, px)


# ── 페이지 커버 ───────────────────────────────────────────────
#
# 점수를 온도 띠로 그린다. 갤러리 뷰에서 카드마다 이 띠가 보이므로
# 목록 전체가 열지도가 된다. 커버는 페이지 배너라 다크모드에서도
# 흰 사각형 문제가 없다 (본문 이미지와 다른 점).
#
# 어두운 바탕을 쓰는 이유: 밝은 회색은 다크모드에서 튀지만
# 짙은 바탕은 양쪽 테마에서 다 자연스럽다 (사진 커버가 대개 그렇다).

# 밝은 회색 바탕 — 라이트 모드 기준 (2026-09-21, 사용자 요청).
# 짙은 바탕(#1F2124)은 다크 모드에선 자연스러웠지만 라이트 모드 갤러리 카드에서
# 검은 사각형으로 튀었다. 눈금은 바탕과 대비되도록 진한 회색.
COVER_BG = (0xF1, 0xF1, 0xEF)
COVER_TICK = (0x55, 0x55, 0x55)


def render_cover(path, score, threshold, width=1500, height=360,
                 band_top=0.30, band_bottom=0.70):
    """score/100 만큼 램프 색으로 채운 가로 띠. threshold 자리에 흰 눈금.

    띠는 세로 중앙 40% 만 차지한다 — Notion 이 커버를 위아래로 잘라
    보여주므로 중앙에 두어야 어디서 잘려도 보인다.
    """
    frac = max(0.0, min(1.0, score / 100.0))
    fill_w = int(round(frac * width))
    tick_x = int(round(max(0.0, min(1.0, threshold / 100.0)) * width))
    y0, y1 = int(height * band_top), int(height * band_bottom)

    px = [COVER_BG] * (width * height)
    # 열은 위치에 따라 색이 정해지므로 한 번만 계산한다
    col = [lerp_color(x / width) for x in range(fill_w)]
    for y in range(y0, y1):
        row = y * width
        for x in range(fill_w):
            px[row + x] = col[x]
    # 임계값 눈금 — 띠보다 조금 길게, 2px
    ty0, ty1 = max(0, y0 - height // 12), min(height, y1 + height // 12)
    for y in range(ty0, ty1):
        row = y * width
        for x in (tick_x - 1, tick_x):
            if 0 <= x < width:
                px[row + x] = COVER_TICK
    return write_png(path, width, height, px)


if __name__ == "__main__":
    import sys
    import time
    t = time.perf_counter()
    size = render(sys.argv[1] if len(sys.argv) > 1 else "chart.png",
                  [0.92, 1.00, 0.62])
    print(f"{size} bytes, {(time.perf_counter() - t) * 1000:.1f} ms")
