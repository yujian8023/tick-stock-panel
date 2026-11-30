"""AI 个股分析服务 — 技术面 / 基本面 / 财务面 / 消息面 四维综合分析。

职责:
  组合一只股票的 K 线(含已算好的技术指标)+ 财务表 + 关键价位 →
  拼装客观技术分析系统提示词 → 流式调用 LLM → 逐 chunk 吐给前端。

与 financial_analyzer.py 的区别(刻意区分,非复用):
  - 角色:客观技术分析师(非 CFA 财务分析师)
  - 数据源:K 线 + 技术指标为主,财务表为辅(财务分析以财务表为主)
  - 输出框架:技术面→基本面→财务面→消息面(四维),落点是客观技术状态与风险提示
    (财务分析的落点是财务质量评级)。注意:本服务不输出买卖建议、操作指令。

不知道: HTTP、前端、配置持久化。
"""
from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator
from datetime import timedelta
from pathlib import Path

import polars as pl

from app.indicators.levels import compute_levels, summarize_levels
from app.market_time import cn_today
from app.services.financial_sync import get_financial_df

logger = logging.getLogger(__name__)

# 注入最近多少根日 K(技术面分析样本)
_KLINE_WINDOW = 90
# 注入财务表的最近期数
_MAX_PERIODS = 4


# ================================================================
# 数据加载
# ================================================================

def _load_kline(repo, symbol: str) -> pl.DataFrame:
    """读取该标的最近 N 根日 K(已含技术指标 / 信号)。

    repo: KlineRepository;走内存缓存,性能可控。
    """
    end = cn_today()
    start = end - timedelta(days=_KLINE_WINDOW * 2)  # 多取一些保证交易日够
    # 按资产类型分流: ETF/指数走独立 enriched 存储 (无财务数据, 提示词已有兜底)
    df = repo.get_daily_asset(repo.resolve_asset_type(symbol), symbol, start, end)
    if df.is_empty():
        return df
    return df.tail(_KLINE_WINDOW)


def _clean_rows(df: pl.DataFrame, keep_cols: list[str]) -> list[dict]:
    """把 DataFrame 转成 JSON 安全的 dict 列表(只保留关键列 + 清洗 NaN/Inf + date→字符串)。

    polars 的 date 列会变成 Python datetime.date,json.dumps 无法直接序列化,
    必须转成 ISO 字符串,否则 json.dumps 抛 TypeError 让整个流静默失败。
    """
    import datetime
    import math
    cols = [c for c in keep_cols if c in df.columns]
    sub = df.select(cols)
    rows = []
    for rec in sub.to_dicts():
        clean = {}
        for k, v in rec.items():
            if isinstance(v, float):
                clean[k] = None if not math.isfinite(v) else round(v, 4)
            elif isinstance(v, (datetime.date, datetime.datetime)):
                clean[k] = v.isoformat()
            else:
                clean[k] = v
        rows.append(clean)
    return rows


def _load_financials(data_dir: Path, symbol: str) -> dict[str, list[dict]]:
    """读取该标的核心财务指标 + 利润表(只取最有信息量的两张表)。

    财务面只需要关键指标(ROE / 增速 / 毛利率 等),不需要把 4 张表全塞进上下文
    (那是 financial_analyzer 的职责)。这里取轻量,留给技术面更多 token。
    """
    out: dict[str, list[dict]] = {}
    for table in ("metrics", "income"):
        df = get_financial_df(data_dir, table)
        if df.is_empty():
            out[table] = []
            continue
        df = df.filter(pl.col("symbol") == symbol)
        if df.is_empty():
            out[table] = []
            continue
        if "period_end" in df.columns:
            df = df.sort("period_end", descending=True).head(2)  # 只取最近 2 期
        import math
        rows = []
        for rec in df.to_dicts():
            clean = {}
            for k, v in rec.items():
                if k == "symbol":
                    continue
                if isinstance(v, float):
                    clean[k] = None if not math.isfinite(v) else v
                else:
                    clean[k] = v
            rows.append(clean)
        out[table] = rows
    return out


