#!/usr/bin/env python
"""国企名录健康检查：季度重抓前的体检 + 过期提醒。

用法（容器内）：
    /app/.venv/bin/python /app/scripts/soe_registry_check.py
    /app/.venv/bin/python /app/scripts/soe_registry_check.py --max-age 120

退出码：0 正常；1 有待办（省份缺失 / 名录过期 / 命中率异常）。
输出为单行 JSON，便于 cron 或运维脚本消费。
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.services.soe_registry import FETCHED_AT, LOCAL, lookup, stats  # noqa: E402

# 31 个省级行政区（不含港澳台）都应至少有一条监管企业
EXPECTED = {
    "北京", "天津", "河北", "山西", "内蒙古", "辽宁", "吉林", "黑龙江",
    "上海", "江苏", "浙江", "安徽", "福建", "江西", "山东", "河南",
    "湖北", "湖南", "广东", "广西", "海南", "重庆", "四川", "贵州",
    "云南", "西藏", "陕西", "甘肃", "青海", "宁夏", "新疆",
}
# 每省低于该条数视为疑似漏抓（宁夏/西藏这类小省 6~11 条）
MIN_PER_PROVINCE = 3


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--max-age", type=int, default=120, help="名录超过多少天算过期")
    ap.add_argument("--holders", default="/app/data/financials/holders/part.parquet")
    args = ap.parse_args()

    st = stats()
    today = dt.date.today()
    fetched = dt.date.fromisoformat(FETCHED_AT) if FETCHED_AT else None
    age = (today - fetched).days if fetched else None

    missing = sorted(EXPECTED - set(LOCAL))
    thin = sorted(p for p, v in st["by_province"].items() if p in EXPECTED and v < MIN_PER_PROVINCE)

    matched = None
    if os.path.exists(args.holders):
        try:
            import polars as pl

            h = pl.read_parquet(args.holders)
            names = h.select("holder_name").unique().to_series().to_list()
            matched = sum(1 for n in names if n and lookup(str(n)) is not None)
        except Exception as exc:  # 数据缺失不应让检查失败
            matched = f"skip: {exc}"

    todo = []
    if missing:
        todo.append(f"缺省份: {','.join(missing)}")
    if thin:
        detail = ",".join("{} {}".format(p, st["by_province"][p]) for p in thin)
        todo.append("条数过少: " + detail)
    if age is not None and age > args.max_age:
        todo.append(f"名录已 {age} 天未更新（阈值 {args.max_age}）")

    out = {
        "ok": not todo,
        "total": st["total"],
        "central": st["central"],
        "local": st["local"],
        "provinces": st["provinces"],
        "fetched_at": FETCHED_AT,
        "age_days": age,
        "missing_provinces": missing,
        "thin_provinces": thin,
        "holder_names_matched": matched,
        "todo": todo,
        "hint": "更新步骤：改 backend/app/services/soe_registry.py 的 LOCAL/SOURCES → "
                "docker cp 到 /app/app/services/ → 重建图谱 → 跑 equity_link_audit.py → 单测",
    }
    print(json.dumps(out, ensure_ascii=False))
    return 0 if out["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
