#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""蜡烛仔 · 拟人版（红白双色，有表情、有手有脚）。"""
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PNG = ROOT / "png"
TMP = Path(tempfile.gettempdir()) / "lz2-build"
CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"

RED = "#D8392E"
DARK = "#9E271F"
W = "#FFFFFF"

# 骨架：身体 20×36；头顶一根影线（呆毛）；四肢是圆头线，末端放手/脚
BODY = '<rect x="22" y="14" width="20" height="36" rx="6.5" fill="{c}"/>'
WICK = '<line x1="32" y1="7.5" x2="32" y2="14" stroke="{c}" stroke-width="2.4"/>'


def limb(x1, y1, x2, y2, w=4.6):
    return (f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" stroke="{{c}}" '
            f'stroke-width="{w}" stroke-linecap="round"/>')


def hand(x, y, r=3.2):
    return f'<circle cx="{x}" cy="{y}" r="{r}" fill="{{c}}"/>'


def foot(x, y, rot=0):
    return (f'<ellipse cx="{x}" cy="{y}" rx="3.8" ry="2.3" fill="{{c}}" '
            f'transform="rotate({rot} {x} {y})"/>')


ARMS_DOWN = [limb(23, 29, 14.5, 36), hand(14.5, 36),
             limb(41, 29, 49.5, 36), hand(49.5, 36)]
ARMS_WAVE = [limb(41, 28, 50, 16.5), hand(50, 16.5, 3.4),
             limb(23, 30, 15, 38), hand(15, 38)]
ARMS_STEP = [limb(23, 28, 13.5, 31), hand(13.5, 31),
             limb(41, 30, 50.5, 27), hand(50.5, 27)]

LEGS_STAND = [limb(28, 48, 27, 54, 5), foot(26.6, 56.2),
              limb(36, 48, 37, 54, 5), foot(37.4, 56.2)]
LEGS_STEP = [limb(28, 48, 22, 54, 5), foot(20.6, 55.9, -20),
             limb(36, 48, 43, 54, 5), foot(44.4, 55.9, 20)]


def face(kind):
    if kind == "smile":
        return (
            '<circle cx="27" cy="26" r="2.4" fill="#FFF"/><circle cx="37" cy="26" r="2.4" fill="#FFF"/>'
            f'<circle cx="27" cy="26.4" r="1.15" fill="{DARK}"/><circle cx="37" cy="26.4" r="1.15" fill="{DARK}"/>'
            '<path d="M27.6 33.4 Q32 37.4 36.4 33.4" fill="none" stroke="#FFF" stroke-width="2.3"/>'
        )
    if kind == "worry":
        return (
            '<circle cx="27" cy="26.6" r="2.3" fill="#FFF"/><circle cx="37" cy="26.6" r="2.3" fill="#FFF"/>'
            f'<circle cx="27" cy="27" r="1.1" fill="{DARK}"/><circle cx="37" cy="27" r="1.1" fill="{DARK}"/>'
            '<path d="M24.2 22.4 L29.2 23.6" stroke="#FFF" stroke-width="1.7" stroke-linecap="round"/>'
            '<path d="M39.8 22.4 L34.8 23.6" stroke="#FFF" stroke-width="1.7" stroke-linecap="round"/>'
            '<path d="M28.6 34.6 Q32 33 35.4 34.6" fill="none" stroke="#FFF" stroke-width="2.1"/>'
        )
    if kind == "wow":
        return (
            '<circle cx="27" cy="25.4" r="3" fill="#FFF"/><circle cx="37" cy="25.4" r="3" fill="#FFF"/>'
            f'<circle cx="27" cy="25.8" r="1.2" fill="{DARK}"/><circle cx="37" cy="25.8" r="1.2" fill="{DARK}"/>'
            '<ellipse cx="32" cy="34.4" rx="2.2" ry="2.6" fill="#FFF"/>'
        )
    if kind == "wink":
        return (
            '<path d="M24.6 26 Q27 23.2 29.4 26" fill="none" stroke="#FFF" stroke-width="2.2" stroke-linecap="round"/>'
            '<circle cx="37" cy="26" r="2.4" fill="#FFF"/>'
            f'<circle cx="37" cy="26.4" r="1.15" fill="{DARK}"/>'
            '<path d="M28.2 33.6 Q32.4 37.2 36.6 32.6" fill="none" stroke="#FFF" stroke-width="2.3"/>'
        )
    raise ValueError(kind)


