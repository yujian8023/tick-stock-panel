#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
知微 TICKWISE · 品牌资产构建脚本
--------------------------------
用途：从一份几何定义生成全部标志 SVG 变体，并调用本地 Chrome headless 导出 PNG。
依赖：仅需 macOS 自带 Chrome / Python3，无第三方库。
用法：python3 scripts/build_assets.py
产物：assets/*.svg、png/*.png（同名覆盖，可重复执行）
"""
import html
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "assets"
PNG = ROOT / "png"
TMP = Path(tempfile.gettempdir()) / "zhihui-brand-render"
CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"

# ---------------------------------------------------------------- 品牌色
GRAD_LIGHT = ("#A78BFA", "#7C3AED")   # 浅底
GRAD_DARK = ("#C4B5FD", "#8B5CF6")    # 深底
GOLD = "#D8B25A"                       # 起点（只给起点）
VIOLET = "#8B5CF6"
INK = "#16171B"
PAPER = "#F6F6F8"
VIOLET_LT = "#C4B5FD"
WHITE = "#FFFFFF"

# ---------------------------------------------------------------- 几何（64 网格）
# 方点 = 一笔成交；三级台阶 = 序列；末端长升 = 突破
NODE = (8, 46, 8, 8)
STEP_PATH = "M16 50 H26 V38 H36 V26 H46 V14 H56"
STEP_W = 5

FAV_NODE = (6, 44, 10, 10)
FAV_PATH = "M16 50 H29 V33 H42 V16 H56"
FAV_W = 7


def grad_def(stops, x1=8, y1=8, x2=56, y2=54):
    a, b = stops
    return (
        f'<linearGradient id="zhihui" x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" gradientUnits="userSpaceOnUse">'
        f'<stop offset="0" stop-color="{a}"/><stop offset="1" stop-color="{b}"/>'
        f"</linearGradient>"
    )


def symbol_body(fill, node_fill=None, node=NODE, path=STEP_PATH, width=STEP_W, extra=""):
    x, y, w, h = node
    return (
        f'<path d="{path}" fill="none" stroke="{fill}" stroke-width="{width}" '
        f'stroke-linejoin="miter" stroke-linecap="butt"{extra}/>'
        f'<rect x="{x}" y="{y}" width="{w}" height="{h}" fill="{node_fill or fill}"/>'
    )


def svg(doc, view="0 0 64 64", w=64, h=64):
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="%s" width="%d" height="%d" '
        'role="img" aria-label="知微 TICKWISE">\n%s\n</svg>\n' % (view, w, h, doc)
    )


def build_symbols():
    # 1) 主色（浅底）：紫渐变 + 金点
    assets = {}
    assets["logo-symbol.svg"] = svg(
        "<defs>%s</defs>%s" % (grad_def(GRAD_LIGHT), symbol_body("url(#zhihui)", GOLD))
    )
    # 2) 深底
    assets["logo-symbol-dark.svg"] = svg(
        "<defs>%s</defs>%s" % (grad_def(GRAD_DARK), symbol_body("url(#zhihui)", GOLD))
    )
    # 3) 单色版（深底 / 浅底）
    assets["logo-symbol-mono-white.svg"] = svg(symbol_body(WHITE, GOLD))
    assets["logo-symbol-mono-ink.svg"] = svg(symbol_body(INK, GOLD))
    # 4) 纯紫扁平版（<32px 与无法渐变场景）
    assets["logo-symbol-flat.svg"] = svg(symbol_body(VIOLET, GOLD))
    # 5) 无金色版（双色受限场景，如烫印/单色印刷）
    assets["logo-symbol-no-gold.svg"] = svg(
        "<defs>%s</defs>%s" % (grad_def(GRAD_LIGHT), symbol_body("url(#zhihui)"))
    )
    # 6) favicon：线幅加粗、方点放大，保证 32px 可辨
    fav = symbol_body("#7C3AED", GOLD, node=FAV_NODE, path=FAV_PATH, width=FAV_W)
    assets["favicon.svg"] = svg(fav)
    # 7) 16px 专用：像素对齐（2px 线幅、3px 台阶），避免 64 网格缩到 16px 变糊
    tiny = svg(
        '<path d="M5 11 H8 V8 H11 V5 H14" fill="none" stroke="#7C3AED" stroke-width="2" '
        'stroke-linejoin="miter" stroke-linecap="butt"/>'
        f'<rect x="1" y="9" width="4" height="4" fill="{GOLD}"/>',
        view="0 0 16 16", w=16, h=16,
    )
    assets["favicon-16.svg"] = tiny
    return assets


def build_tiles():
    """App 图标：1024 画布，12.5% 圆角，标志占 62.5% 居中。"""
    assets = {}
    # 以“墨迹”而非画布为基准：让图形墨迹占图标 66%，避免居中留白过大
    scale = 1024 * 0.66 / 48
    off_x = 512 - 32 * scale
    off_y = 512 - 32.75 * scale

    dark = (
        '<defs>'
        '<linearGradient id="tilebg" x1="0" y1="0" x2="0" y2="1024" gradientUnits="userSpaceOnUse">'
        '<stop offset="0" stop-color="#1B1D26"/><stop offset="1" stop-color="#0D0E12"/></linearGradient>'
        '<radialGradient id="glow" cx="0.5" cy="0.42" r="0.62">'
        '<stop offset="0" stop-color="#8B5CF6" stop-opacity="0.22"/>'
        '<stop offset="1" stop-color="#8B5CF6" stop-opacity="0"/></radialGradient>'
        + grad_def(GRAD_DARK, 0, 0, 64, 64)
        + "</defs>"
        '<rect width="1024" height="1024" rx="128" fill="url(#tilebg)"/>'
        '<rect width="1024" height="1024" rx="128" fill="url(#glow)"/>'
        f'<g transform="translate({off_x},{off_y}) scale({scale})">{symbol_body("url(#zhihui)", GOLD)}</g>'
    )
    assets["icon-tile-dark.svg"] = svg(dark, view="0 0 1024 1024", w=1024, h=1024)

    light = (
        '<defs>'
        '<linearGradient id="tilebg" x1="0" y1="0" x2="0" y2="1024" gradientUnits="userSpaceOnUse">'
        f'<stop offset="0" stop-color="#FDFDFE"/><stop offset="1" stop-color="{PAPER}"/></linearGradient>'
        + grad_def(GRAD_LIGHT, 0, 0, 64, 64)
        + "</defs>"
        '<rect width="1024" height="1024" rx="128" fill="url(#tilebg)"/>'
        '<rect x="0.75" y="0.75" width="1022.5" height="1022.5" rx="127.5" fill="none" stroke="#E4E4E7" stroke-width="1.5"/>'
        f'<g transform="translate({off_x},{off_y}) scale({scale})">{symbol_body("url(#zhihui)", GOLD)}</g>'
    )
    assets["icon-tile-light.svg"] = svg(light, view="0 0 1024 1024", w=1024, h=1024)
    return assets


def build_alternatives():
    """两个备选命名的标志，仅用于方案对比页。"""
    assets = {}
    # 尺规 RULE：直角尺 + 刻度；直角语言与现有品牌一致
    chigui = (
        "<defs>%s</defs>" % grad_def(GRAD_LIGHT)
        + '<rect x="10" y="8" width="9" height="46" fill="url(#zhihui)"/>'
        '<rect x="10" y="45" width="46" height="9" fill="url(#zhihui)"/>'
        + "".join(
            f'<rect x="19" y="{y}" width="6" height="2.2" fill="{VIOLET_LT}"/>'
            for y in (16, 26, 36)
        )
        + f'<rect x="50" y="47" width="6" height="5" fill="{GOLD}"/>'
    )
    assets["alt-chigui.svg"] = svg(chigui)

    # 筹算 TALLY：四根算筹 + 一道上扬的刻痕
    rods = "".join(
        f'<rect x="{x}" y="{52 - h}" width="6" height="{h}" fill="url(#zhihui)"/>'
        for x, h in ((9, 14), (20, 22), (31, 28), (42, 34))
    )
    chousuan = (
        "<defs>%s</defs>" % grad_def(GRAD_LIGHT)
        + rods
        + f'<path d="M5 38 L49 27" fill="none" stroke="{GOLD}" stroke-width="4" stroke-linecap="butt"/>'
    )
    assets["alt-chousuan.svg"] = svg(chousuan)
    return assets


def build_lockups():
    """锁定组合：图形 + 中文 + 英文。文本用系统字体，导出 PNG 后即为位图标准。"""
    assets = {}
    songti = "'Songti SC','STSong','Noto Serif SC',serif"
    mono = "'JetBrains Mono','IBM Plex Mono',monospace"

    def horizontal(color_cn, color_en, grad, node):
        return svg(
            "<defs>%s</defs>" % grad_def(grad)
            + f'<g transform="translate(0,4) scale(0.875)">{symbol_body("url(#zhihui)", node)}</g>'
            + f'<text x="74" y="38" font-family="{songti}" font-size="38" font-weight="700" '
            f'letter-spacing="2" fill="{color_cn}">知微</text>'
            + f'<text x="76" y="56" font-family="{mono}" font-size="8" letter-spacing="3.2" '
            f'fill="{color_en}">TICKWISE</text>',
            view="0 0 176 64", w=352, h=128,
        )

    assets["lockup-horizontal-dark.svg"] = horizontal("#FAFAFA", "#C4B5FD", GRAD_DARK, GOLD)
    assets["lockup-horizontal-light.svg"] = horizontal(INK, "#7C3AED", GRAD_LIGHT, GOLD)
    return assets


def write_assets():
    ASSETS.mkdir(parents=True, exist_ok=True)
    all_assets = {}
    for group in (build_symbols(), build_tiles(), build_alternatives(), build_lockups()):
        all_assets.update(group)
    for name, content in all_assets.items():
        (ASSETS / name).write_text(content, encoding="utf-8")
    return sorted(all_assets)


# ---------------------------------------------------------------- PNG 导出
def render(html_content, out, w, h, scale=1, bg="00000000"):
    TMP.mkdir(parents=True, exist_ok=True)
    page = TMP / (out.stem + ".html")
    page.write_text(html_content, encoding="utf-8")
    cmd = [
        CHROME,
        "--headless=new",
        "--disable-gpu",
        "--hide-scrollbars",
        "--no-first-run",
        "--no-default-browser-check",
        f"--user-data-dir={TMP/'profile'}",
        f"--force-device-scale-factor={scale}",
        f"--window-size={w},{h}",
        f"--default-background-color={bg}",
        f"--screenshot={out}",
        page.as_uri(),
    ]
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def wrap(svg_markup, w, h):
    return (
        "<!doctype html><html><head><meta charset='utf-8'><style>"
        f"html,body{{margin:0;width:{w}px;height:{h}px;overflow:hidden;background:transparent}}"
        f"svg{{display:block;width:{w}px;height:{h}px}}"
        "</style></head><body>" + svg_markup + "</body></html>"
    )


def sips_resize(src, dst, size):
    """用 macOS 自带 sips 从大图派生小尺寸（保留透明通道，避免 Chrome 小窗渲染卡死）。"""
    subprocess.run(
        ["sips", "-z", str(size), str(size), str(src), "--out", str(dst)],
        check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )


def export_pngs():
    PNG.mkdir(parents=True, exist_ok=True)
    jobs = [
        # (svg 文件, 输出, 宽, 高, 背景) —— 均按大尺寸渲染，小图由 sips 派生
        ("logo-symbol-dark.svg", "symbol-dark-1024.png", 1024, 1024, "00000000"),
        ("logo-symbol.svg", "symbol-light-1024.png", 1024, 1024, "00000000"),
        ("logo-symbol-flat.svg", "symbol-flat-256.png", 256, 256, "00000000"),
        ("icon-tile-dark.svg", "tile-dark-1024.png", 1024, 1024, "00000000"),
        ("icon-tile-light.svg", "tile-light-1024.png", 1024, 1024, "00000000"),
        ("favicon.svg", "favicon-256.png", 256, 256, "00000000"),
        ("favicon-16.svg", "favicon16-64.png", 64, 64, "00000000"),
        ("alt-chigui.svg", "alt-chigui.png", 256, 256, "00000000"),
        ("alt-chousuan.svg", "alt-chousuan.png", 256, 256, "00000000"),
        ("lockup-horizontal-dark.svg", "lockup-dark.png", 704, 256, "0B0C10FF"),
        ("lockup-horizontal-light.svg", "lockup-light.png", 704, 256, "F6F6F8FF"),
    ]
    for svg_name, out_name, w, h, bg in jobs:
        markup = (ASSETS / svg_name).read_text(encoding="utf-8").split("\n", 1)[1]
        render(wrap(markup, w, h), PNG / out_name, w, h, scale=1, bg=bg)

    derived = [
        ("symbol-dark-1024.png", "symbol-dark-512.png", 512),
        ("symbol-dark-1024.png", "symbol-dark-128.png", 128),
        ("symbol-light-1024.png", "symbol-light-512.png", 512),
        ("symbol-flat-256.png", "symbol-flat-32.png", 32),
        ("tile-dark-1024.png", "tile-dark-512.png", 512),
        ("tile-light-1024.png", "tile-light-512.png", 512),
        ("favicon-256.png", "favicon-32.png", 32),
        ("favicon-256.png", "favicon-16.png", 16),
        ("favicon16-64.png", "favicon-16-exact.png", 16),
    ]
    for src, dst, size in derived:
        sips_resize(PNG / src, PNG / dst, size)
    return len(jobs) + len(derived)


if __name__ == "__main__":
    names = write_assets()
    n = export_pngs()
    print(f"SVG {len(names)} 个：")
    for n_ in names:
        print("  -", n_)
    print(f"PNG {n} 个已导出到 {PNG}")
