#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""蜡烛仔 · 拟人版提案页 + 预览截图。"""
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent
prev = ROOT / "preview"
prev.mkdir(exist_ok=True)
CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"

RED, INK, PAPER = "#D8392E", "#16171B", "#FAF9F6"
RED_LT, PAPER_INK = "#F0524A", "#F7F6F3"


def mark(name, size, dark=False):
    raw = (ROOT / f"{name}.svg").read_text(encoding="utf-8")
    body = raw.split("\n", 1)[1].rsplit("</svg>", 1)[0]
    if dark:
        body = body.replace(RED, RED_LT).replace(INK, PAPER_INK)
    vb = "0 0 16 16" if "16exact" in name else "0 0 64 64"
    return f'<svg viewBox="{vb}" width="{size}" height="{size}" style="display:block">{body}</svg>'


POSES = [
    ("zai-stand", "站桩仔", "STAND", "正面站着，两手微张。",
     "主标、导航栏、App 图标、任何正式场合", "最稳的姿势，缩到 32px 依然是个小人。"),
    ("zai-wave", "招手仔", "WAVE", "一只手举起来打招呼。",
     "引导页、登录、空状态、视频片头", "有动作就有情绪，适合“第一次见你”的场景。"),
    ("zai-step", "跨步仔", "STEP", "迈开腿，一手前一手后。",
     "开始 / 进入 / 加载完成、活动页", "表示“动起来了”，不适合静止的角落。"),
]

FACES = [
    ("zai-stand", "笑", "默认表情，几乎所有界面都用它"),
    ("zai-worry", "愁", "数据缺失、接口报错、空结果"),
    ("zai-wow", "惊", "异常波动、涨停打开这类提醒"),
    ("zai-wink", "眨眼", "彩蛋、完成、加载成功"),
]

poses = "".join(f'''
<div class="p">
  <div class="pstage">{mark(k, 170)}</div>
  <h3>{t}<em>{en}</em></h3>
  <p class="pl">{line}</p>
  <dl><dt>用在</dt><dd>{use}</dd><dt>为什么</dt><dd>{why}</dd></dl>
</div>''' for k, t, en, line, use, why in POSES)

faces = "".join(f'''
<div class="f">
  <div>{mark(k, 108)}</div>
  <b>{t}</b><span>{use}</span>
</div>''' for k, t, use in FACES)