def svg(limbs, face_kind, label, color=RED):
    inner = (WICK + BODY).format(c=color)
    inner += "".join(l.replace("{c}", color) for l in limbs)
    inner += face(face_kind)
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64" width="64" height="64" '
        f'role="img" aria-label="{label}">\n{inner}\n</svg>\n'
    )


MARKS = {
    "zai-stand": lambda: svg(ARMS_DOWN + LEGS_STAND, "smile", "站桩仔"),
    "zai-wave": lambda: svg(ARMS_WAVE + LEGS_STAND, "smile", "招手仔"),
    "zai-step": lambda: svg(ARMS_STEP + LEGS_STEP, "smile", "跨步仔"),
    "zai-worry": lambda: svg(ARMS_DOWN + LEGS_STAND, "worry", "皱眉仔"),
    "zai-wow": lambda: svg(ARMS_WAVE + LEGS_STAND, "wow", "惊讶仔"),
    "zai-wink": lambda: svg(ARMS_STEP + LEGS_STAND, "wink", "眨眼仔"),
}


def render(markup, out, size=512):
    TMP.mkdir(parents=True, exist_ok=True)
    page = TMP / (out.stem + ".html")
    page.write_text(
        "<!doctype html><meta charset='utf-8'><style>"
        f"html,body{{margin:0;width:{size}px;height:{size}px;overflow:hidden;background:transparent}}"
        f"svg{{display:block;width:{size}px;height:{size}px}}"
        "</style>" + markup.split("\n", 1)[1], encoding="utf-8")
    subprocess.run(
        [CHROME, "--headless=new", "--disable-gpu", "--hide-scrollbars",
         "--no-first-run", f"--user-data-dir={TMP/'prof'}",
         f"--window-size={size},{size}", "--default-background-color=00000000",
         f"--screenshot={out}", page.as_uri()],
        check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


# ---------------------------------------------------------------- 16px 专用
def pix16():
    """16×16 缩减版：只留一张脸（四肢在这个尺寸会糊成一团）。"""
    inner = (
        '<rect x="3" y="2" width="10" height="12" rx="3.5" fill="{c}"/>'
        '<circle cx="6.2" cy="7" r="1.7" fill="#FFF"/>'
        '<circle cx="9.8" cy="7" r="1.7" fill="#FFF"/>'
        '<path d="M6.8 9.6 Q8 10.8 9.2 9.6" fill="none" stroke="#FFF" stroke-width="1"/>'
    ).format(c=RED)
    return ('<?xml version="1.0" encoding="UTF-8"?>\n'
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16" width="16" height="16" '
            'role="img" aria-label="蜡烛仔 16px">\n' + inner + '\n</svg>\n')


def build_pix():
    markup = pix16()
    (ROOT / "zai-stand-16exact.svg").write_text(markup, encoding="utf-8")
    # 小窗口截图会卡死 Chrome：先按大尺寸渲染，再用 sips 派生
    render(markup, PNG / "zai-stand-16exact-320.png", 320)
    for s_ in (16, 32):
        subprocess.run(["sips", "-z", str(s_), str(s_), str(PNG / "zai-stand-16exact-320.png"),
                        "--out", str(PNG / f"zai-stand-{s_}exact.png")],
                       check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    (PNG / "zai-stand-16exact-320.png").unlink()
    print("ok 16exact")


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
            subprocess.run(["sips", "-z", str(s), str(s), str(PNG / f"{name}-512.png"),
                            "--out", str(PNG / f"{name}-{s}.png")],
                           check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        print("ok", name)
    build_pix()