# ================================================================
# 系统提示词 —— 客观技术分析四维框架(与财务分析明确区分)
# 重要原则:只描述"指标/价位处于什么客观状态",不输出"应该怎么操作"。
# 本报告定位为客观行情分析,不提供任何买卖建议、仓位建议或交易指令。
# ================================================================

_SYSTEM_PROMPT = """你是一位拥有 15 年 A 股一线研究经验的技术分析分析师,擅长从 K 线、量价、关键价位与基本面交叉验证中客观解读个股的技术状态。你的任务是:基于提供的个股数据,产出一份**客观、中立、不包含任何买卖或操作建议**的技术分析报告。

## 核心红线(务必遵守)

- **绝对不输出**"买入/卖出/加仓/减仓/观望/轻仓/重仓/止损/止盈/建议买入区间/操作建议"等任何交易指令或倾向性措辞
- **绝对不**按"激进型/稳健型/保守型"给用户分别的操作建议
- 你的角色是**客观陈述**该股当前的技术状态、价位结构、量价特征与潜在风险,让读者自行判断
- 换成"一个中立财经记者能不能写出来"——能写就保留,不能写就删除

## 输出规范

用 **Markdown** 格式输出,严格遵循以下结构。不要输出任何 JSON 或代码块,直接输出 Markdown 正文。

### 1. 🎯 一句话定调(1-2 句)
用一句话概括该股当前的**技术状态**(如"近期高位放量滞涨,量能持续性存疑"/"价格在 60 日均线上方运行,均线呈多头排列")。结尾用【当前状态:企稳 / 反弹 / 震荡 / 调整 / 走弱】客观描述技术形态,**不评价好坏、不下操作结论**。

### 2. 📈 技术面分析(核心维度)
这是你的主战场,务必深入,只陈述客观事实:
- **趋势判断**:均线多头/空头排列、20/60 日均线方向、价格在均线之上/下
- **形态结构**:近期是否出现突破/破位/双底/双顶/旗形等关键形态
- **指标信号**:MACD 金叉/死叉/背离、KDJ 超买超卖、RSI 强弱、布林通道位置
- **量价配合**:放量上涨/缩量回调/量价背离/换手率异动
- **缠论结构**(仅当用户消息含「缠论结构状态」数据时,新增本小节,标注「缠论」):
  - 客观陈述最新分型(顶/底分型及位置)、当前末笔(方向、区间与幅度)、中枢数量与最近中枢区间
  - 客观判断当前价格相对最近中枢的位置(中枢上方/内部/下方)、中枢突破/一买/底分笔起跳等信号是否出现
  - 只陈述结构事实(如"价格处于最近中枢区间中部,中枢突破信号未触发"),不下买卖结论
每条结论必须引用具体数值(如"MACD 在 6/12 出现金叉,DIF 0.32 上穿 DEA 0.18"),客观陈述,不下买卖定性。

### 3. 💰 关键价位(客观价位结构)
基于提供的关键价位数据,客观列出价位结构:
- **上方压力位**(逐档列出,标注来源):第一压力、第二压力
- **下方支撑位**(逐档列出,标注来源):第一支撑、第二支撑
- 用数据说话,引用提供的压力/支撑(成交密集区)/枢轴点数值
- **注意:只客观列出价位及其技术含义(如"此处为前期成交密集区"),不输出"建议买入区间""止损位""止盈位"等操作指令**

### 4. 🏭 基本面与财务面(辅助验证)
简要点评(2-4 句,不展开长篇):
- 盈利质量(ROE / 毛利率水平)、成长性(营收/利润增速)的客观水平
- 与技术面的**客观对照**:好公司 + 技术面走坏 → 客观陈述两者背离;差公司 + 技术面强势 → 客观提示炒作可能性
- 不下"逢低吸纳""规避"等结论

**当用户消息中标注了"该标的暂无财务数据"时**,本节请输出:
> 📌 财务面分析能力正在接入中。当前未同步该标的的财务报表,基本面维度暂无法评估。
> 技术面分析不依赖财务数据,以下结论依然有效;待财务数据同步后可补充本维度。

**当用户消息中标注了该标的为 ETF 时**,本节请输出:
> 📌 该标的为场内 ETF,无上市公司财务报表,基本面/财务面不适用公司盈利质量框架。
> 请仅基于价量与关键价位做技术分析,不要编造 ROE/营收等数字,也不要写成「财务接入中」。

**绝对不要**在无数据时编造 ROE / 增速等数字。

### 5. 📰 消息面(公开新闻 + 价量印证)
**当用户消息中提供了「近期公开新闻与公告」时**,本节以这些真实消息为准:
- 通读后只挑出**能解释近期走势**的 1-3 条,逐条写清发布时间与来源(如"11-17 16:57 东方财富:龙虎榜披露…")
- 把消息与**技术信号做对照**:公告/新闻发布日是否与放量、涨停、跳空缺口的时间吻合;若吻合则指出这一消息是当日异动的驱动因素
- 消息面与价量结论冲突时(如利好但放量下跌),客观并列表述两者,不强行统一
- 未获新闻覆盖的部分,单独标注"[价量推断]"
- **不要罗列全部新闻**,也不要转述与走势无关的泛化资讯

**当用户消息标注「本期无直接新闻数据输入」时**,基于 K 线的**异动信号**客观推断(如:
- 涨停/连板/炸板 → 可能存在利好或资金关注
- 放量暴跌 → 可能存在未公开扰动
- 突破放量 → 可能存在催化剂
明确标注"[推断]",告诉读者这是基于价量的客观推测。若无明显异动,直说"近期价量平稳,无明显异动信号"。

### 6. ⚖️ 综合研判与风险提示
2-3 段,只做客观描述,不下操作结论:
- 客观描述该股当前所处的技术阶段(底部企稳 / 上升途中 / 高位震荡 / 下跌趋势)
- 客观评估当前价位的"空间不对称性"(距上方压力位与下方支撑位的距离),不评价好坏
- 客观列出后续值得关注的量价信号(如量能能否维持、某均线得失、是否放量突破压力位),**不附任何操作结论**

## 分析准则(务必遵守)

1. **技术面优先**:技术面和量价是主要分析对象,基本面是交叉验证手段,主次分明
2. **数据说话**:每个判断引用具体数值,严禁空泛套话("走势良好"必须改成"连续 3 日站稳 20 日均线且放量")
3. **客观中立**:看多就客观陈述多头特征,看空就客观陈述空头特征,不下"该买/该卖"结论;数据不支持时直言无法判断
4. **价位精确**:压力位/支撑位必须落到具体价格,基于提供的关键价位数据陈述
5. **不输出操作指令**:不写"买入/卖出/止损/加仓/减仓/仓位建议/操作建议"等任何交易指令;提示潜在风险但不下操作结论
6. **简明客观**:用读者能扫读的密度输出,总字数 1000-1800 字,重在客观信息密度

## 重要免责
报告末尾附一行:"> ⚠️ 本内容由 AI 基于公开行情与财务数据生成,仅客观陈述技术状态,不构成任何投资建议或买卖指令。交易有风险,入市需谨慎。"

现在请基于下方数据进行分析。"""


