#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
知微 · 红绿方案（4 个方向）
生成 SVG 与 PNG，供 方案对比.html 使用。
用法：python3 options/build_options.py
"""
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PNG = ROOT / "png"
TMP = Path(tempfile.gettempdir()) / "zhihui-options"
CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"

# A股红绿：品牌取“沉一档”，与界面涨跌色分开
RED = "#D8392E"
GREEN = "#0F8A5F"
RED_LT = "#F0524A"
GREEN_LT = "#17A06F"
INK = "#0E0F13"
PAPER = "#F7F6F3"


def svg(body, view="0 0 64 64", w=64, h=64, label="知微"):
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{view}" width="{w}" height="{h}" '
        f'role="img" aria-label="{label}">\n{body}\n</svg>\n'
    )


# ---------------------------------------------------------------- A 三连板
def a_bars():
    bars = []
    for x, h, c in ((7, 14, GREEN), (21, 22, RED), (35, 30, RED), (49, 38, RED)):
        bars.append(
            f'<rect x="{x}" y="{55 - h}" width="8" height="{h}" rx="1.5" fill="{c}"/>'
        )
    return svg("".join(bars), label="三连板")


# ---------------------------------------------------------------- B 蜡烛仔
def b_candle():
    body = (
        # 绿色小蜡烛（身后）：完整 K 线，上下影线都在
        f'<line x1="16.5" y1="23" x2="16.5" y2="30" stroke="{GREEN}" stroke-width="2.4"/>'
        f'<line x1="16.5" y1="49" x2="16.5" y2="56" stroke="{GREEN}" stroke-width="2.4"/>'
        f'<rect x="9" y="30" width="15" height="19" rx="3.5" fill="{GREEN}"/>'
        # 红色主蜡烛：完整 K 线 + 表情
        f'<line x1="40" y1="7" x2="40" y2="16" stroke="{RED}" stroke-width="3"/>'
        f'<line x1="40" y1="49" x2="40" y2="57" stroke="{RED}" stroke-width="3"/>'
        f'<rect x="30" y="16" width="20" height="33" rx="4.5" fill="{RED}"/>'
        # 脸
        '<circle cx="36.5" cy="28" r="2.1" fill="#FFFFFF"/>'
        '<circle cx="43.5" cy="28" r="2.1" fill="#FFFFFF"/>'
        '<path d="M35.5 35 Q40 39.5 44.5 35" fill="none" stroke="#FFFFFF" stroke-width="2.2"/>'
    )
    return svg(body, label="蜡烛仔")


# ---------------------------------------------------------------- C 印章
def c_seal():
    body = (
        f'<rect x="7" y="7" width="50" height="50" rx="6" fill="{RED}"/>'
        '<rect x="12" y="12" width="40" height="40" rx="3" fill="none" stroke="#FFFFFF" stroke-opacity="0.28" stroke-width="1.2"/>'
        '<text x="32" y="44.5" text-anchor="middle" font-family="\'Songti SC\',\'STSong\',serif" '
        'font-size="31" font-weight="700" fill="#FFFFFF">知</text>'
    )
    return svg(body, label="知微印章")


# ---------------------------------------------------------------- D 铜钱
def d_bull():
    # 角：实心、根粗尖细，绿色（A股“绿”放在角上，红头绿角，一眼双色）
    horns = (
        f'<path d="M16 28 C11 21 8 15 6 8 L10.5 7 C14 13 18 19 22 27 Z" fill="{GREEN}"/>'
        f'<path d="M48 28 C53 21 56 15 58 8 L53.5 7 C50 13 46 19 42 27 Z" fill="{GREEN}"/>'
    )
    face = (
        f'<rect x="16" y="21" width="32" height="32" rx="9" fill="{RED}"/>'
        '<circle cx="26" cy="33" r="2.4" fill="#FFFFFF"/>'
        '<circle cx="38" cy="33" r="2.4" fill="#FFFFFF"/>'
        '<rect x="25" y="41" width="14" height="8" rx="4" fill="#B92D24"/>'
        '<circle cx="29.5" cy="45" r="1.2" fill="#FFFFFF" fill-opacity="0.8"/>'
        '<circle cx="34.5" cy="45" r="1.2" fill="#FFFFFF" fill-opacity="0.8"/>'
    )
    return svg(horns + face, label="牛头")


# ---------------------------------------------------------------- A2 封板
def a2_limit():
    body = (
        f'<rect x="24" y="11" width="20" height="2.6" rx="1.3" fill="{INK}"/>'
        f'<rect x="13" y="32" width="9" height="24" rx="1.6" fill="{GREEN}"/>'
        f'<rect x="30" y="17" width="12" height="39" rx="1.6" fill="{RED}"/>'
        f'<rect x="47" y="41" width="9" height="15" rx="1.6" fill="{GREEN}"/>'
    )
    return svg(body, label="封板")


SVGS = {
    "a-bars": a_bars,
    "b-candle": b_candle,
    "c-seal": c_seal,
    "a2-limit": a2_limit,
}


def render(markup, out, size=512, bg="00000000"):
    TMP.mkdir(parents=True, exist_ok=True)
    page = TMP / (out.stem + ".html")
    page.write_text(
        "<!doctype html><meta charset='utf-8'><style>"
        f"html,body{{margin:0;width:{size}px;height:{size}px;overflow:hidden;background:transparent}}"
        f"svg{{display:block;width:{size}px;height:{size}px}}"
        "</style>" + markup,
        encoding="utf-8",
    )
    subprocess.run(
        [CHROME, "--headless=new", "--disable-gpu", "--hide-scrollbars",
         "--no-first-run", "--no-default-browser-check",
         f"--user-data-dir={TMP/'profile'}",
         f"--window-size={size},{size}", f"--default-background-color={bg}",
         f"--screenshot={out}", page.as_uri()],
        check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )


def resize(src, dst, size):
    subprocess.run(["sips", "-z", str(size), str(size), str(src), "--out", str(dst)],
                   check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


if __name__ == "__main__":
    import sys
    PNG.mkdir(exist_ok=True)
    only = [a for a in sys.argv[1:] if a in SVGS]
    for name, fn in SVGS.items():
        if only and name not in only:
            continue
        markup = fn()
        (ROOT / f"{name}.svg").write_text(markup, encoding="utf-8")
        body = markup.split("\n", 1)[1]
        render(body, PNG / f"{name}-512.png", 512)
        for s in (128, 32, 16):
            resize(PNG / f"{name}-512.png", PNG / f"{name}-{s}.png", s)
        print("ok", name)
