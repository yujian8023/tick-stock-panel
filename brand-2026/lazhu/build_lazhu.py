#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""蜡烛仔 AI · 标志四版（SVG + PNG）。"""
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PNG = ROOT / "png"
TMP = Path(tempfile.gettempdir()) / "lazhu-build"
CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"

RED, GREEN, INK = "#D8392E", "#0F8A5F", "#16171B"


def svg(body, label):
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64" width="64" height="64" '
        f'role="img" aria-label="{label}">\n{body}\n</svg>\n'
    )


def face(cx, cy, r=2.3, mouth_w=8.4, mouth_dy=6.6):
    """一张笑脸：两只眼 + 一道弧。"""
    return (
        f'<circle cx="{cx - r*1.9:.1f}" cy="{cy}" r="{r}" fill="#FFFFFF"/>'
        f'<circle cx="{cx + r*1.9:.1f}" cy="{cy}" r="{r}" fill="#FFFFFF"/>'
        f'<path d="M{cx - mouth_w/2:.1f} {cy + mouth_dy - 2:.1f} Q{cx:.1f} {cy + mouth_dy + 2.4:.1f} '
        f'{cx + mouth_w/2:.1f} {cy + mouth_dy - 2:.1f}" fill="none" stroke="#FFFFFF" stroke-width="2.2"/>'
    )


# ---------------------------------------------------------------- A 素仔
def a_plain():
    body = (
        f'<line x1="32" y1="9" x2="32" y2="17.5" stroke="{RED}" stroke-width="2.8"/>'
        f'<rect x="22" y="17.5" width="20" height="35" rx="5" fill="{RED}"/>'
        f'<line x1="32" y1="52.5" x2="32" y2="58" stroke="{RED}" stroke-width="2.8"/>'
        + face(32, 30, 2.2, 8, 6.2)
    )
    return svg(body, "蜡烛仔")


# ---------------------------------------------------------------- B i 仔
def b_dot():
    body = (
        # 引线 = 字母 i 的竖，头上一点绿 = 那个点
(   f'<line x1="32" y1="13" x2="32" y2="17.5" stroke="{RED}" stroke-width="2.6"/>'
        f'<circle cx="32" cy="8.6" r="3.2" fill="{GREEN}"/>'
        f'<rect x="22" y="17.5" width="20" height="35" rx="5" fill="{RED}"/>'
        f'<line x1="32" y1="52.5" x2="32" y2="57.5" stroke="{RED}" stroke-width="2.6"/>'
        + face(32, 30, 2.2, 8, 6.2))
    )
    return svg(body, "蜡烛仔 i")


# ---------------------------------------------------------------- C 答话仔
def c_bubble():
    body = (
(   f'<line x1="28" y1="12" x2="28" y2="20" stroke="{RED}" stroke-width="2.8"/>'
        f'<rect x="18" y="20" width="20" height="33" rx="5" fill="{RED}"/>'
        f'<line x1="28" y1="53" x2="28" y2="58" stroke="{RED}" stroke-width="2.8"/>'
        + face(28, 32, 2.2, 8, 6.2))
        # 右上角的气泡 + 正在输出的两个点
        + f'<path d="M41 6 H55 A4.5 4.5 0 0 1 55 15 H47 L43.5 18.4 V15 H41 A4.5 4.5 0 0 1 41 6 Z" fill="{GREEN}"/>'
        '<circle cx="45.4" cy="10.4" r="1.35" fill="#FFFFFF"/>'
        '<circle cx="50" cy="10.4" r="1.35" fill="#FFFFFF"/>'
    )
    return svg(body, "蜡烛仔 答话")


# ---------------------------------------------------------------- D 一家仔
def d_family():
    body = (
        # 绿仔在后
        f'<line x1="15" y1="24" x2="15" y2="31" stroke="{GREEN}" stroke-width="2.2"/>'
        f'<rect x="6.5" y="30.5" width="16" height="21" rx="5" fill="{GREEN}"/>'
        f'<line x1="15" y1="51" x2="15" y2="56" stroke="{GREEN}" stroke-width="2.2"/>'
        # 红仔在前
        f'<line x1="39" y1="9.5" x2="39" y2="17.5" stroke="{RED}" stroke-width="3"/>'
        f'<rect x="28" y="17" width="22" height="34" rx="6.5" fill="{RED}"/>'
        f'<line x1="39" y1="51" x2="39" y2="57" stroke="{RED}" stroke-width="3"/>'
        + face(39, 30)
    )
    return svg(body, "蜡烛仔 一家")


MARKS = {"lazhu-a": a_plain, "lazhu-b": b_dot, "lazhu-c": c_bubble, "lazhu-d": d_family}


def render(markup, out, size=512):
    TMP.mkdir(parents=True, exist_ok=True)
    body = markup.split("\n", 1)[1]
    page = TMP / (out.stem + ".html")
    page.write_text(
        "<!doctype html><meta charset='utf-8'><style>"
        f"html,body{{margin:0;width:{size}px;height:{size}px;overflow:hidden;background:transparent}}"
        f"svg{{display:block;width:{size}px;height:{size}px}}"
        "</style>" + body, encoding="utf-8")
    subprocess.run(
        [CHROME, "--headless=new", "--disable-gpu", "--hide-scrollbars",
         "--no-first-run", f"--user-data-dir={TMP/'prof'}",
         f"--window-size={size},{size}", "--default-background-color=00000000",
         f"--screenshot={out}", page.as_uri()],
        check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def resize(src, dst, size):
    subprocess.run(["sips", "-z", str(size), str(size), str(src), "--out", str(dst)],
                   check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


if __name__ == "__main__":
    PNG.mkdir(exist_ok=True)
    only = [a for a in sys.argv[1:] if a in MARKS]
    for name, fn in MARKS.items():
        if only and name not in only:
            continue
        markup = fn()
        (ROOT / f"{name}.svg").write_text(markup, encoding="utf-8")
        render(markup, PNG / f"{name}-512.png")
        for s in (128, 32, 16):
            resize(PNG / f"{name}-512.png", PNG / f"{name}-{s}.png", s)
        print("ok", name)
