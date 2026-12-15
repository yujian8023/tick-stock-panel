#!/usr/bin/env python3
"""CLI：抓取东财概念快照（核心逻辑在 app.services.concept_sync）。

用于手工刷新或排障；自动刷新由盘后调度在工作日 16:50 检查，
快照超过 7 天才真正重抓。失败只写 part.partial.parquet / meta.partial.json，
不会覆盖上一份完整快照。

用法:
    python scripts/pull_concept_em_datacenter.py --data-dir /app/data
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
for _candidate in (_ROOT / "backend", _ROOT):
    if (_candidate / "app" / "services" / "concept_sync.py").exists():
        sys.path.insert(0, str(_candidate))
        break

from app.services import concept_sync  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-dir", default="/app/data")
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--rate", type=float, default=5.0)
    parser.add_argument("--page-size", type=int, default=1000)
    parser.add_argument("--max-pages", type=int, default=0, help="只抓前 N 页，用于验证")
    args = parser.parse_args()
    try:
        meta = concept_sync.fetch_snapshot(
            Path(args.data_dir),
            page_size=args.page_size,
            workers=args.workers,
            rate=args.rate,
            max_pages=args.max_pages,
        )
    except Exception as exc:  # noqa: BLE001
        print(f"概念快照抓取失败: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(meta, ensure_ascii=False))
    return 0 if meta.get("complete") else 1


if __name__ == "__main__":
    sys.exit(main())
