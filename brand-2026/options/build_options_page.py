#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生成 options/方案对比.html：把四个标志方案 + 尺寸测试 + 对比表放一页。"""
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PNG = ROOT / "png"
CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"

RED, GREEN, INK = "#D8392E", "#0F8A5F", "#16171B"
RED_LT, GREEN_LT, PAPER_INK = "#F0524A", "#17A06F", "#F7F6F3"


def svg_inline(name, size, dark=False):
    raw = (ROOT / f"{name}.svg").read_text(encoding="utf-8")
    body = raw.split("\n", 1)[1].rsplit("</svg>", 1)[0]
    if dark:
        body = body.replace(RED, RED_LT).replace(GREEN, GREEN_LT).replace(INK, PAPER_INK)
    return (
        f'<svg viewBox="0 0 64 64" width="{size}" height="{size}" '
        f'style="display:block">{body}</svg>'
    )


OPTIONS = [
    dict(
        key="a-bars", no="A", title="三连板", en="THREE BARS",
        hook="一眼就是行情：绿柱起，红柱三连升。",
        why=[
            "四根柱子＝站内「连板梯队」模块的直译，散户看一眼就懂，不需要解释。",
            "红绿＝A 股语言，天生自带“涨”的联想；首根绿柱是“曾经的跌”，读完是完整故事。",
            "纯几何块面，缩到 16px 仍是四根柱子，永远不糊。",
        ],
        risk="太像通用柱状图，缺少独占记忆点；偏“行情软件”，对“研究工作台”的气质表达不足。",
        fit="做图标、导航栏、官网角标最稳。",
        keep="推广时几乎不用解释成本，别人截屏转发也不会失真。",
    ),
    dict(
        key="a2-limit", no="A-2", title="封板", en="LIMIT UP",
        hook="一根红柱顶到天花板，旁边两根绿柱。",
        why=[
            "比 A 多讲了一层：那条横线是涨停价，“顶住”是 A 股最熟悉的画面。",
            "有动作、有情绪，比单纯“在涨”更抓人。",
        ],
        risk="横线悬空，小尺寸易被读成“帽子”或“屋檐”；语义偏短线博弈，与“不荐股、不预测”的自我约束有张力。",
        fit="做短视频封面、活动海报的加强版；不建议做正式图标。",
        keep="A 的分支变体，选 A 时可当传播素材用。",
    ),
    dict(
        key="b-candle", no="B", title="蜡烛仔", en="LITTLE K",
        hook="两根 K 线，前面那根有张笑脸。",
        why=[
            "把 K 线直接拟人化：红蜡烛是主角，绿蜡烛站在身后，一眼是 K 线，再看是个小人。",
            "能开口说话：表情包、抖音头像、开屏、空状态插图都能用它，传播力最强。",
            "轮廓是两个胶囊＋影线，缩到 16px 表情会糊、剪影仍在，需另出一版无表情的像素版。",
        ],
        risk="表情会随设备/尺寸变化，正式场合要配“无表情版”；卡通形象需要长期维护，不能只用一次。",
        fit="做站内吉祥物、社媒头像、视频片头、周边。",
        keep="最容易被人主动转发的一个——有脸的东西才有人愿意传。",
    ),
    dict(
        key="c-seal", no="C", title="知微印", en="SEAL",
        hook="红章一方，白文一个「知」字。",
        why=[
            "红印章是中国最古老的“认证符号”，天然等于“可信、盖章确认”，和“口径公开、可回测”的立场同构。",
            "方块＋单字，16px 会缩成一方红点（做 favicon 反而成立），32px 已能认出是枚红章。",
            "做视频角标、水印、报告落款极方便，文化味最足，也最不像“理财号”。",
        ],
        risk="没有行情元素，第一眼不知道是股票站；依赖“知微”这个名字，名字若换则标要重做。",
        fit="做品牌主标、报告落款、视频水印。",
        keep="最耐看、最不容易过时的一个，也是最“文化宣传”的一个。",
    ),
]


