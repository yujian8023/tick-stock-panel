"""AI 生成竞价策略 — 组装提示词 + 解析并校验 AI 返回的结构化策略。

职责:
  - build_messages(description): 用户一句话描述 → LLM 消息(含字段清单/口径/输出格式)
  - parse_and_validate(text): LLM 返回的 JSON → {name, description, rules},
    并复用 auction_strategy.normalize_rules() 做类型/范围/枚举校验(安全闸门)

不知道: API、AI 调用、持久化。纯函数, 无副作用: 生成结果只回填前端表单,
由用户确认后走常规 create 流程, 不会直接落库。
"""

from __future__ import annotations

import json
import re
from typing import Any

from app.services import auction_strategy

_FENCED_JSON_RE = re.compile(r"```(?:json)?\s*\n?(.*?)```", re.DOTALL)

_ALLOWED_KEYS = (
    "gap_pct_min",
    "intensity_pct_min",
    "intensity_pct_max",
    "exclude_st",
    "min_listed_days",
    "boards",
    "prev_day_limit_up",
    "prev_day_first_board",
    "top_n",
)

_BOARD_ALIASES = {
    "main": "main",
    "主板": "main",
    "沪市主板": "main",
    "深市主板": "main",
    "star": "star",
    "科创板": "star",
    "科创": "star",
    "gem": "gem",
    "创业板": "gem",
    "创业": "gem",
    "bj": "bj",
    "北交所": "bj",
    "北交": "bj",
}

_SYSTEM_TEMPLATE = """你是 A 股「集合竞价」策略设计专家。用户会用一句话描述竞价打法，
你要把它翻译成系统可执行的竞价筛选条件，输出结构化 JSON。

只描述「9:25 竞价终态那一刻」能看到的信息（开盘价、竞价成交量）与昨日已知信息，
不要引入盘中或盘后条件。

字段（只能使用以下字段，禁止自造）：
- gap_pct_min: 开盘涨幅下限(%)，相对昨收。高开多少才算。范围 -20 ~ 50。用户没提就默认 5。
- intensity_pct_min: 竞价强度下限(%)。竞价强度 = 竞价成交量 / 昨日全天成交量 × 100。
  范围 0.1 ~ 5000。用户说「竞价爆量/放量」通常 15 以上；说「缩量竞价」则给较低值。
- intensity_pct_max: 竞价强度上限(%)，用户给了区间上限才填，否则填 null（不限）。
  必须大于 intensity_pct_min。
- exclude_st: 是否排除 ST/退市，默认 true。
- min_listed_days: 上市交易日数下限(整数 0~250)，null 表示不限。
  用户说「次新股/上市不足 N 天不要」时填对应值；只说「上市超过 5 天」填 5。
- boards: 板块白名单数组，取值只能是 "main"(主板) / "star"(科创板) / "gem"(创业板)
  / "bj"(北交所)。[] 表示全部板块。用户说「只要主板」→ ["main"]。
- prev_day_limit_up: 昨日(上一交易日)是否涨停。true/false。
- prev_day_first_board: 昨日是否首板(昨日涨停且前一日未涨停)。true/false。
  用户提到「首板/第一个板」时置 true，此时 prev_day_limit_up 必须同时为 true。
- top_n: 结果条数上限，整数 1~600，默认 60。

规则:
1. 用户没提到的条件用默认值: gap_pct_min=5, intensity_pct_min=15, intensity_pct_max=null,
   exclude_st=true, min_listed_days=null, boards=[], prev_day_limit_up=false,
   prev_day_first_board=false, top_n=60。
2. 只在用户明确表达时才收紧条件，不要凭空叠加更严格的限制。
3. name ≤ 30 字，中文短语，概括打法(如「主板首板爆量」)；description ≤ 80 字，说明条件。

只输出 JSON，不要解释、不要 markdown 正文:
{{"name": "...", "description": "...", "rules": {{"gap_pct_min": 5, "intensity_pct_min": 8,
"intensity_pct_max": 15, "exclude_st": true, "min_listed_days": 5, "boards": ["main"],
"prev_day_limit_up": true, "prev_day_first_board": true, "top_n": 60}}}}"""


