#!/usr/bin/env python3
"""把 mascot 素材统一画幅：抹平白底 → 去白边 → 按角色高度归一化 → 补白到正方形。

用法：/tmp/.mascotvenv/bin/python normalize_assets.py
输入取 raw/cells/（未处理的裁切原图），输出写回 png/。
依赖 Pillow（仅本机 venv 内，不进仓库）。
"""
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).parent
SRC = ROOT / "raw" / "cells"
OUT = ROOT / "png"
CANVAS = 720          # 输出边长
FILL = 0.90           # 角色高度占画布比例
THRESHOLD = 236       # 低于此值视为角色像素（忽略柔和投影）
WHITE = 246           # 高于此值的背景统一压成纯白
CLEAN = 12            # 边界泛洪的容差

ASSETS = [f"face-{i}.png" for i in range(1, 8)] + \
         [f"pose-{i}.png" for i in range(1, 7)] + ["hero.png"]


def whiten_bg(im: Image.Image) -> Image.Image:
    """从四个角泛洪，把接近纯白的背景压成 255，消除灰白色块。"""
    im = im.convert("RGB")
    w, h = im.size
    for seed in ((0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1)):
        if min(im.getpixel(seed)) >= WHITE - 12:
            ImageDraw.floodfill(im, seed, (255, 255, 255), thresh=CLEAN)
    # 再把仍接近白的像素整体提亮，去掉残留的浅灰
    px = im.load()
    for y in range(h):
        for x in range(w):
            r, g, b = px[x, y]
            if r >= WHITE and g >= WHITE and b >= WHITE:
                px[x, y] = (255, 255, 255)
    return im


def bbox(im: Image.Image):
    w, h = im.size
    px = im.load()
    min_x, min_y, max_x, max_y = w, h, -1, -1
    for y in range(h):
        for x in range(w):
            r, g, b = px[x, y]
            if min(r, g, b) < THRESHOLD:
                if x < min_x:
                    min_x = x
                if x > max_x:
                    max_x = x
                if y < min_y:
                    min_y = y
                if y > max_y:
                    max_y = y
    if max_x < 0:
        raise ValueError("no subject found")
    return min_x, min_y, max_x + 1, max_y + 1


def norm(path: Path):
    im = whiten_bg(Image.open(path))
    x0, y0, x1, y1 = bbox(im)
    subject = im.crop((x0, y0, x1, y1))
    sw, sh = subject.size
    scale = (CANVAS * FILL) / sh
    nw, nh = max(1, round(sw * scale)), max(1, round(sh * scale))
    subject = subject.resize((nw, nh), Image.LANCZOS)
    canvas = Image.new("RGB", (CANVAS, CANVAS), (255, 255, 255))
    canvas.paste(subject, ((CANVAS - nw) // 2, (CANVAS - nh) // 2))
    canvas.save(OUT / path.name, "PNG")
    print(f"{path.name}: {sw}x{sh} -> {nw}x{nh} on {CANVAS}")


if __name__ == "__main__":
    for name in ASSETS:
        p = SRC / name
        if p.exists():
            norm(p)
        else:
            print(f"skip {name}")