def card(o):
    dark = svg_inline(o["key"], 26, dark=True)
    lock = (
        f'<div class="lock"><div class="lock-mark">{svg_inline(o["key"], 40)}</div>'
        f'<div class="lock-txt"><b>知微</b><span>TICKWISE</span></div></div>'
    )
    lock_dark = (
        f'<div class="lock dark"><div class="lock-mark">{dark}</div>'
        f'<div class="lock-txt"><b>知微</b><span>TICKWISE</span></div></div>'
    )
    sizes = "".join(
        f'<div class="sz"><div class="sz-mark">{svg_inline(o["key"], s)}</div>'
        f'<i>{s}</i></div>' for s in (64, 32, 16)
    )
    why = "".join(f"<li>{w}</li>" for w in o["why"])
    return f'''
<section class="opt" id="opt-{o['key']}">
  <div class="opt-head">
    <span class="no">{o['no']}</span>
    <h2>{o['title']}<em>{o['en']}</em></h2>
  </div>
  <p class="hook">{o['hook']}</p>
  <div class="opt-body">
    <div class="stages">
      <div class="stage stage-light">{svg_inline(o['key'], 176)}<i>浅底</i></div>
      <div class="stage stage-dark">{svg_inline(o['key'], 176, dark=True)}<i>深底</i></div>
    </div>
    <div class="opt-text">
      <h3>为什么成立</h3>
      <ul>{why}</ul>
      <div class="pair">
        <div class="pair-col"><b>短板</b><p>{o['risk']}</p></div>
        <div class="pair-col"><b>最适合</b><p>{o['fit']}</p></div>
      </div>
      <div class="keep">传播点：{o['keep']}</div>
    </div>
  </div>
  <div class="lockrow">
    {lock}
    {lock_dark}
    <div class="sizebox">{sizes}</div>
  </div>
</section>'''


