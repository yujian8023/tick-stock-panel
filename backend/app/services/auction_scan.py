"""全市场竞价扫描 — 9:25 竞价终态后自动采集, 按日落盘。

口径（落地实现, 与异动监控「全市场竞价扫描」占位卡对齐, 可计算可验证）:
- 高开% = (open_price - prev_close) / prev_close * 100 ≥ 5
- 竞价强度% = 竞价成交量(快照 volume, 股) / 昨日全天成交量(kline_daily 上一交易日 volume, 手*100) * 100 ≥ 15
  含义: 集合竞价撮合量已达昨日全天成交的 15% 以上, 视为竞价爆量。
  (原占位文案「竞价量比 ≥10」需要历史竞价量分母, 上游无历史竞价明细接口,
  不可落地; 竞价强度同构、口径诚实, 9:25 竞价终态即可计算。)
- 排除 ST / *ST / 退市警示 / 新股（昨日量缺失）。

数据源: fuyao 全市场快照（snapshot_all, 实测 ~5580 只约 2 秒）。
落盘: data/auction_scan/YYYY-MM-DD.json（共享市场数据, 非租户私有, 从采集启用日起积累）。
调度: daily_pipeline 工作日 09:26, misfire 180s（超窗自动跳过本日, 避免分子混入连续竞价量）。
"""

from __future__ import annotations

import json
import logging
from datetime import date as date_cls
from datetime import datetime
from pathlib import Path

logger = logging.getLogger(__name__)

_SCAN_DIRNAME = "auction_scan"

# 口径阈值
GAP_PCT_MIN = 5.0        # 高开 ≥ 5%
INTENSITY_PCT_MIN = 15.0  # 竞价强度 ≥ 15% (竞价量占昨日全天量)
TOP_N = 60               # 按竞价强度降序截取

# 窗口: 竞价终态(9:25)后采集, 9:31 前必须完成（之后 volume 混入连续竞价, 口径失效）
_WINDOW_START = "09:25:00"
_WINDOW_END = "09:31:00"


def _scan_dir(data_dir: Path) -> Path:
    return data_dir / _SCAN_DIRNAME


def _scan_path(data_dir: Path, d: date_cls) -> Path:
    return _scan_dir(data_dir) / f"{d.isoformat()}.json"


def _in_window(now: datetime | None = None) -> bool:
    """当前是否处于竞价采集窗口 (交易日 9:25~9:31)。"""
    now = now or datetime.now()
    return _WINDOW_START <= now.strftime("%H:%M:%S") < _WINDOW_END


def _load_prev_day_volume(repo, today: date_cls) -> dict[str, float]:
    """上一交易日全天成交量(手), 按 symbol 索引。当日数据尚未落盘(盘前), 天然不含当天。"""
    sql = """
        SELECT symbol, volume FROM (
            SELECT symbol, date, volume,
                   row_number() OVER (PARTITION BY symbol ORDER BY date DESC) AS rn
            FROM kline_daily
            WHERE date < ?
        ) WHERE rn = 1
    """
    rows = repo.execute_all(sql, [today.isoformat()])
    return {r[0]: float(r[1]) for r in rows if r[1] is not None and float(r[1]) > 0}


def _load_names(repo, data_dir: Path) -> dict[str, str]:
    """维表 symbol → 名称, 用于排除 ST / 退市警示。"""
    try:
        inst_dir = data_dir / "instruments"
        if not inst_dir.exists():
            return {}
        sql = """
            SELECT symbol, name FROM read_parquet(?, union_by_name=true)
        """
        rows = repo.execute_all(sql, [str(inst_dir / "**" / "*.parquet")])
        return {r[0]: r[1] for r in rows if r[0] and r[1]}
    except Exception as e:  # noqa: BLE001
        logger.warning("auction_scan: 读维表失败, ST 排除降级为跳过: %s", e)
        return {}


