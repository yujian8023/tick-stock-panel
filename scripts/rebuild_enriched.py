"""全量重算 enriched 表（维护脚本）。

用途：涨跌停/复权等口径变更后，让历史 enriched 分区与最新规则一致。
不拉取任何行情，只读 kline_daily + adj_factor 重算并重写 kline_daily_enriched。

用法（容器内）：
    /app/.venv/bin/python scripts/rebuild_enriched.py
    /app/.venv/bin/python scripts/rebuild_enriched.py --symbols 300750.SZ,300059.SZ

注意：
  - 全量模式会重写约 5000 个日期分区，耗时数分钟；建议收盘后执行。
  - 跑完重启服务（`docker restart tsp`）以丢弃进程内缓存与旧视图。
  - 与正在运行的盘后管道互斥：执行前确认没有 pipeline job 在跑。
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import settings  # noqa: E402
from app.indicators.pipeline import run_pipeline  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="重算 kline_daily_enriched")
    parser.add_argument(
        "--symbols",
        default="",
        help="逗号分隔的标的；留空为全量重算",
    )
    args = parser.parse_args()
    symbols = [s.strip() for s in args.symbols.split(",") if s.strip()] or None

    started = time.perf_counter()
    rows = run_pipeline(data_dir=settings.data_dir, symbols=symbols)
    elapsed = time.perf_counter() - started
    print(f"rebuild_enriched done: rows={rows} symbols={symbols or 'ALL'} elapsed={elapsed:.1f}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
