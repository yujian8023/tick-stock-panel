#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""蜡烛仔 AI · 标志提案页 + 预览图。"""
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent
OUT = ROOT.parent
prev = ROOT / "preview"
prev.mkdir(exist_ok=True)
CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"

RED, GREEN, INK, PAPER = "#D8392E", "#0F8A5F", "#16171B", "#FAF9F6"
RED_LT, GREEN_LT, PAPER_INK = "#F0524A", "#17A06F", "#F7F6F3"


def mark(name, size, dark=False):
    raw = (ROOT / f"{name}.svg").read_text(encoding="utf-8")
    body = raw.split("\n", 1)[1].rsplit("</svg>", 1)[0]
    if dark:
        body = body.replace(RED, RED_LT).replace(GREEN, GREEN_LT).replace(INK, PAPER_INK)
    return f'<svg viewBox="0 0 64 64" width="{size}" height="{size}" style="display:block">{body}</svg>'


CARDS = [
    dict(k="lazhu-a", no="01", title="素仔", en="PLAIN", line="没有装饰，只有一支蜡烛。",
         use="单色印刷、水印、报告页脚",
         good="最耐看，任何底色都能用，黑白印刷也不变形。",
         bad="看不出“AI”，只能靠字标补。"),
    dict(k="lazhu-b", no="02", title="点灯仔", en="STATUS DOT", line="头顶一点绿，是它的状态灯。",
         use="主标、favicon、导航栏、App 图标",
         good="绿点点在引线上，顺带读成字母 i；缩到 16px 仍是一个小人。",
         bad="点太小会像帽球，放大时要控制直径。"),
    dict(k="lazhu-c", no="03", title="答话仔", en="TALKING", line="吐出气泡时，它在说话。",
         use="开屏、客服、空状态、片头、社交图",
         good="一眼是 AI 助手：气泡里两点是“正在输出”。",
         bad="16px 时气泡会糊成绿块，小尺寸必须换回点灯仔。"),
    dict(k="lazhu-d", no="04", title="一家仔", en="FAMILY", line="红仔在前，绿仔在后。",
         use="表情包、社群头像、活动、周边",
         good="一个形象变两个角色，红绿都出场，最适合做表情和动画。",
         bad="两个实体会挤占空间，不适合做最小图标。"),
]

cards = ""
for c in CARDS:
    cards += f'''
<section class="card">
  <div class="badge">{c['no']}</div>
  <div class="c-body">
    <div class="stage">{mark(c['k'], 190)}</div>
    <div class="c-text">
      <h3>{c['title']}<em>{c['en']}</em></h3>
      <p class="line">{c['line']}</p>
      <dl>
        <dt>用在</dt><dd>{c['use']}</dd>
        <dt>成立</dt><dd>{c['good']}</dd>
        <dt>代价</dt><dd>{c['bad']}</dd>
      </dl>
      <div class="sizes">
        <span>{mark(c['k'], 64)}<i>64</i></span>
        <span>{mark(c['k'], 32)}<i>32</i></span>
        <span>{mark(c['k'], 16)}<i>16</i></span>
      </div>
    </div>
  </div>
</section>'''

lock = f'''
<div class="lock">
  <div class="lk light">{mark('lazhu-b', 44)}<div class="nm"><b>蜡烛仔</b></div><em class="ai">AI</em></div>
  <div class="lk dark">{mark('lazhu-b', 44, True)}<div class="nm"><b>蜡烛仔</b></div><em class="ai">AI</em></div>
  <div class="lk light">{mark('lazhu-c', 44)}<div class="nm"><b>蜡烛仔</b></div><em class="ai g">AI</em></div>
</div>'''