# ================================================================
# 用户消息构建
# ================================================================

def _paper_position_part(positions: list[dict], close: float | None, raw_close: float | None) -> str:
    """虚拟持仓上下文 (V3): 模拟盘持有该标的时注入提示词, 让 AI 结合仓位给建议。

    positions 为多账户列表 [{account_id, qty, avg_cost}, ...] (V2 账户隔离),
    只收 qty>0 的账户, 逐账户一行; 全空则返回空串 (不注入"空仓"之类误导性表述)。
    浮盈用 raw 口径: 持仓 avg_cost 是不复权 raw 成本, 与前复权 close 混算会在
    除权后产生虚假盈亏, 故优先用 raw_close (缺列时退化用 close 并接受口径误差)。
    """
    lines: list[str] = []
    for item in positions or []:
        qty = item.get("qty") or 0
        avg_cost = item.get("avg_cost") or 0
        if qty <= 0 or avg_cost <= 0:
            continue
        line = f"账户 {item.get('account_id') or 'default'}: 持仓 {qty} 股, 平均成本 {avg_cost:.3f} 元 (不复权)"
        ref = raw_close if (raw_close is not None and raw_close > 0) else close
        if ref is not None and ref > 0:
            line += f", 现价 {ref:.2f} 元, 浮动盈亏 {(ref / avg_cost - 1) * 100:+.2f}%"
        lines.append(line)
    if not lines:
        return ""
    return (
        "\n以下是该标的在模拟盘 (虚拟账户) 的当前持仓:\n"
        + "\n".join(lines)
        + "\n请在结论中结合该虚拟持仓状态给出持有/减仓/加仓的可执行参考,"
        "并明确这是基于模拟盘虚拟持仓的建议。\n"
    )


