#!/usr/bin/env python3
"""把 角色形象.html 打成单文件（图片全部内嵌 base64），便于直接发给别人打开。

用法：/tmp/.mascotvenv/bin/python build_single.py
输入：角色形象.html + /tmp/mascot512/ 下的压缩图（560px）
输出：形象表-单文件.html
"""
import base64
import re
from pathlib import Path

ROOT = Path(__file__).parent
SRC_HTML = ROOT / "角色形象.html"
IMG_DIR = Path("/tmp/mascot512")
OUT_HTML = ROOT / "形象表-单文件.html"


def data_uri(name: str) -> str:
    p = IMG_DIR / name
    if not p.exists():
        p = ROOT / "png" / name
    raw = p.read_bytes()
    return "data:image/png;base64," + base64.b64encode(raw).decode("ascii")


html = SRC_HTML.read_text(encoding="utf-8")

missing = []


def repl(m):
    src = m.group(1)
    name = Path(src).name
    if not (IMG_DIR / name).exists() and not (ROOT / "png" / name).exists() \
            and not (ROOT / "raw" / name).exists():
        missing.append(src)
        return m.group(0)
    if name == "reference.png":
        uri = "data:image/png;base64," + base64.b64encode(
            (ROOT / "raw" / "reference.png").read_bytes()).decode("ascii")
    else:
        uri = data_uri(name)
    return f'src="{uri}"'


html = re.sub(r'src="([^"]+)"', repl, html)
if missing:
    raise SystemExit(f"missing images: {missing}")

OUT_HTML.write_text(html, encoding="utf-8")
print(f"{OUT_HTML.name}: {OUT_HTML.stat().st_size / 1024 / 1024:.2f} MB")