def run_auction_scan(repo, capset, *, force: bool = False) -> dict:
    """执行一次全市场竞价扫描并落盘。

    force=True 绕过时间窗（管理员手动补扫 / 测试用）; 仍要求 fuyao 可用。
    """
    data_dir = Path(repo.store.data_dir)
    today = date_cls.today()

    if not force and not _in_window():
        return {
            "state": "window_closed",
            "date": today.isoformat(),
            "count": 0,
            "items": [],
            "message": f"不在竞价采集窗口 ({_WINDOW_START}~{_WINDOW_END}), 已跳过本日",
        }

    # 数据源可用性: fuyao 快照 (与短线风向标同源)
    from app.plugins.fuyao.provider import FuyaoProvider

    try:
        provider = FuyaoProvider()
        client = provider._get_client()
        rows, _server_ts = client.snapshot_all()
    except Exception as e:  # noqa: BLE001
        logger.warning("auction_scan: fuyao 全市场快照失败: %s", e)
        return {
            "state": "source_unavailable",
            "date": today.isoformat(),
            "count": 0,
            "items": [],
            "message": "竞价数据源(fuyao)不可用",
        }

    prev_vol = _load_prev_day_volume(repo, today)
    names = _load_names(repo, data_dir)

    hits: list[dict] = []
    for r in rows:
        thscode = r.get("thscode")
        open_px = r.get("open_price")
        prev_px = r.get("prev_price")
        vol = r.get("volume")  # 股
        if not thscode or open_px is None or prev_px in (None, 0) or vol is None:
            continue
        # 高开%
        gap_pct = (float(open_px) - float(prev_px)) / float(prev_px) * 100.0
        if gap_pct < GAP_PCT_MIN:
            continue
        # 竞价强度% = 竞价量(股) / (昨日全天量(手) * 100) * 100
        y_vol = prev_vol.get(thscode)
        if not y_vol:
            continue  # 新股/停牌久: 分母缺失, 排除
        intensity_pct = float(vol) / (y_vol * 100.0) * 100.0
        if intensity_pct < INTENSITY_PCT_MIN:
            continue
        # 名称过滤: ST / 退市警示
        name = names.get(thscode)
        if name and ("ST" in name.upper() or "退" in name):
            continue
        hits.append({
            "symbol": thscode,
            "name": name or thscode,
            "open": round(float(open_px), 3),
            "prev_close": round(float(prev_px), 3),
            "gap_pct": round(gap_pct, 2),
            "intensity_pct": round(intensity_pct, 1),
            "volume_hands": int(float(vol) / 100.0),
        })

    hits.sort(key=lambda x: x["intensity_pct"], reverse=True)
    hits = hits[:TOP_N]
    missing_names = sum(1 for h in hits if h["name"] == h["symbol"])
    if missing_names:
        logger.warning(
            "auction_scan: %d 只标的维表暂无名称, 落盘以代码占位(展示时会用最新维表回填)",
            missing_names,
        )

    payload = {
        "date": today.isoformat(),
        "state": "ok",
        "count": len(hits),
        "scanned": len(rows),
        "items": hits,
    }
    out = _scan_path(data_dir, today)
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(out)
    logger.info(
        "auction_scan: %s 命中 %d 只 (扫描 %d, 高开>=%.0f%% 且竞价强度>=%.0f%%)",
        today, len(hits), len(rows), GAP_PCT_MIN, INTENSITY_PCT_MIN,
    )
    return payload


def _instrument_names(data_dir: Path) -> dict[str, str]:
    """当前维表的 symbol -> name, 用于回填历史落盘里缺失的名称。"""
    p = Path(data_dir) / "instruments" / "instruments.parquet"
    if not p.exists():
        return {}
    try:
        import polars as pl

        df = pl.read_parquet(p, columns=["symbol", "name"])
        return {
            str(s): str(n)
            for s, n in zip(df["symbol"].to_list(), df["name"].to_list())
            if s and n
        }
    except Exception as e:  # noqa: BLE001
        logger.warning("auction_scan: 名称回填读维表失败: %s", e)
        return {}


def _with_names(data: dict, data_dir: Path) -> dict:
    """展示前用当前维表回填缺失/占位的名称。

    扫描落盘时维表可能还没收录当日新增或改名的标的, 当时只能把代码写进 name,
    前端就会显示成「代码 代码」。读取时用最新维表补一次, 历史数据也能正确展示。
    """
    items = data.get("items")
    if not isinstance(items, list) or not items:
        return data
    need = [
        it
        for it in items
        if isinstance(it, dict)
        and it.get("symbol")
        and (not it.get("name") or it.get("name") == it.get("symbol"))
    ]
    if not need:
        return data
    names = _instrument_names(data_dir)
    for it in need:
        n = names.get(it["symbol"])
        if n:
            it["name"] = n
    return data


def _read_scan(path: Path) -> dict | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    return data


def get_scan(data_dir: Path, target: date_cls | None = None) -> dict:
    """读取指定日期（缺省最近一次）的扫描结果。"""
    scan_root = _scan_dir(data_dir)
    if target is not None:
        path = _scan_path(data_dir, target)
        data = _read_scan(path)
        if data is None:
            return {"state": "no_data", "date": target.isoformat(), "count": 0, "items": []}
        return _with_names(data, data_dir)
    if not scan_root.exists():
        return {"state": "no_data", "count": 0, "items": []}
    files = sorted(scan_root.glob("*.json"), reverse=True)
    for f in files:
        data = _read_scan(f)
        if data is not None:
            return _with_names(data, data_dir)
    return {"state": "no_data", "count": 0, "items": []}