HTML = f'''<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<title>蜡烛仔 · 拟人版</title>
<style>
  :root {{ --red:{RED}; --ink:{INK}; --paper:{PAPER}; --line:#E4E1DA; --sub:#6B6862; }}
  * {{ box-sizing:border-box; }}
  body {{ margin:0; background:var(--paper); color:var(--ink);
    font-family:-apple-system,"PingFang SC",sans-serif; -webkit-font-smoothing:antialiased; }}
  .wrap {{ max-width:1180px; margin:0 auto; padding:0 48px 110px; }}

  header {{ padding:78px 0 44px; }}
  .kicker {{ font-size:11.5px; letter-spacing:.22em; color:var(--sub); }}
  h1 {{ font-family:"Songti SC",serif; font-weight:700; font-size:62px; line-height:1.15;
        margin:16px 0 0; letter-spacing:.02em; }}
  h1 em {{ font-style:normal; color:var(--red); }}
  .lede {{ max-width:640px; margin-top:20px; font-size:16px; line-height:1.85; color:#45433F; }}
  .rules {{ display:flex; gap:26px; margin-top:30px; flex-wrap:wrap; }}
  .rules div {{ flex:1 1 260px; }}
  .rules b {{ display:block; font-size:11px; letter-spacing:.1em; color:var(--sub); margin-bottom:7px; }}
  .rules p {{ margin:0; font-size:13.5px; line-height:1.8; color:#45433F; }}

  .hero {{ display:grid; grid-template-columns:1.1fr 1fr; gap:16px; margin-top:40px; }}
  .hero .box {{ border-radius:16px; display:flex; align-items:center; justify-content:center;
               aspect-ratio:1.25; }}
  .hero .w {{ background:#fff; border:1px solid var(--line); }}
  .hero .b {{ background:#0A0A0B; }}

  .sec {{ margin-top:80px; border-top:1px solid var(--line); padding-top:48px; }}
  h2 {{ font-family:"Songti SC",serif; font-size:30px; margin:0 0 6px; }}
  .sub2 {{ font-size:13px; color:#6B6862; line-height:1.8; margin:0 0 28px; }}

  .poses {{ display:grid; grid-template-columns:repeat(3,1fr); gap:22px; }}
  .p {{ background:#fff; border:1px solid var(--line); border-radius:16px; padding:18px; }}
  .pstage {{ display:flex; justify-content:center; align-items:center; height:200px; }}
  .p h3 {{ font-family:"Songti SC",serif; font-size:22px; margin:6px 0 0; font-weight:700; }}
  .p h3 em {{ font-style:normal; font-size:9.5px; letter-spacing:.2em; color:#A8A49B;
             margin-left:8px; vertical-align:3px; }}
  .pl {{ font-size:13.5px; color:#33312D; margin:6px 0 14px; }}
  dl {{ margin:0; display:grid; grid-template-columns:46px 1fr; gap:8px 10px; }}
  dt {{ font-size:10.5px; letter-spacing:.04em; color:#9C978D; padding-top:2px; white-space:nowrap; }}
  dd {{ margin:0; font-size:12.5px; line-height:1.75; color:#45433F; }}

  .faces {{ display:grid; grid-template-columns:repeat(4,1fr); gap:18px; }}
  .f {{ background:#fff; border:1px solid var(--line); border-radius:14px; padding:16px;
        display:flex; flex-direction:column; align-items:center; gap:4px; }}
  .f b {{ font-family:"Songti SC",serif; font-size:19px; }}
  .f span {{ font-size:11.5px; color:#7A766E; text-align:center; line-height:1.6; }}

  .sizes {{ display:flex; align-items:flex-end; gap:40px; background:#fff; border:1px solid var(--line);
           border-radius:16px; padding:26px 30px; }}
  .sizes .s {{ display:flex; flex-direction:column; align-items:center; gap:12px; }}
  .sizes .s i {{ font-style:normal; font-size:10.5px; color:#9C978D; font-family:ui-monospace,monospace; }}
  .sizes .note {{ margin-left:auto; max-width:430px; font-size:12.5px; line-height:1.8; color:#6B6862; }}

  .lock {{ display:flex; gap:14px; align-items:center; flex-wrap:wrap; }}
  .lk {{ display:flex; align-items:center; gap:10px; border-radius:12px; padding:12px 18px; }}
  .lk.light {{ background:#fff; border:1px solid var(--line); }}
  .lk.dark {{ background:#0A0A0B; }}
  .lk b {{ font-family:"Songti SC",serif; font-size:26px; letter-spacing:.1em; }}
  .lk.dark b {{ color:{PAPER_INK}; }}
  .lk .ai {{ font-style:normal; font-family:ui-monospace,"SF Mono",monospace; font-size:10px;
            letter-spacing:.12em; color:#fff; background:var(--red); border-radius:4px;
            padding:3px 5px; transform:translateY(-6px); }}

  .apps {{ display:grid; grid-template-columns:repeat(3,1fr); gap:18px; }}
  .app {{ background:#fff; border:1px solid var(--line); border-radius:14px; padding:18px;
          display:flex; flex-direction:column; gap:12px; }}
  .app b {{ font-size:11px; letter-spacing:.12em; color:#9C978D; font-weight:600; }}
  .avatar {{ width:96px; height:96px; border-radius:50%; background:#0A0A0B;
             display:flex; align-items:center; justify-content:center; }}
  .fav {{ display:flex; gap:14px; align-items:flex-end; }}
  .fav > div {{ background:#0A0A0B; border-radius:6px; padding:8px; display:flex; }}
  .vid {{ height:132px; border-radius:10px; position:relative; overflow:hidden;
          background:linear-gradient(135deg,#1b1c22,#3a3b45 55%,#6b3a33); }}
  .vid .cor {{ position:absolute; left:12px; top:12px; display:flex; align-items:center; gap:7px; }}
  .vid .cor b {{ font-family:"Songti SC",serif; font-size:13px; color:#fff; letter-spacing:.06em; }}
  .vid .tl {{ position:absolute; left:12px; bottom:12px; font-size:11px; color:#E7E3DA; }}

  .rec {{ margin-top:76px; background:#0A0A0B; color:{PAPER_INK}; border-radius:18px;
          padding:46px 50px; display:grid; grid-template-columns:1.3fr 1fr; gap:40px;
          align-items:center; }}
  .rec h2 {{ color:#fff; font-size:26px; }}
  .rec .big {{ font-family:"Songti SC",serif; font-size:22px; color:#fff; line-height:1.55; margin:0 0 14px; }}
  .rec p {{ font-size:13.5px; line-height:1.9; color:#B9B5AC; }}
  .rec .m {{ display:flex; justify-content:center; }}
  footer {{ margin-top:64px; border-top:1px solid var(--line); padding-top:20px;
            display:flex; justify-content:space-between; font-size:11px; color:#9C978D; }}
</style></head>
<body><div class="wrap">

<header>
  <div class="kicker">蜡烛仔 AI · 拟人版 · 2026.11</div>
  <h1>一个有<em>手脚</em>的小人</h1>
  <div class="lede">
    不再是符号，是一个角色。它是一根带影线的蜡烛，也是一个会站、会招手、会皱眉的小家伙。
    AI 不在别处，就在它的表情里——它在看，它在算，它也会犯错。
  </div>
  <div class="rules">
    <div><b>只用一种红</b><p>整只仔只有一个红 #D8392E，加白。没有绿：绿留给界面里的“跌”，不进标志。</p></div>
    <div><b>手和脚必须看得见</b><p>四肢用 4.6 宽的圆头线，末端有手掌和脚掌，缩到 32px 仍能看出人形。</p></div>
    <div><b>呆毛就是影线</b><p>头顶那根线是 K 线的上影线。下影线交给两条腿，所以它站着不会倒。</p></div>
  </div>
  <div class="hero">
    <div class="box w">{mark('zai-stand', 250)}</div>
    <div class="box b">{mark('zai-stand', 250, True)}</div>
  </div>
</header>

<section class="sec">
  <h2>三个动作</h2>
  <p class="sub2">同一个身体，换姿势就有不同的语气。标志只需要一个姿势，其余给界面用。</p>
  <div class="poses">{poses}</div>
</section>

<section class="sec">
  <h2>四张脸</h2>
  <p class="sub2">表情是最便宜的情绪接口：同一个仔，换个脸，就能替系统说话。</p>
  <div class="faces">{faces}</div>
</section>

<section class="sec">
  <h2>尺寸</h2>
  <p class="sub2">64 和 32 直接用小人；16px 是另一张图，只留脸。</p>
  <div class="sizes">
    <div class="s">{mark('zai-stand', 96)}<i>96</i></div>
    <div class="s">{mark('zai-stand', 64)}<i>64</i></div>
    <div class="s">{mark('zai-stand', 32)}<i>32</i></div>
    <div class="s">{mark('zai-stand-16exact', 16)}<i>16 实尺</i></div>
    <div class="note">
      16px 的手脚会糊成一团，所以单独做了一版“只剩一张脸”：红方块加两只眼睛和一个笑。
      这是有意的减法，不是偷懒——标签页里认得出是它，就够了。
    </div>
  </div>
</section>

<section class="sec">
  <h2>字标</h2>
  <p class="sub2">名字用宋体，AI 用一枚小方标，字号换了标也不会散。</p>
  <div class="lock">
    <div class="lk light">{mark('zai-stand', 40)}<b>蜡烛仔</b><em class="ai">AI</em></div>
    <div class="lk dark">{mark('zai-stand', 40, True)}<b>蜡烛仔</b><em class="ai">AI</em></div>
    <div class="lk light">{mark('zai-wave', 40)}<b>蜡烛仔</b><em class="ai">AI</em></div>
  </div>
</section>

<section class="sec">
  <h2>放上去是什么样</h2>
  <p class="sub2">头像、标签页、视频角标——三个最常被看见的位置。</p>
  <div class="apps">
    <div class="app"><b>社交头像 / 圆形裁切</b>
      <div class="avatar">{mark('zai-stand', 64, True)}</div>
    </div>
    <div class="app"><b>favicon / 标签页</b>
      <div class="fav">
        <div>{mark('zai-stand-16exact', 32, True)}</div>
        <div>{mark('zai-stand-16exact', 16, True)}</div>
        <div style="background:#fff;border:1px solid var(--line)">{mark('zai-stand-16exact', 16)}</div>
      </div>
    </div>
    <div class="app"><b>视频角标</b>
      <div class="vid">
        <div class="cor">{mark('zai-stand', 22, True)}<b>蜡烛仔</b></div>
        <div class="tl">今天两市成交 1.7 万亿，红绿各半</div>
      </div>
    </div>
  </div>
</section>

<section class="rec">
  <div>
    <h2>建议</h2>
    <p class="big">主标用站桩仔，界面里用招手仔和跨步仔，表情按场景换。</p>
    <p>
      站桩仔正面、对称、没有动作，所以在任何尺寸、任何背景下都成立，它就是身份的锚点。
      招手仔负责“第一次见面”：登录、引导、空状态。跨步仔负责“动起来了”：开始计算、跑完回测。
      四张脸不单独当标志，但可以让整个站点的语气统一——报错时是愁，异动时是惊，跑完时是眨眼。
    </p>
  </div>
  <div class="m">{mark('zai-wave', 190, True)}</div>
</section>

<footer>
  <div>蜡烛仔 AI · 拟人版 · 2026-11-20</div>
  <div>红 {RED} ／ 白 ／ 墨 {INK}</div>
</footer>

</div></body></html>'''

(ROOT / "拟人版.html").write_text(HTML, encoding="utf-8")

for name, h, off in (("总览", 1480, 0), ("动作与表情", 1500, 1400), ("尺寸与应用", 1400, 2750)):
    html = HTML.replace("</head>", f"<style>body{{margin-top:-{off}px}}</style></head>")
    f = prev / f"_{name}.html"
    f.write_text(html, encoding="utf-8")
    subprocess.run(
        [CHROME, "--headless=new", "--disable-gpu", "--hide-scrollbars", "--no-first-run",
         f"--user-data-dir={prev/'prof'}", "--window-size=1400," + str(h),
         f"--screenshot={prev/(name + '.png')}", f.as_uri()],
        check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
print("page2 ok")