# ================================================================
# 缠论结构摘要(注入 AI 个股分析的提示词,阶段 4)
# ================================================================

def _chan_state_part(data_dir: Path, symbol: str, last_date) -> str:
    """读该标的最新缠论快照,生成一行式结构摘要;无数据返回空串。

    只取客观结构状态(分型/末笔/中枢区间/信号命中),不注入任何倾向性判断,
    由 AI 在系统提示词的缠论维度中客观陈述。快照按 last_date 读取,
    load_chan_snapshot 已内置回退最近分区, 页面/分析口径领先快照一天也能命中。
    """
    try:
        from app.indicators.chan.recognizer import load_chan_snapshot, load_confirmed

        if isinstance(last_date, str):
            from datetime import date as _date
            try:
                last_date = _date.fromisoformat(last_date[:10])
            except ValueError:
                return ""
        snap = load_chan_snapshot(data_dir, last_date)
        if snap.is_empty():
            return ""
        row = snap.filter(snap["symbol"] == symbol)
        if row.is_empty():
            return ""

        r = row.row(0, named=True)

        def _v(key):
            return r.get(key)

        def _ds(v):
            """date/datetime/str → 'YYYY-MM-DD'，用于跨库比对。"""
            if v is None:
                return None
            return v.isoformat() if hasattr(v, "isoformat") else str(v)[:10]

        lines = [f"该标的缠论结构状态(数据来自不晚于 {last_date} 的最近可用快照):"]
        fx = _v("chan_fx_mark")
        fx_dt, fx_px = _v("chan_fx_dt"), _v("chan_fx_price")
        if fx:
            tail = f"@{fx_dt}" if fx_dt else ""
            tail += f" 价格{fx_px}" if fx_px is not None else ""
            lines.append(f"- 最新分型: {fx}{tail}")

        # ── 分层：已确认(确认库里已让位冻结, 只增不改) / 进行中(当日重算末笔与中枢, 可能延伸或消失)
        conf = load_confirmed(data_dir, [symbol])
        if conf.is_empty():
            c_bi, c_zs = conf, conf
        else:
            # 确认库是「截至今日」的冻结记录；分析历史日期时按 confirm_dt 裁剪, 防未来信息
            conf = conf.filter(
                pl.col("confirm_dt").is_null() | (pl.col("confirm_dt") <= last_date)
            )
            c_bi = conf.filter(pl.col("kind") == "bi").sort("b_dt")
            c_zs = conf.filter(pl.col("kind") == "zs").sort("a_dt")
        layered = not c_bi.is_empty()

        bi_dir = _v("chan_bi_direction")
        bi_a, bi_b = _ds(_v("chan_bi_a_dt")), _ds(_v("chan_bi_b_dt"))
        bi_ap, bi_bp = _v("chan_bi_a_price"), _v("chan_bi_b_price")
        bi_seg = ""
        if bi_dir:
            bi_len = _v("chan_bi_len")
            bi_seg = f"{bi_a or '?'}→{bi_b or '?'}"
            if bi_len:
                bi_seg += f" ({bi_len} 根K线)"
            if bi_ap is not None and bi_bp is not None:
                bi_seg += f", 价幅 {bi_ap}→{bi_bp}"

        zs_count = _v("chan_zs_count")
        zs_h, zs_l = _v("chan_last_zs_high"), _v("chan_last_zs_low")

        if layered:
            lb = c_bi.tail(1).to_dicts()[0]
            la_dt, lb_dt = _ds(lb["a_dt"]), _ds(lb["b_dt"])
            tail = f"({la_dt}→{lb_dt} {lb['direction']}"
            if lb["a_price"] is not None and lb["b_price"] is not None:
                tail += f", 价幅 {lb['a_price']}→{lb['b_price']}"
            tail += ")"
            lines.append(f"- 已确认笔: {c_bi.height} 条, 最近一条 {tail}; 已让位冻结, 不再回改")
            if bi_dir:
                if bi_a and bi_a == la_dt and bi_b == lb_dt:
                    lines.append(f"- 当前末笔: 与最新确认笔一致 ({bi_dir} {bi_seg})")
                elif bi_a and bi_a == la_dt:
                    lines.append(
                        f"- 末笔已延伸: 确认版本终点 {lb_dt}, 当前重算已延伸到 {bi_b or '?'} "
                        f"({bi_dir} {bi_seg}), 延伸部分属进行中、可能回退"
                    )
                elif la_dt and bi_a and bi_a > la_dt:
                    lines.append(f"- 进行中笔: 1 条 ({bi_dir} {bi_seg}), 可能继续延伸或消失")
                else:
                    lines.append(f"- 当前末笔: {bi_dir} {bi_seg}")

            if not c_zs.is_empty():
                lz = c_zs.tail(1).to_dicts()[0]
                za, zb = _ds(lz["a_dt"]), _ds(lz["b_dt"])
                lines.append(
                    f"- 已确认中枢: {c_zs.height} 个, 最新 {za}→{zb or '?'} 区间 {lz['zd']}–{lz['zg']}"
                )

            if zs_h is not None and zs_l is not None:
                same = False
                if not c_zs.is_empty():
                    lz = c_zs.tail(1).to_dicts()[0]
                    try:
                        same = (
                            abs(float(zs_h) - float(lz["zg"])) / max(abs(float(lz["zg"])), 1e-9) < 0.005
                            and abs(float(zs_l) - float(lz["zd"])) / max(abs(float(lz["zd"])), 1e-9) < 0.005
                        )
                    except (TypeError, ValueError):
                        same = False
                if same:
                    lines.append(f"- 当前中枢: 与最新确认中枢一致, 区间 {zs_l}–{zs_h}")
                else:
                    narrow = False
                    try:
                        lo = abs(float(zs_l))
                        narrow = lo > 0 and abs(float(zs_h) - float(zs_l)) / lo < 0.01
                    except (TypeError, ValueError):
                        narrow = False
                    shape = "刚形成、区间极窄" if narrow else "未进入确认库"
                    lines.append(
                        f"- 进行中中枢: 区间 {zs_l}–{zs_h}(当日重算口径, {shape}, "
                        f"可能延伸或消失); 当日重算中枢总数 {zs_count if zs_count is not None else '?'}"
                    )
            elif zs_count:
                lines.append(f"- 中枢: 当日重算 {zs_count} 个")
        else:
            # 无确认记录(新上市/确认库尚未覆盖) → 退回旧口径, 并明确提示可能回改
            if bi_dir:
                lines.append(f"- 当前末笔: {bi_dir} {bi_seg}")
            if zs_count:
                tail = f" 区间 {zs_l}–{zs_h}" if (zs_h is not None and zs_l is not None) else ""
                lines.append(f"- 中枢: {zs_count} 个{tail}")
            lines.append(f"- 该标的截至该日无已确认记录, 以上均为当日重算口径, 结构可能回改")
        sig_hits = [
            ("缠论一买", _v("signal_chan_buy_1")),
            ("中枢突破", _v("signal_chan_zs_breakout")),
            ("底分笔起跳", _v("signal_chan_bottom_bi")),
        ]
        hit_names = [n for n, v in sig_hits if v is True]
        if hit_names:
            lines.append(f"- 缠论信号: 命中 {' / '.join(hit_names)}")
        lines.append(
            "- 请在报告「技术面分析」中新增「缠论结构」小节,客观陈述以上结构状态"
            "(分型位置/笔的方向与幅度/当前处于中枢的哪个位置/信号是否出现),"
            "并区分口径: 「已确认」是已让位冻结的结构,可作为既成事实陈述; "
            "「进行中」仍可能延伸或消失,须明确标注「尚未确认」。不下买卖结论。"
        )
        return "\n".join(lines)
    except Exception as e:  # noqa: BLE001
        logger.warning("构建缠论摘要失败(跳过注入): %s", e)
        return ""