HTML = f'''<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<title>蜡烛仔 AI · 标志提案</title>
<style>
  :root {{ --red:{RED}; --green:{GREEN}; --ink:{INK}; --paper:{PAPER};
          --line:#E4E1DA; --sub:#6B6862; }}
  * {{ box-sizing:border-box; }}
  body {{ margin:0; background:var(--paper); color:var(--ink);
    font-family:-apple-system,"PingFang SC",sans-serif; -webkit-font-smoothing:antialiased; }}
  .wrap {{ max-width:1180px; margin:0 auto; padding:0 48px 110px; }}

  header {{ padding:80px 0 52px; }}
  .kicker {{ font-size:11.5px; letter-spacing:.22em; color:var(--sub); }}
  h1 {{ font-family:"Songti SC",serif; font-weight:700; font-size:62px; line-height:1.15;
        margin:16px 0 0; letter-spacing:.02em; }}
  h1 em {{ font-style:normal; color:var(--red); }}
  .lede {{ max-width:660px; margin-top:20px; font-size:16px; line-height:1.85; color:#45433F; }}
  .creed {{ margin-top:26px; padding-left:16px; border-left:2px solid var(--red);
            font-size:15px; line-height:1.8; color:#33312D; }}
  .creed span {{ display:block; font-size:11px; letter-spacing:.14em; color:#9C978D; margin-bottom:6px; }}

  .hero {{ display:grid; grid-template-columns:1fr 1fr; gap:16px; margin-top:44px; }}
  .hero .box {{ border-radius:16px; aspect-ratio:1.35; display:flex; align-items:center;
               justify-content:center; }}
  .hero .w {{ background:#fff; border:1px solid var(--line); }}
  .hero .b {{ background:#0A0A0B; }}

  .card {{ border-top:1px solid var(--line); margin-top:56px; padding-top:34px; }}
  .badge {{ font-family:ui-monospace,"SF Mono",monospace; font-size:11px; color:#fff;
           background:var(--ink); border-radius:5px; padding:2px 7px; display:inline-block;
           letter-spacing:.08em; }}
  .c-body {{ display:grid; grid-template-columns:1fr 1fr; gap:44px; margin-top:16px;
            align-items:start; }}
  .stage {{ background:#fff; border:1px solid var(--line); border-radius:16px;
           aspect-ratio:1.15; display:flex; align-items:center; justify-content:center; }}
  .c-text h3 {{ font-family:"Songti SC",serif; font-size:30px; margin:6px 0 0; font-weight:700; }}
  .c-text h3 em {{ font-style:normal; font-size:10.5px; letter-spacing:.2em; color:#A8A49B;
                  margin-left:12px; vertical-align:4px; }}
  .line {{ font-size:15.5px; color:#33312D; margin:8px 0 20px; }}
  dl {{ margin:0; display:grid; grid-template-columns:44px 1fr; gap:10px 12px; }}
  dt {{ font-size:11px; letter-spacing:.1em; color:#9C978D; padding-top:3px; }}
  dd {{ margin:0; font-size:14px; line-height:1.85; color:#33312D; }}
  .sizes {{ display:flex; gap:22px; align-items:flex-end; margin-top:24px;
           padding-top:18px; border-top:1px dashed var(--line); }}
  .sizes span {{ display:flex; flex-direction:column; align-items:center; gap:8px; height:64px;
                justify-content:flex-end; }}
  .sizes i {{ font-style:normal; font-size:10px; color:#9C978D; font-family:ui-monospace,monospace; }}

  h2 {{ font-family:"Songti SC",serif; font-size:30px; margin:0 0 6px; }}
  .sec {{ margin-top:84px; border-top:1px solid var(--line); padding-top:48px; }}
  .sub2 {{ font-size:13px; color:#6B6862; line-height:1.8; margin:0 0 26px; }}

  .lock {{ display:flex; gap:14px; flex-wrap:wrap; align-items:center; }}
  .lk {{ display:flex; align-items:center; gap:10px; border-radius:12px; padding:12px 18px; }}
  .lk.light {{ background:#fff; border:1px solid var(--line); }}
  .lk.dark {{ background:#0A0A0B; }}
  .lk .nm b {{ font-family:"Songti SC",serif; font-size:26px; letter-spacing:.1em; font-weight:700; }}
  .lk.dark .nm b {{ color:{PAPER_INK}; }}
  .lk .ai {{ font-style:normal; font-family:ui-monospace,"SF Mono",monospace; font-size:10px;
            letter-spacing:.12em; color:#fff; background:var(--red); border-radius:4px;
            padding:3px 5px; transform:translateY(-6px); }}
  .lk .ai.g {{ background:var(--green); }}

  .apps {{ display:grid; grid-template-columns:repeat(3,1fr); gap:18px; }}
  .app {{ background:#fff; border:1px solid var(--line); border-radius:14px; padding:18px;
          display:flex; flex-direction:column; gap:12px; }}
  .app b {{ font-size:11px; letter-spacing:.12em; color:#9C978D; font-weight:600; }}
  .avatar {{ width:96px; height:96px; border-radius:50%; background:#0A0A0B;
             display:flex; align-items:center; justify-content:center; }}
  .fav {{ display:flex; gap:14px; align-items:flex-end; }}
  .fav div {{ background:#0A0A0B; border-radius:6px; padding:8px; display:flex; }}
  .vid {{ height:132px; border-radius:10px; position:relative;
          background:linear-gradient(135deg,#1b1c22,#3a3b45 55%,#6b3a33); overflow:hidden; }}
  .vid .cor {{ position:absolute; left:12px; top:12px; display:flex; align-items:center; gap:7px; }}
  .vid .cor b {{ font-family:"Songti SC",serif; font-size:13px; color:#fff; letter-spacing:.06em; }}
  .vid .tl {{ position:absolute; left:12px; bottom:12px; font-size:11px; color:#E7E3DA;
             letter-spacing:.04em; }}
  .pack {{ display:flex; gap:10px; }}
  .pack .p {{ flex:1; background:{PAPER}; border:1px solid var(--line); border-radius:10px;
             padding:10px; display:flex; flex-direction:column; align-items:center; gap:6px; }}
  .pack .p i {{ font-style:normal; font-size:10.5px; color:#6B6862; }}

  .rec {{ margin-top:76px; background:#0A0A0B; color:{PAPER_INK}; border-radius:18px;
          padding:46px 50px; display:grid; grid-template-columns:1.2fr 1fr; gap:40px;
          align-items:center; }}
  .rec h2 {{ color:#fff; }}
  .rec p {{ font-size:14px; line-height:1.9; color:#B9B5AC; }}
  .rec .big {{ font-family:"Songti SC",serif; font-size:23px; color:#fff; line-height:1.5;
               margin:0 0 14px; }}
  .rec .m {{ display:flex; justify-content:center; }}
  footer {{ margin-top:64px; border-top:1px solid var(--line); padding-top:20px;
            display:flex; justify-content:space-between; font-size:11px; color:#9C978D; }}
</style></head>
<body><div class="wrap">

<header>
  <div class="kicker">蜡烛仔 AI · 标志提案 · 2026.11</div>
  <h1>一支<em>会说话</em>的 K 线</h1>
  <div class="lede">
    主角只有一个：一支红蜡烛。它有上下影线，所以它是 K 线；它有张脸，所以它是个人。
    AI 不写在脸上，写在两处小地方——头顶那点绿，和嘴里吐出的气泡。
  </div>
  <div class="creed"><span>宗旨</span>把工具交给散户，把判断留给自己。</div>
  <div class="hero">
    <div class="box w">{mark('lazhu-b', 220)}</div>
    <div class="box b">{mark('lazhu-b', 220, True)}</div>
  </div>
</header>

{cards}

<section class="sec">
  <h2>字标</h2>
  <p class="sub2">名字用宋体，AI 用一枚小方标。方标不参与字形，所以换名字、换字号都不会散。</p>
  {lock}
</section>

<section class="sec">
  <h2>放上去是什么样</h2>
  <p class="sub2">三个最常被看见的位置：头像、标签页、视频角标。</p>
  <div class="apps">
    <div class="app"><b>社交头像 / 圆形裁切</b>
      <div class="avatar">{mark('lazhu-b', 62, True)}</div>
    </div>
    <div class="app"><b>favicon / 标签页</b>
      <div class="fav">
        <div>{mark('lazhu-b', 32, True)}</div>
        <div>{mark('lazhu-b', 16, True)}</div>
        <div style="background:#fff;border:1px solid var(--line)">{mark('lazhu-b', 16)}</div>
      </div>
    </div>
    <div class="app"><b>视频角标</b>
      <div class="vid">
        <div class="cor">{mark('lazhu-b', 20, True)}<b>蜡烛仔</b></div>
        <div class="tl">今天两市成交 1.7 万亿，红绿各半</div>
      </div>
    </div>
  </div>
  <div class="apps" style="margin-top:18px;grid-template-columns:1fr">
    <div class="app"><b>表情包（延展）</b>
      <div class="pack">
        <div class="p">{mark('lazhu-a', 58)}<i>在算</i></div>
        <div class="p">{mark('lazhu-c', 58)}<i>在说话</i></div>
        <div class="p">{mark('lazhu-d', 58)}<i>一家都来了</i></div>
      </div>
    </div>
  </div>
</section>

<section class="rec">
  <div>
    <h2 style="font-size:26px;margin-bottom:18px">建议怎么用</h2>
    <p class="big">主标用点灯仔，说话用答话仔，表情用一家仔。</p>
    <p>
      点灯仔是身份：导航栏、favicon、App 图标、任何比 32px 还小的地方，都用它，因为 16px 实测它还是个小人。
      答话仔是语气：开屏、客服、空状态、视频片头，只要它在“输出”，就挂上气泡。
      一家仔是关系：表情包和社群，红绿都出场，别让它替代主标。
      素仔只给印刷和单色水印，别放进界面。
    </p>
  </div>
  <div class="m">{mark('lazhu-c', 170, True)}</div>
</section>

<footer>
  <div>蜡烛仔 AI · 标志提案 · 2026-11-20</div>
  <div>红 {RED} ／ 绿 {GREEN} ／ 墨 {INK}</div>
</footer>

</div></body></html>'''

(ROOT / "标志提案.html").write_text(HTML, encoding="utf-8")

shots = [("总览", 1400, 1500, 0), ("细节", 1400, 1500, 1450), ("应用", 1400, 1300, 2700)]
for name, w, h, off in shots:
    html = HTML.replace("</head>", f"<style>body{{margin-top:-{off}px}}</style></head>")
    f = prev / f"_{name}.html"
    f.write_text(html, encoding="utf-8")
    subprocess.run(
        [CHROME, "--headless=new", "--disable-gpu", "--hide-scrollbars", "--no-first-run",
         f"--user-data-dir={prev/'prof'}", f"--window-size={w},{h}",
         f"--screenshot={prev/('提案-' + name + '.png')}", f.as_uri()],
        check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
print("page ok")
