#!/usr/bin/env python3
"""assets/og.png 재생성 — 폴센트 스타일 개편 문구 반영 (1200x630)."""
import pathlib
from PIL import Image, ImageDraw, ImageFont

W, H = 1200, 630
FONT = "/usr/share/fonts/pickle-hwp/NotoSansCJKkr-Regular.ttf"
ROOT = pathlib.Path(__file__).resolve().parent
if not (ROOT / "index.html").exists():
    ROOT = ROOT.parent
OUT = ROOT / "assets" / "og.png"


def font(size):
    return ImageFont.truetype(FONT, size)


def rounded_gradient(draw):
    top = (255, 122, 61)
    bottom = (255, 214, 199)
    for y in range(H):
        t = y / (H - 1)
        c = tuple(int(top[i] + (bottom[i] - top[i]) * t) for i in range(3))
        draw.line([(0, y), (W, y)], fill=c)


def text_bold(draw, xy, s, f, fill, weight=2):
    x, y = xy
    for dx in range(-weight, weight + 1):
        for dy in range(-weight, weight + 1):
            if dx * dx + dy * dy <= weight * weight:
                draw.text((x + dx, y + dy), s, font=f, fill=fill)


def main():
    img = Image.new("RGB", (W, H), (255, 255, 255))
    d = ImageDraw.Draw(img)
    rounded_gradient(d)

    # 로고
    d.rounded_rectangle([80, 62, 178, 160], radius=26, fill=(255, 255, 255))
    text_bold(d, (100, 88), "핫딜", font(46), (255, 90, 31), 2)
    text_bold(d, (196, 78), "HOTDEAL", font(30), (255, 255, 255), 1)
    d.text((197, 118), "쿠팡 파트너스 특가 모음", font=font(22), fill=(255, 244, 238))

    # 흰 카드
    d.rounded_rectangle([64, 206, W - 64, 524], radius=40, fill=(255, 255, 255))

    text_bold(d, (108, 244), "20%↑ 초특급 핫딜", font(96), (21, 22, 26), 3)
    d.text((112, 372), "역대급최저 · 골드박스 · 고할인율만 한 화면에", font=font(34), fill=(70, 72, 80))

    chips = [("20%↑ 초특급", 290), ("역대급최저", 230), ("3시간 자동 갱신", 260)]
    x = 108
    for label, w in chips:
        d.rounded_rectangle([x, 436, x + w, 494], radius=29, fill=(255, 238, 230))
        d.text((x + 24, 452), label, font=font(24), fill=(200, 60, 20))
        x += w + 14

    d.text((80, 566), "seosan-info.github.io/hotdeal", font=font(24), fill=(190, 70, 30))
    right = "이 페이지는 쿠팡 파트너스 활동의 일환으로 수수료를 받습니다"
    tw = d.textlength(right, font=font(20))
    d.text((W - 80 - tw, 568), right, font=font(20), fill=(200, 120, 100))

    img.save(OUT, "PNG", optimize=True)
    print("saved", OUT, OUT.stat().st_size // 1024, "KB")


if __name__ == "__main__":
    main()
