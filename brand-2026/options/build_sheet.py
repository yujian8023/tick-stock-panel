#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生成 options/四方案对照.html 与 preview/四方案.png：四个标志并排一张图。"""
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent
prev = ROOT / "preview"
prev.mkdir(exist_ok=True)
CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"

RED, GREEN, INK, PAPER = "#D8392E", "#0F8A5F", "#16171B", "#FAF9F6"

ITEMS = [
    ("a-bars", "A", "三连板", "它就是行情"),
    ("a2-limit", "A-2", "封板", "它顶到涨停"),
    ("b-candle", "B", "蜡烛仔", "它会说话"),
    ("c-seal", "C", "知微印", "它是印章"),
]


def svg_inline(name, size):
    raw = (ROOT / f"{name}.svg").read_text(encoding="utf-8")
    body = raw.split("\n", 1)[1].rsplit("</svg>", 1)[0]
    return f'<svg viewBox="0 0 64 64" width="{size}" height="{size}" style="display:block">{body}</svg>'


cells = "".join(
    f'<div class="cell"><div class="mk">{svg_inline(k, 176)}</div>'
    f'<span class="no">{no}</span><h3>{t}</h3><p>{h}</p></div>'
    for k, no, t, h in ITEMS
)

HTML = f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><style>
 body {{ margin:0; width:1560px; background:{PAPER};
        font-family:-apple-system,"PingFang SC",sans-serif; color:{INK}; }}
 .in {{ padding:52px 64px 40px; }}
 .top {{ display:flex; justify-content:space-between; align-items:baseline;
        border-bottom:1px solid #E4E1DA; padding-bottom:16px; }}
 .top b {{ font-family:"Songti SC",serif; font-size:31px; letter-spacing:.02em; }}
 .top b em {{ font-style:normal; color:{RED}; }}
 .top span {{ font-size:11px; letter-spacing:.2em; color:#9C978D; }}
 .row {{ display:grid; grid-template-columns:repeat(4,1fr); gap:20px; margin-top:30px; }}
 .cell {{ background:#fff; border:1px solid #E4E1DA; border-radius:16px; padding:22px 20px 20px;
         display:flex; flex-direction:column; align-items:center; }}
 .mk {{ height:180px; display:flex; align-items:center; }}
 .no {{ font-family:ui-monospace,monospace; font-size:11px; color:#fff; background:{INK};
       border-radius:5px; padding:2px 7px; margin-top:12px; letter-spacing:.06em; }}
 h3 {{ font-family:"Songti SC",serif; font-size:24px; margin:10px 0 3px; font-weight:700; }}
 p {{ margin:0; font-size:12.5px; color:#7A766E; }}
 .foot {{ margin-top:22px; display:flex; justify-content:space-between;
         font-size:11px; color:#9C978D; letter-spacing:.06em; }}
</style></head><body><div class="in">
 <div class="top"><b>知微 · 红与绿<em> 四个方向</em></b><span>2026.11 / 第 2 版</span></div>
 <div class="row">{cells}</div>
 <div class="foot"><span>红 {RED}　绿 {GREEN}　墨 {INK}</span><span>TICKWISE</span></div>
</div></body></html>"""

out = ROOT / "四方案对照.html"
out.write_text(HTML, encoding="utf-8")
subprocess.run(
    [CHROME, "--headless=new", "--disable-gpu", "--hide-scrollbars", "--no-first-run",
     f"--user-data-dir={prev/'prof5'}", "--window-size=1560,560",
     f"--screenshot={prev/'四方案.png'}", out.as_uri()],
    check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
)
print("sheet ok")
