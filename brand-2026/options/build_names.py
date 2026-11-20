#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生成 options/候选名.html + preview/候选名.png：7 个通俗名，附抖音依据。"""
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent
prev = ROOT / "preview"
prev.mkdir(exist_ok=True)
CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"

RED, GREEN, INK, PAPER = "#D8392E", "#0F8A5F", "#16171B", "#FAF9F6"

ROWS = [
    ("盘后", "AFTERBELL", ["复盘", "最短", "专业"], "收盘之后，事情才看得清。",
     "抖音上点赞 3 万＋的行情内容，几乎都是「盘后」在说；两个字，最不像荐股号。"),
    ("看懂大A", "PLAIN A", ["大A", "说人话", "新手"], "说人话，看懂大A。",
     "「新手必懂」「大白话」「说人话」这类教学内容稳定 1.6 万赞；「大A」是全民称呼。"),
    ("天天看盘", "DAILY KAN", ["节奏", "日更", "四字"], "每天十分钟，心里有数。",
     "呼应每日复盘的更新节奏；四字有韵律，口播报名字不发拗。"),
    ("复盘间", "REVIEW ROOM", ["复盘", "场景", "同构"], "一个人也能开的复盘会。",
     "「复盘」是标题里出现最多的词；站内本来就有 Review 模块，名字和功能是一回事。"),
    ("小K看盘", "LITTLE K", ["K线", "拟人", "表情包"], "K 线小人，替你看盘。",
     "K 线形态、K 线入门内容长期有人看；配蜡烛仔能做头像和表情包，最容易被转发。"),
    ("红绿笔记", "RED-GREEN NOTES", ["红绿", "学习感", "克制"], "红绿都记下来。",
     "红绿是评论区通用语；「笔记」带学习感，适合你现在这个文化宣传的方向。"),
    ("盯盘猫", "WATCHCAT", ["动物", "记忆点", "已有"], "它替你盯着。",
     "动物是最强的记忆点；站内已经有「追涨猫」，名字可以顺着已有模块长出来。"),
]

rows = "".join(
    f'''<div class="row">
      <div class="nm"><b>{cn}</b><span>{en}</span></div>
      <div class="mid"><div class="tags">{''.join(f'<i>{t}</i>' for t in tags)}</div>
        <p class="line">{line}</p></div>
      <div class="why">{why}</div>
    </div>''' for cn, en, tags, line, why in ROWS
)

HTML = f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><style>
 body {{ margin:0; width:1320px; background:{PAPER}; color:{INK};
        font-family:-apple-system,"PingFang SC",sans-serif; }}
 .in {{ padding:50px 56px 40px; }}
 .top {{ display:flex; justify-content:space-between; align-items:flex-end;
        border-bottom:2px solid {INK}; padding-bottom:14px; }}
 .top h1 {{ font-family:"Songti SC",serif; font-size:36px; margin:0; font-weight:700; }}
 .top h1 em {{ font-style:normal; color:{RED}; }}
 .top span {{ font-size:11px; letter-spacing:.2em; color:#9C978D; }}
 .sub {{ font-size:12.5px; color:#7A766E; margin:14px 0 0; line-height:1.8; }}
 .row {{ display:grid; grid-template-columns:210px 330px 1fr; gap:26px; align-items:center;
        padding:22px 0; border-bottom:1px solid #E4E1DA; }}
 .nm b {{ display:block; font-family:"Songti SC",serif; font-size:34px; letter-spacing:.08em;
          line-height:1.15; }}
 .nm span {{ display:block; font-size:9.5px; letter-spacing:.24em; color:#9C978D; margin-top:6px; }}
 .tags {{ display:flex; gap:6px; margin-bottom:8px; }}
 .tags i {{ font-style:normal; font-size:10px; letter-spacing:.06em; color:#4A4740;
           border:1px solid #DCD8CF; border-radius:4px; padding:2px 6px; background:#fff; }}
 .line {{ margin:0; font-size:15px; color:{INK}; }}
 .why {{ font-size:12.5px; line-height:1.85; color:#6B6862; }}
 .foot {{ margin-top:26px; display:flex; justify-content:space-between;
         font-size:11px; color:#9C978D; letter-spacing:.06em; }}
 .foot b {{ color:{RED}; font-weight:600; }}
</style></head><body><div class="in">
 <div class="top"><h1>七个<em>说得出口</em>的名字</h1><span>抖音 A 股内容观察 · 2026.11</span></div>
 <p class="sub">看了一圈近 30 天点赞最高的 A 股内容：标题里最高频的是「复盘」，最口语的是「大A」，
 最能留住人的是「说人话」「新手必懂」。下面七个名字都从这些词里长出来，且不含「股、涨、牛、赚」。</p>
 {rows}
 <div class="foot"><span>观察样本：抖音 A 股/复盘/涨停/量化/散户 关键词近 30 天高赞内容</span>
 <span>推荐：<b>盘后</b> ／ <b>看懂大A</b></span></div>
</div></body></html>"""

out = ROOT / "候选名.html"
out.write_text(HTML, encoding="utf-8")
subprocess.run(
    [CHROME, "--headless=new", "--disable-gpu", "--hide-scrollbars", "--no-first-run",
     f"--user-data-dir={prev/'prof-n'}", "--window-size=1320,990",
     f"--screenshot={prev/'候选名.png'}", out.as_uri()],
    check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
)
print("names ok")
