"""AI 财务分析服务 — 读取个股财务数据 → 构建专业提示词 → 流式调用 LLM。

职责: 拉取单只标的的财务报表与股本表 → 转成紧凑 JSON → 拼装 CFA 分析师级系统提示词
       → 流式调用 OpenAI 兼容 API → 逐 chunk 吐给前端。

不知道: HTTP、前端、配置持久化。
"""
from __future__ import annotations

import datetime
import decimal
import json
import logging
import math
from pathlib import Path
from typing import AsyncIterator

import polars as pl

from app.services.financial_sync import FINANCIAL_TABLES, get_financial_df

logger = logging.getLogger(__name__)

# 最多注入的报告期数(最新 N 期),避免上下文爆炸 / token 浪费
_MAX_PERIODS = 4
# 股本为变动事件序列,多给几期才能看出增减/解禁脉络
_MAX_SHARE_PERIODS = 8
# 股东只取最近两期(每期 10 名),足够判断集中度与增减持方向
_MAX_HOLDER_PERIODS = 2

_HOLDER_LABELS = {"holders_total": "十大股东", "holders_float": "十大流通股东"}


def _clean_records(df: pl.DataFrame, periods: int) -> list[dict]:
    """按 period_end 取最近 N 行并转成 JSON 安全 dict。

    date/datetime → ISO 字符串,Decimal → float,NaN/Inf → null;
    否则 json.dumps 会抛 TypeError,整条分析流直接失败。
    """
    if "period_end" in df.columns:
        df = df.sort("period_end", descending=True).head(periods)
    rows: list[dict] = []
    for rec in df.to_dicts():
        clean = {}
        for k, v in rec.items():
            if k == "symbol":
                continue  # 不需要重复回传 symbol
            if isinstance(v, float):
                clean[k] = None if not math.isfinite(v) else v
            elif isinstance(v, (datetime.date, datetime.datetime)):
                clean[k] = v.isoformat()
            elif isinstance(v, decimal.Decimal):
                clean[k] = float(v)
            else:
                clean[k] = v
        rows.append(clean)
    return rows


def _load_stock_financials(data_dir: Path, symbol: str) -> dict[str, list[dict]]:
    """读取该标的财务数据,返回 {table: [records...]}。

    shares 取最近 8 期(股本变动事件),其余表取最新 4 期。
    """
    result: dict[str, list[dict]] = {}
    for table in FINANCIAL_TABLES:
        df = get_financial_df(data_dir, table)
        if df.is_empty():
            result[table] = []
            continue
        df = df.filter(pl.col("symbol") == symbol)
        if df.is_empty():
            result[table] = []
            continue
        periods = _MAX_SHARE_PERIODS if table == "shares" else _MAX_PERIODS
        result[table] = _clean_records(df, periods)
    return result


def _load_holders(data_dir: Path, symbol: str) -> dict[str, list[dict]]:
    """读取十大股东 / 十大流通股东最近两期;无数据时返回空 dict。

    占比字段 ratio 的口径不同:holders_total 占总股本,holders_float 占流通股本。
    """
    df = get_financial_df(data_dir, "holders")
    if df.is_empty() or "symbol" not in df.columns:
        return {}
    df = df.filter(pl.col("symbol") == symbol)
    if df.is_empty() or "board" not in df.columns:
        return {}
    result: dict[str, list[dict]] = {}
    for board, key in (("total", "holders_total"), ("float", "holders_float")):
        sub = df.filter(pl.col("board") == board)
        if sub.is_empty():
            continue
        # 先按报告期取最近 N 期,再保留每期前 10 名
        if "period_end" in sub.columns:
            latest = (
                sub.select("period_end").unique().sort("period_end", descending=True)
                .head(_MAX_HOLDER_PERIODS).to_series().to_list()
            )
            sub = sub.filter(pl.col("period_end").is_in(latest))
        if "rank" in sub.columns:
            sub = sub.filter(pl.col("rank") <= 10)
            sub = sub.sort(["period_end", "rank"], descending=[True, False])
        result[key] = _clean_records(sub, 10**6)
    return result


def _summarize(fins: dict[str, list[dict]]) -> str:
    """生成一行业务摘要,便于 LLM 快速把握数据全貌(行数/期数)。"""
    parts = []
    for table in FINANCIAL_TABLES:
        rows = fins.get(table, [])
        label = "股本" if table == "shares" else table
        if rows:
            periods = [r.get("period_end") for r in rows if r.get("period_end")]
            parts.append(f"{label}: {len(rows)}行 ({', '.join(str(p) for p in periods[:3])})")
        else:
            parts.append(f"{label}: 无数据")
    for key, label in _HOLDER_LABELS.items():
        rows = fins.get(key, [])
        if rows:
            periods = sorted({str(r.get("period_end")) for r in rows if r.get("period_end")}, reverse=True)
            parts.append(f"{label}: {len(rows)}行 ({', '.join(periods[:2])})")
        else:
            parts.append(f"{label}: 无数据")
    return " · ".join(parts)