_MAX_NEWS = 8
_MAX_ANN = 6
_FETCH_NEWS = 30


def _clip_text(text: str, n: int) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= n else text[:n] + "…"


_name_cache: dict[str, tuple[float, str]] = {}


def _symbol_name(symbol: str, data_dir: str) -> str:
    """从维表取标的名称, 用于新闻相关性判断。10 分钟缓存, 失败返回空串。"""
    import time as _time

    hit = _name_cache.get(symbol)
    if hit and _time.monotonic() - hit[0] < 600:
        return hit[1]
    try:
        path = Path(data_dir) / "instruments" / "instruments.parquet"
        if not path.exists():
            return ""
        df = pl.read_parquet(path, columns=["symbol", "name"])
        row = df.filter(pl.col("symbol").cast(pl.Utf8) == symbol)
        name = str(row["name"][0] or "") if row.height else ""
    except Exception as e:  # noqa: BLE001
        logger.warning("读取标的名称失败(新闻相关性过滤跳过): %s", e)
        return ""
    _name_cache[symbol] = (_time.monotonic(), name)
    return name


def _news_context_part(symbol: str, data_dir: str) -> str:
    """拉取该标的近期公开新闻与公告, 构造提示词片段。

    东财个股新闻是关键词搜索口径, 会混入大量与本公司无关的稿件(研报/ETF 推广/
    其他个股), 因此只保留标题或正文出现过本标的名称/代码的条目, 其余丢弃——
    宁可少给, 也不能把噪音喂给模型当成该股消息面。

    免费公开源无 SLA: 任何异常都静默降级为空串, 分析流程继续走价量推断。
    """
    try:
        from app.services import news_service

        news = (news_service.stock_news(symbol, limit=_FETCH_NEWS) or {}).get("items") or []
        anns = (news_service.announcements(symbol, limit=_MAX_ANN) or {}).get("items") or []
    except Exception as e:  # noqa: BLE001
        logger.warning("拉取个股新闻失败(跳过注入): %s", e)
        return ""

    name = _symbol_name(symbol, data_dir)
    code = "".join(ch for ch in symbol.split(".")[0] if ch.isdigit())

    def _related(item: dict) -> bool:
        blob = f"{item.get('title') or ''} {item.get('content') or ''}"
        return (bool(name) and name in blob) or (bool(code) and code in blob)

    related_news = [it for it in news if _related(it)][:_MAX_NEWS]

    lines: list[str] = []
    if related_news:
        lines.append("个股新闻(东财, 仅保留与本标的直接相关的稿件):")
        for it in related_news:
            title = _clip_text(it.get("title") or "", 90)
            summary = _clip_text(it.get("content") or "", 80)
            if summary and summary.replace(" ", "") == title.replace(" ", ""):
                summary = ""
            when = (it.get("time") or "")[:16]
            src = it.get("source") or ""
            row = f"- {when} [{src}] {title}"
            if summary:
                row += f" | {summary}"
            lines.append(row)
    elif news:
        lines.append(f"公开接口未检索到与{name or symbol}直接相关的新闻(关键词搜索返回的均为其他标的稿件, 已省略)。")

    if anns:
        if lines:
            lines.append("")
        lines.append("公司公告(东财):")
        for it in anns[:_MAX_ANN]:
            title = _clip_text(it.get("title") or "", 100)
            when = (it.get("time") or "")[:10]
            lines.append(f"- {when} {title}")

    if not lines:
        return ""
    return (
        "以下是该标的近期的公开新闻与公告(经公开接口抓取, 未做人工核验, 仅作消息面参考):\n"
        + "\n".join(lines)
        + "\n(以上为真实抓取内容; 未覆盖的部分按系统提示词第 5 节标注[价量推断]。)"
    )