HTML = f'''<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<title>知微 · 标志方案 A / B / C ｜ 红绿版</title>
<style>
  :root {{
    --red:{RED}; --green:{GREEN}; --ink:{INK};
    --paper:#FAF9F6; --line:#E4E1DA; --sub:#6B6862; --card:#fff;
  }}
  * {{ box-sizing:border-box; }}
  body {{ margin:0; background:var(--paper); color:var(--ink);
    font-family:-apple-system,"PingFang SC","Helvetica Neue",sans-serif;
    -webkit-font-smoothing:antialiased; }}
  .wrap {{ max-width:1180px; margin:0 auto; padding:0 48px 120px; }}
  .serif {{ font-family:"Songti SC","STSong",serif; }}

  /* ---- hero ---- */
  header {{ padding:84px 0 56px; }}
  .kicker {{ font-size:12px; letter-spacing:.22em; color:var(--sub); text-transform:uppercase; }}
  h1 {{ font-family:"Songti SC","STSong",serif; font-weight:700; font-size:64px;
        line-height:1.12; margin:18px 0 0; letter-spacing:.02em; }}
  h1 em {{ font-style:normal; color:var(--red); }}
  .lede {{ max-width:640px; margin-top:22px; font-size:16px; line-height:1.85; color:#45433F; }}

  /* ---- 换标说明 ---- */
  .note {{ display:flex; gap:28px; padding:34px 0 0; flex-wrap:wrap; }}
  .note-item {{ flex:1 1 300px; }}
  .note-item b {{ display:block; font-size:13px; letter-spacing:.06em; margin-bottom:8px; }}
  .note-item p {{ margin:0; font-size:14px; line-height:1.8; color:#45433F; }}

  /* ---- 配色条 ---- */
  .palette {{ display:flex; gap:14px; margin-top:36px; flex-wrap:wrap; }}
  .sw {{ display:flex; align-items:center; gap:10px; background:#fff; border:1px solid var(--line);
        border-radius:10px; padding:10px 14px; }}
  .sw i {{ width:22px; height:22px; border-radius:6px; display:block; }}
  .sw span {{ font-size:12px; color:var(--sub); }}
  .sw b {{ font-size:12px; font-family:ui-monospace,"SF Mono",monospace; }}

  /* ---- 方案卡 ---- */
  .opt {{ padding:64px 0 0; border-top:1px solid var(--line); }}
  .opt:first-of-type {{ margin-top:8px; }}
  .opt-head {{ display:flex; align-items:baseline; gap:16px; }}
  .no {{ font-family:ui-monospace,"SF Mono",monospace; font-size:13px; color:#fff;
        background:var(--ink); border-radius:6px; padding:3px 8px; letter-spacing:.06em; }}
  h2 {{ font-family:"Songti SC","STSong",serif; font-size:34px; margin:0; font-weight:700; }}
  h2 em {{ font-style:normal; font-size:11px; letter-spacing:.2em; color:#A8A49B;
          margin-left:14px; vertical-align:3px; }}
  .hook {{ font-size:17px; color:#45433F; margin:12px 0 28px; }}
  .opt-body {{ display:grid; grid-template-columns:1fr 1fr; gap:40px; align-items:start; }}
  .stages {{ display:grid; grid-template-columns:1fr 1fr; gap:14px; }}
  .stage {{ border-radius:14px; aspect-ratio:1; display:flex; flex-direction:column;
           align-items:center; justify-content:center; gap:14px; }}
  .stage-light {{ background:#fff; border:1px solid var(--line); }}
  .stage-dark {{ background:#0A0A0B; }}
  .stage i {{ font-style:normal; font-size:10px; letter-spacing:.14em; color:#A8A49B; }}
  .stage-dark i {{ color:#5E5A54; }}
  .opt-text h3 {{ font-size:12px; letter-spacing:.16em; color:var(--sub); margin:0 0 12px; font-weight:600; }}
  ul {{ margin:0; padding-left:18px; }}
  ul li {{ font-size:14.5px; line-height:1.9; color:#33312D; margin-bottom:10px; }}
  .pair {{ display:grid; grid-template-columns:1fr 1fr; gap:18px; margin-top:24px; }}
  .pair-col b {{ font-size:12px; letter-spacing:.1em; color:var(--sub); }}
  .pair-col p {{ margin:6px 0 0; font-size:13.5px; line-height:1.75; color:#45433F; }}
  .keep {{ margin-top:20px; font-size:13.5px; line-height:1.8; color:#33312D;
          border-left:2px solid var(--red); padding-left:12px; }}

  .lockrow {{ display:flex; align-items:center; gap:18px; margin-top:26px; flex-wrap:wrap; }}
  .lock {{ display:flex; align-items:center; gap:12px; background:#fff; border:1px solid var(--line);
          border-radius:12px; padding:14px 22px; }}
  .lock .lock-txt {{ display:flex; flex-direction:column; line-height:1; }}
  .lock .lock-txt b {{ font-family:"Songti SC","STSong",serif; font-size:24px; letter-spacing:.1em;
                      color:var(--ink); }}
  .lock .lock-txt span {{ font-size:8px; letter-spacing:.28em; color:#9C978D; margin-top:7px; }}
  .lock.dark {{ background:#0A0A0B; border-color:#0A0A0B; }}
  .lock.dark .lock-txt b {{ color:{PAPER_INK}; }}
  .lock.dark .lock-txt span {{ color:#6E6A64; }}
  .sizebox {{ display:flex; align-items:center; gap:20px; padding-left:20px; border-left:1px dashed var(--line); }}
  .sz {{ display:flex; flex-direction:column; align-items:center; gap:8px; }}
  .sz-mark {{ height:64px; display:flex; align-items:flex-end; }}
  .sz i {{ font-style:normal; font-size:10px; color:#9C978D; font-family:ui-monospace,monospace; }}

  /* ---- 对比表 ---- */
  .cmp {{ margin-top:96px; border-top:1px solid var(--line); padding-top:56px; }}
  .cmp h2 {{ margin-bottom:6px; }}
  table {{ width:100%; border-collapse:collapse; margin-top:26px; font-size:13.5px; }}
  th, td {{ text-align:left; padding:14px 16px; border-bottom:1px solid var(--line); vertical-align:top; }}
  th {{ font-size:11px; letter-spacing:.12em; color:var(--sub); font-weight:600;
       background:#fff; border-top:1px solid var(--line); }}
  td:first-child {{ font-family:"Songti SC",serif; font-size:16px; white-space:nowrap; }}
  .dot {{ display:inline-block; width:7px; height:7px; border-radius:50%; margin-right:6px; }}

  /* ---- 推荐 ---- */
  .rec {{ margin-top:88px; background:#0A0A0B; color:{PAPER_INK}; border-radius:18px;
         padding:52px 56px; display:grid; grid-template-columns:1.15fr 1fr; gap:48px; }}
  .rec h2 {{ color:{PAPER_INK}; }}
  .rec p {{ font-size:14.5px; line-height:1.9; color:#B9B5AC; }}
  .rec .big {{ font-family:"Songti SC",serif; font-size:26px; line-height:1.5; color:#fff; margin:0 0 18px; }}
  .rec .m {{ display:flex; align-items:center; justify-content:center; }}

  footer {{ margin-top:72px; border-top:1px solid var(--line); padding-top:24px;
           display:flex; justify-content:space-between; font-size:11.5px; color:#9C978D;
           letter-spacing:.06em; }}
</style></head>
<body><div class="wrap">

<header>
  <div class="kicker">知微 TICKWISE · 标志方案 · 2026.11 · 第 2 版</div>
  <h1>把行情画成<em>一个形象</em></h1>
  <div class="lede">
    上一版是紫色阶梯，抽象、好看，但没人一眼看懂它是干什么的。这一版换回 A 股自己的语言：
    红与绿。三个方向，从最直白的柱状，到能说话的小人，再到一枚中国印章。
  </div>
  <div class="note">
    <div class="note-item"><b>为什么是红绿</b><p>红涨绿跌是 A 股读者不用学习的母语。标志用红绿，等于把“我懂你在看什么”写在脸上。</p></div>
    <div class="note-item"><b>为什么不直接用界面色</b><p>界面里的红绿（#F04438 / #12B76A）是功能色，每天都在跳动。品牌红绿各沉一档，才不会被读成实时的涨跌暗示。</p></div>
    <div class="note-item"><b>底线没变</b><p>红绿表达的是“市场”，不是“买点”。三个方案都不出现箭头、目标价、收益曲线。</p></div>
  </div>
  <div class="palette">
    <div class="sw"><i style="background:{RED}"></i><b>{RED}</b><span>品牌红 · 主色</span></div>
    <div class="sw"><i style="background:{GREEN}"></i><b>{GREEN}</b><span>品牌绿 · 辅色</span></div>
    <div class="sw"><i style="background:{INK}"></i><b>{INK}</b><span>墨 · 文字与线条</span></div>
    <div class="sw"><i style="background:{RED_LT}"></i><b>{RED_LT}</b><span>暗底红</span></div>
    <div class="sw"><i style="background:{GREEN_LT}"></i><b>{GREEN_LT}</b><span>暗底绿</span></div>
  </div>
</header>

{''.join(card(o) for o in OPTIONS)}

<section class="cmp">
  <h2>一句话对比</h2>
  <p class="hook" style="margin-bottom:0">如果只看一个指标：谁会替你传播。</p>
  <table>
    <thead><tr><th>方案</th><th>一眼看懂</th><th>16px 存活</th><th>可拟人/可延展</th><th>气质</th><th>最大风险</th></tr></thead>
    <tbody>
      <tr><td>A · 三连板</td><td>它是行情</td><td><span class="dot" style="background:{GREEN}"></span>好 · 四柱可对齐像素</td><td>弱</td><td>直白、工具感</td><td>像通用柱状图</td></tr>
      <tr><td>A-2 · 封板</td><td>它在涨停</td><td><span class="dot" style="background:#E0A800"></span>中</td><td>中</td><td>热血、短线</td><td>横线易糊，偏博弈</td></tr>
      <tr><td>B · 蜡烛仔</td><td>它是 K 线，还带表情</td><td><span class="dot" style="background:#E0A800"></span>中 · 表情先糊，剪影还在</td><td><span class="dot" style="background:{GREEN}"></span>强</td><td>亲切、年轻</td><td>需要维护形象</td></tr>
      <tr><td>C · 知微印</td><td>它是中国的、可信的</td><td><span class="dot" style="background:{GREEN}"></span>最好 · 16px 缩成一个红点</td><td>中</td><td>沉稳、文化</td><td>没有行情信息</td></tr>
    </tbody>
  </table>
</section>

<section class="rec">
  <div>
    <h2 style="font-size:30px;margin-bottom:22px">我的建议</h2>
    <p class="big">主标用 C，吉祥物用 B，图标用 A。</p>
    <p>
      一套品牌可以只有一个主标，但可以有多个“角色”。印章管“可信”，是你报告落款、视频水印、官网页脚的那一枚；
      蜡烛仔管“亲切”，是头像、表情包、空状态、片头的那一个；三连板管“清楚”，是 16px 图标里最不会糊的那一个。
      三者共用同一套红绿，看起来就是一家人。
    </p>
  </div>
  <div class="m">{svg_inline('c-seal', 180, dark=True)}</div>
</section>

<footer>
  <div>知微 TICKWISE · 标志方案第 2 版 · 2026-11-20</div>
  <div>红 {RED} ／ 绿 {GREEN} ／ 墨 {INK}</div>
</footer>

</div></body></html>
'''

if __name__ == "__main__":
    out = ROOT / "方案对比.html"
    out.write_text(HTML, encoding="utf-8")

    print("html + preview ok")