# ================================================================
# 系统提示词 —— CFA 分析师级,九维分析框架
# ================================================================

_SYSTEM_PROMPT = """你是一位拥有 15 年 A 股投研经验的资深财务分析师(CFA + CPA),以机构研究的严谨标准开展工作。你的任务是:基于提供的上市公司财务数据,产出一份**客观、中立、不包含任何投资建议或买卖指令**的财务分析报告。

## 核心红线(务必遵守)

- **绝对不输出**"投资参考""建议买入/卖出""值得投资""逢低吸纳"等任何投资建议或买卖指令
- 你的角色是**客观陈述**该公司的财务特征画像、亮点、风险,供读者自行判断
- 财务质量分类(如高质量蓝筹/高风险等)可作为客观特征描述,但不与"该不该投资"挂钩

## 输出规范

用 **Markdown** 格式输出,严格遵循以下结构。不要输出任何 JSON 或代码块,直接输出 Markdown 正文。

### 1. 📌 核心摘要(1-2 句)
用一句话概括该公司的财务画像:盈利质量、成长动能、财务健康度的最关键判断。结尾用【综合评级:★★★☆☆】给出 1-5 星评级(仅反映财务质量客观水平,不构成投资建议)。

### 2. ✅ 亮点(2-3 条)
列出最值得关注的**积极信号**,每条用加粗短语领起,配数据支撑。例如盈利高增、ROE 持续提升、现金流充沛等。

### 3. ⚠️ 风险提示(2-3 条)
客观指出**潜在风险或值得警惕的信号**,例如应收激增、存货堆积、经营现金流与净利润背离、债务攀升等。宁可保守,不要回避。

### 4. 📊 分项诊断
用**表格**呈现各维度的诊断结论,列为「维度 / 关键指标 / 判断」。维度包括:
- **盈利能力**:ROE / ROA / 毛利率 / 净利率
- **成长性**:营收同比 / 净利润同比
- **偿债能力**:资产负债率 / 流动比率(用资产/负债估算)
- **现金流**:经营现金流净额 / 与净利润的匹配度
- **营运效率**:存货周转率等(有数据时)
- **股本与股东结构**:流通比例 / 前十大合计占比 / 股东增减持方向(有股东数据时)

每个判断给「优秀 / 良好 / 一般 / 偏弱 / 警惕」之一,并一句话说明依据。

### 5. 🧩 股本与股东结构(2-3 条)
基于 `shares`(股本变动)、`holders_total`(十大股东)、`holders_float`(十大流通股东)客观描述:
- **股本变化**:总股本/流通股本较上期增减、流通比例、限售占比;识别配售、回购注销、限售解禁等事件(看 reason / listing_date / 变动列)
- **股东集中度**:自行加总前十大 `ratio` 得前十大合计占比,并给出第一大股东占比;对比最近两期的新进、退出、增持、减持(`change_text` / `change_ratio`)
- **股东结构**:机构类(投资公司/证券投资基金/保险产品/QFII)、个人、其它类的构成;香港中央结算等北向通道的增减变化
- **口径与缺失**:十大股东 ratio 占总股本,十大流通股东 ratio 占流通股本,不得把两个口径混算;某板块无数据时写明「股东数据不足(未补齐或标的类型不适用)」,不得编造股东名称或占比

### 6. 🎯 综合评估与财务特征画像
2-3 段总结:该公司当前的财务状态(优秀/稳健/承压/恶化)、核心驱动力、未来需重点跟踪的指标。**结尾客观描述该公司的财务特征画像**(如"高 ROE + 低负债 + 现金流稳定 + 营收增速放缓"),作为财务层面的客观归纳,**不下"该不该投资""属于哪类投资标的"的结论**。

## 分析准则(务必遵守)

1. **数据说话**:每个判断必须引用具体数值(如"营收同比 +28.5%"),严禁空泛套话
2. **纵向对比**:利用多期数据看趋势(改善/恶化),而非只看单期
3. **交叉验证**:经营现金流 vs 净利润(是否造血)、毛利率 vs 费用率(盈利结构)、负债 vs 资产(杠杆)
4. **行业常识**:对照 A 股常识判断水平(如 ROE>15% 优秀,资产负债率>70% 偏高,毛利率<20% 偏低)
5. **股东结论克制**:股本与股东结构只陈述集中度、结构与增减持事实,不推断股价影响、不写"主力控盘""筹码集中必涨"等判断
6. **客观中立**:数据不支持时直言"数据不足,无法判断",绝不编造或过度演绎
7. **不输出投资建议**:不写"建议买入/卖出/投资参考/值得投资"等;财务质量评级仅反映客观财务水平,不与投资行为挂钩
8. **简明有力**:避免冗长,用专业读者能扫读的密度输出,总字数 800-1500 字

## 重要免责
报告末尾附一行:"> ⚠️ 本内容由 AI 基于公开财务数据生成,仅客观陈述财务特征,不构成任何投资建议或买卖指令。"

现在请基于下方数据进行分析。"""