def build_messages(description: str) -> list[dict[str, str]]:
    """把用户一句话描述组装成 LLM 消息(系统提示带字段白名单与口径)。"""
    return [
        {"role": "system", "content": _SYSTEM_TEMPLATE},
        {"role": "user", "content": str(description).strip()},
    ]


def _extract_json(text: str) -> Any:
    """从 LLM 输出里取出 JSON 对象: 优先 ```json``` 围栏, 否则首尾大括号。"""
    raw = str(text or "").strip()
    fenced = _FENCED_JSON_RE.search(raw)
    if fenced:
        raw = fenced.group(1).strip()
    start, end = raw.find("{"), raw.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("AI 没有返回结构化结果，请换个说法再试")
    try:
        return json.loads(raw[start : end + 1])
    except json.JSONDecodeError as e:
        raise ValueError(f"AI 返回的 JSON 无法解析: {e}") from e


def _map_boards(value: Any) -> list[str]:
    """板块别名归一: 中文/大写/单词都收敛到 main/star/gem/bj。"""
    if isinstance(value, str):
        value = [value]
    if value is None:
        return []
    if not isinstance(value, list):
        raise ValueError("AI 返回的 boards 不是数组")
    out: list[str] = []
    for item in value:
        key = _BOARD_ALIASES.get(str(item).strip().lower()) or _BOARD_ALIASES.get(str(item).strip())
        if not key:
            raise ValueError(f"AI 返回了未知板块: {item}")
        if key not in out:
            out.append(key)
    return out


def _auto_description(rules: dict[str, Any]) -> str:
    """AI 没给说明时, 用条件拼一句人话。"""
    parts = [f"开盘涨幅≥{rules.get('gap_pct_min')}%"]
    lo, hi = rules.get("intensity_pct_min"), rules.get("intensity_pct_max")
    if hi:
        parts.append(f"竞价强度 {lo}%~{hi}%")
    else:
        parts.append(f"竞价强度≥{lo}%")
    if rules.get("exclude_st"):
        parts.append("排除 ST")
    if rules.get("min_listed_days"):
        parts.append(f"上市≥{rules['min_listed_days']}日")
    boards = rules.get("boards") or []
    if boards:
        parts.append("仅" + "/".join(auction_strategy.BOARD_LABELS.get(b, b) for b in boards))
    if rules.get("prev_day_limit_up"):
        parts.append("昨日首板" if rules.get("prev_day_first_board") else "昨日涨停")
    return "、".join(parts)[:80]


def parse_and_validate(text: str) -> dict[str, Any]:
    """解析 AI 输出 → {name, description, rules}; 校验失败抛 ValueError(API 转 400)。"""
    payload = _extract_json(text)
    if not isinstance(payload, dict):
        raise ValueError("AI 返回格式错误: 期望 JSON 对象")

    raw_rules = payload.get("rules")
    if not isinstance(raw_rules, dict):
        raise ValueError("AI 返回缺少 rules 对象")

    rules_in: dict[str, Any] = {k: raw_rules[k] for k in _ALLOWED_KEYS if k in raw_rules}
    if "boards" in rules_in:
        rules_in["boards"] = _map_boards(rules_in["boards"])
    # 首板隐含昨日涨停, 避免出现「首板=true 但昨日涨停=false」的矛盾组合
    if rules_in.get("prev_day_first_board"):
        rules_in["prev_day_limit_up"] = True

    try:
        normalized = auction_strategy.normalize_rules(rules_in)
    except auction_strategy.StrategyError as e:
        raise ValueError(f"AI 给出的条件不合法: {e}") from e

    name = str(payload.get("name") or "").strip()[:30] or "AI 策略"
    desc = str(payload.get("description") or "").strip()[:80] or _auto_description(normalized)
    return {"name": name, "description": desc, "rules": normalized}