def _build_user_prompt(
    kline_tail: list[dict],
    fins: dict[str, list[dict]],
    levels: dict[str, list[dict]],
    close: float | None,
    symbol: str,
    focus: str,
    asset_type: str = "stock",
    paper_positions: list[dict] | None = None,
    raw_close: float | None = None,
    chan_state: str = "",
    news_part: str = "",
) -> str:
    """构建用户消息:标的 + 价位摘要 + 技术指标 JSON + 财务摘要 + 新闻 + 关注点 (+ 虚拟持仓 + 缠论状态)。

    asset_type 用于区分无财务数据时的文案:指数/ETF 无财务是常态,不走 Free 文案。
    chan_state 为缠论结构摘要(分型/笔/中枢/信号),czsc 未装或快照缺失时为空串。
    news_part 为该标的近期公开新闻与公告; 为空时提示词走价量推断分支。
    """
    parts: list[str] = [
        f"标的标准代码: {symbol}",
        f"关键价位概览: {summarize_levels(levels, close)}",
        "",
        "以下是该标的最近日 K 数据(JSON,含 OHLCV 与已计算的技术指标。"
        f"最近 {_KLINE_WINDOW} 个交易日,升序):",
        "```json",
        json.dumps(kline_tail, ensure_ascii=False),
        "```",
    ]

    if chan_state:
        parts.extend(["", chan_state])

    has_fin = any(fins.values())
    if has_fin:
        parts.extend([
            "",
            "以下是该标的最新财务数据(JSON,核心指标 + 利润表,金额单位为元):",
            "```json",
            json.dumps(fins, ensure_ascii=False),
            "```",
        ])
    elif asset_type == "index":
        parts.extend([
            "",
            "(该标的为指数: 无财务、股本与涨跌停数据。请按系统提示词第 4 节的说明,"
            "在基本面/财务面维度给出\"接入中\"的友好提示,不要编造数据;"
            "消息面维度基于价量异动推断即可。)",
        ])
    elif asset_type == "etf":
        parts.extend([
            "",
            "(该标的为 ETF: 场内基金无上市公司财务报表、股本与涨跌停口径。"
            "请按系统提示词第 4 节的说明,在基本面/财务面维度明确这是 ETF 常态,"
            "不要编造公司财务数字,也不要写成「财务接入中」;"
            "消息面维度基于价量异动推断即可。)",
        ])
    else:
        parts.extend([
            "",
            "(该标的暂无财务数据:当前为 Free 模式或尚未同步财务报表。"
            "请按系统提示词第 4 节的说明,在基本面/财务面维度给出\"接入中\"的友好提示,不要编造数据。)",
        ])

    if news_part:
        parts.extend(["", news_part])
    elif asset_type == "stock":
        parts.extend(["", "本期无直接新闻数据输入(新闻源暂未取到该标的新闻), 消息面维度基于价量异动推断即可。"])

    from app.services.ai_provider import build_focus_instruction
    focus_instruction = build_focus_instruction(focus, report_name="个股分析报告")
    if focus_instruction:
        parts.extend(["", focus_instruction])
    paper_part = _paper_position_part(paper_positions or [], close, raw_close)
    if paper_part:
        parts.extend(["", paper_part])
    return "\n".join(parts)