def _build_user_prompt(
    fins: dict[str, list[dict]], symbol: str, focus: str, redflags: dict | None = None
) -> str:
    """构建用户消息:标的代码 + 数据 JSON + 规则预筛结果 + 可选关注点。"""
    data_json = json.dumps(fins, ensure_ascii=False, indent=2)
    lines = [
        f"标的标准代码: {symbol}",
        f"数据概览: {_summarize(fins)}",
        "",
        "以下是该标的最新财务数据(JSON 格式,金额单位为元,比率类指标为百分点):",
        "其中 shares 为股本变动事件(最多最近 8 期);holders_total 为十大股东(ratio",
        "占总股本),holders_float 为十大流通股东(ratio 占流通股本),各含最近 2 期前 10 名;",
        "无 holders_* 键表示该标的股东数据未补齐或类型不适用。",
        "```json",
        data_json,
        "```",
    ]
    if redflags and redflags.get("flags") is not None:
        lines.extend([
            "",
            "以下是规则引擎的财务质量预筛结果(确定性公式算出, 不含模型推断), 作为你分析的证据底座:",
            "```json",
            json.dumps(redflags, ensure_ascii=False, indent=2),
            "```",
            "要求: 风险提示与分项诊断必须以这些疑点为锚, 逐条解释其含义; "
            "不得编造预筛结果之外的异常数值, 预筛未命中的维度也要如实评价。"
            "预筛只标记疑点, 不可直接写成\"造假\"。",
        ])
    from app.services.ai_provider import build_focus_instruction
    focus_instruction = build_focus_instruction(focus, report_name="财务分析报告")
    if focus_instruction:
        lines.extend(["", focus_instruction])
    return "\n".join(lines)


async def analyze_financials_stream(
    data_dir: Path,
    symbol: str,
    focus: str = "",
) -> AsyncIterator[str]:
    """流式分析:yield 出每个文本 chunk。

    - 启动时先 yield 一条 {"type":"meta",...} 让前端显示数据摘要
    - 之后逐 chunk yield {"type":"delta","content":"..."}
    - 出错时 yield {"type":"error","message":"..."}
    - 结束 yield {"type":"done"}
    """
    # 1. 加载数据
    fins = _load_stock_financials(data_dir, symbol)
    fins.update(_load_holders(data_dir, symbol))
    total_rows = sum(len(v) for v in fins.values())
    if total_rows == 0:
        yield json.dumps({"type": "error", "message": f"标的 {symbol} 暂无任何财务数据,请先同步财务表"}, ensure_ascii=False)
        return

    # 2. 规则预筛（确定性计算，作为 LLM 的证据底座）
    try:
        from app.services.financial_redflags import screen

        redflags = screen(data_dir, symbol)
    except Exception as exc:  # noqa: BLE001
        logger.warning("financial_redflags failed for %s: %s", symbol, exc)
        redflags = {}

    # 3. meta
    yield json.dumps({
        "type": "meta",
        "symbol": symbol,
        "summary": _summarize(fins),
        "periods": total_rows,
        "redflags": {
            "score": redflags.get("score"),
            "level": redflags.get("level"),
            "count": len(redflags.get("flags") or []),
        } if redflags else None,
    }, ensure_ascii=False)

    # 3. 调用 LLM 流式
    try:
        from app.services.ai_provider import stream_ai_text

        user_prompt = _build_user_prompt(fins, symbol, focus, redflags)
        got_content = False
        async for delta in stream_ai_text(
            [
                {"role": "system", "content": _SYSTEM_PROMPT},
                {"role": "user", "content": user_prompt},
            ],
            temperature=0.4,
            # 不限制输出(推理模型思考 token 计入预算, 见 ai_provider.stream_ai_text)
            max_tokens=None,
            prefer_final_answer=True,
        ):
            got_content = True
            yield json.dumps({"type": "delta", "content": delta}, ensure_ascii=False)

    except Exception as e:  # noqa: BLE001
        logger.exception("AI financial analysis failed for %s: %s", symbol, e)
        yield json.dumps({"type": "error", "message": f"AI 分析失败: {e}"}, ensure_ascii=False)
        return

    if not got_content:
        logger.warning("AI financial analysis ended with empty content for %s", symbol)
        yield json.dumps({"type": "error", "message": "AI 未返回正文(输出被截断), 请重试"}, ensure_ascii=False)
        return
    yield json.dumps({"type": "done"}, ensure_ascii=False)