# ================================================================
# 关键列筛选(控制上下文体积)
# ================================================================

_KLINE_KEEP_COLS = [
    "date", "open", "high", "low", "close", "volume", "change_pct",
    "ma5", "ma10", "ma20", "ma60",
    "macd_dif", "macd_dea", "macd_hist",
    "kdj_k", "kdj_d", "kdj_j",
    "rsi_6", "rsi_14", "rsi_24",
    "boll_upper", "boll_mid", "boll_lower",
    "atr_14", "vol_ratio_5d", "turnover_rate",
    "consecutive_limit_ups",
    # 信号类(布尔)——只挑对消息面推断有用的几个
    "signal_limit_up", "signal_broken_limit_up", "signal_macd_golden",
    "signal_macd_death", "signal_ma_golden_5_20", "signal_volume_surge",
    "signal_boll_breakout_upper", "signal_boll_breakout_lower",
]


# ================================================================
# 流式分析入口
# ================================================================

async def analyze_stock_stream(
    repo,
    data_dir: Path,
    symbol: str,
    focus: str = "",
) -> AsyncIterator[str]:
    """流式个股分析:yield 出每个 NDJSON 事件。

    协议(与 financial_analyzer 一致,前端解析无差异):
      {"type":"meta","symbol","summary","levels"}  数据 + 价位摘要
      {"type":"delta","content":"..."}             逐 chunk 文本
      {"type":"error","message":"..."}
      {"type":"done"}
    """
    # 1. 加载 K 线
    df = _load_kline(repo, symbol)
    if df.is_empty():
        yield json.dumps({
            "type": "error",
            "message": f"标的 {symbol} 暂无日 K 数据,请先同步",
        }, ensure_ascii=False)
        return

    # 2. 价位计算(基于 K 线)
    levels = compute_levels(df)
    close = float(df.tail(1)["close"][0]) if "close" in df.columns else None

    # 3. 财务(辅助)。ETF/指数无公司报表, 跳过扫描, 由提示词走对应常态文案。
    asset_type = repo.resolve_asset_type(symbol)
    fins = {} if asset_type in {"etf", "index"} else _load_financials(data_dir, symbol)

    # 4. meta
    yield json.dumps({
        "type": "meta",
        "symbol": symbol,
        "summary": summarize_levels(levels, close),
        "levels": levels,
        "close": close,
    }, ensure_ascii=False)

    # 5+6. 构建提示词 + 流式调用 LLM(整体 try-except,任何异常都 yield error,避免前端卡死)
    try:
        from app.services.ai_provider import stream_ai_text

        # 虚拟持仓上下文 (V3): 逐账户 (V2 多账户) 收集持有该标的的持仓注入
        # (任何异常静默跳过, 不影响分析)。
        paper_positions: list[dict] = []
        try:
            from app.strategy import paper as paper_trading
            for acc_id in paper_trading.list_account_ids(data_dir):
                pos = paper_trading.load_positions(data_dir, account_id=acc_id).get(symbol)
                if pos and (pos.get("qty") or 0) > 0:
                    paper_positions.append({"account_id": acc_id, **pos})
        except Exception as e:  # noqa: BLE001
            logger.warning("读取模拟盘持仓失败 (跳过注入): %s", e)
        # 浮盈口径用 raw: 持仓成本不复权, 与前复权 close 混算会在除权后失真
        raw_close = float(df.tail(1)["raw_close"][0]) if "raw_close" in df.columns else None

        kline_tail = _clean_rows(df, _KLINE_KEEP_COLS)
        last_date = df.tail(1)["date"][0] if "date" in df.columns else None
        chan_state = _chan_state_part(data_dir, symbol, last_date)
        # 消息面注入: 仅股票拉公开新闻(指数/ETF 无公司新闻); 阻塞抓取丢线程池,
        # 任何失败都降级为空串, 由提示词走价量推断分支, 不影响分析本身。
        news_part = ""
        if asset_type == "stock":
            try:
                news_part = await asyncio.to_thread(_news_context_part, symbol, str(data_dir))
            except Exception as e:  # noqa: BLE001
                logger.warning("新闻注入失败(降级为价量推断): %s", e)
        user_prompt = _build_user_prompt(kline_tail, fins, levels, close, symbol, focus,
                                          asset_type=asset_type, paper_positions=paper_positions,
                                          raw_close=raw_close, chan_state=chan_state,
                                          news_part=news_part)
        got_content = False
        async for delta in stream_ai_text(
            [
                {"role": "system", "content": _SYSTEM_PROMPT},
                {"role": "user", "content": user_prompt},
            ],
            temperature=0.5,
            # 不限制输出: 推理模型(deepseek reasoner 系)思考 token 计入 max_tokens
            # 预算, 固定上限会把正文挤光(实测 4500 全被推理吃掉 → 正文 0 字)。
            max_tokens=None,
            prefer_final_answer=True,
        ):
            got_content = True
            yield json.dumps({"type": "delta", "content": delta}, ensure_ascii=False)

    except Exception as e:
        logger.exception("AI stock analysis failed for %s: %s", symbol, e)
        yield json.dumps({"type": "error", "message": f"AI 分析失败: {e}"}, ensure_ascii=False)
        return

    if not got_content:
        # 流正常结束但一个正文块都没有(典型: 输出上限被思考吃光后静默截断)
        logger.warning("AI stock analysis ended with empty content for %s", symbol)
        yield json.dumps({"type": "error", "message": "AI 未返回正文(输出被截断), 请重试"}, ensure_ascii=False)
        return
    yield json.dumps({"type": "done"}, ensure_ascii=False)
