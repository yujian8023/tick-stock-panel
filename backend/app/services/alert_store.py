"""告警触发记录存储 — 按日轮转 JSONL + gzip 压缩归档（P1-3）。

职责:
  - 把每次触发的 AlertEvent 追加写入 data/user_data/alerts/{YYYY-MM-DD}.jsonl
  - 提供查询 (按来源/类型过滤、时间倒序、限量)
  - 按日轮转: 超过 RETENTION_DAYS 的热文件 gzip 压缩进 archive/, 超期归档清理

设计:
  - 每日一个 JSONL 文件, 查询先按文件名日期定位, 避免整文件扫描
  - 旧单文件 alerts.jsonl(上一版)首次写入时懒迁移到按日文件
  - 当日文件超过 MAX_RECORDS 行时截断保留最新 (极端高频场景兜底)
  - 读时按日期过滤 + ts 过滤, 归档(.gz)不参与热查询
"""
from __future__ import annotations
from app.services import tenant

import gzip
import json
import logging
import threading
from datetime import date, timedelta
from pathlib import Path

logger = logging.getLogger(__name__)

# 保留策略
MAX_DAYS = 7            # 热数据保留天数(与上一版语义一致)
MAX_RECORDS = 5000      # 单日文件行数上限
ARCHIVE_DAYS = 90       # 压缩归档保留天数
# 每隔多少次写入触发一次轮转检查 (避免每次写都扫目录)
PRUNE_EVERY = 20

_lock = threading.Lock()
_write_count = 0

_LEGACY_NAME = "alerts.jsonl"
_FILE_PREFIX = "20"  # 日期文件名形如 2026-10-21.jsonl


def _base(data_dir: Path) -> Path:
    """告警目录(租户隔离): <tenant>/alerts/"""
    p = tenant.priv_base() / "alerts"
    return p


def _archive_dir(data_dir: Path) -> Path:
    return _base(data_dir) / "archive"


def _date_file(data_dir: Path, d: date) -> Path:
    return _base(data_dir) / f"{d.isoformat()}.jsonl"


def _today_path(data_dir: Path) -> Path:
    return _date_file(data_dir, date.today())


def _legacy_path(data_dir: Path) -> Path:
    return tenant.priv_base() / _LEGACY_NAME


def _migrate_legacy_locked(data_dir: Path) -> None:
    """旧单文件 alerts.jsonl → 按行 ts 拆分到按日文件, 成功后删除旧文件。"""
    lp = _legacy_path(data_dir)
    if not lp.exists():
        return
    base = _base(data_dir)
    base.mkdir(parents=True, exist_ok=True)
    by_day: dict[str, list[str]] = {}
    try:
        with lp.open("r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    ts = json.loads(line).get("ts")
                except Exception:
                    continue
                day = date.fromtimestamp(ts / 1000).isoformat() if ts else ""
                by_day.setdefault(day, []).append(line + "\n")
    except Exception as e:
        logger.warning("alert_store legacy migrate read failed: %s", e)
        return
    try:
        for day, lines in by_day.items():
            if not day:
                continue
            p = base / f"{day}.jsonl"
            with p.open("a", encoding="utf-8") as f:
                f.writelines(lines)
        lp.unlink()
        logger.info("alert_store: 旧 alerts.jsonl 已迁移到按日文件 (%s 天)", len(by_day))
    except Exception as e:
        logger.warning("alert_store legacy migrate write failed: %s", e)


def _rotate_locked(data_dir: Path) -> None:
    """(调用方需持锁) 按日轮转:
      1. 迁移旧单文件
      2. 超 RETENTION_DAYS 的热文件 gzip 进 archive/ 并删除原文件
      3. 当日文件超 MAX_RECORDS 截断保留最新
      4. 超 ARCHIVE_DAYS 的归档删除
    """
    base = _base(data_dir)
    try:
        base.mkdir(parents=True, exist_ok=True)
    except Exception:
        return
    _migrate_legacy_locked(data_dir)
    today = date.today()
    try:
        for f in base.glob(f"{_FILE_PREFIX}*.jsonl"):
            try:
                d = date.fromisoformat(f.stem)
            except ValueError:
                continue
            age = (today - d).days
            if age <= MAX_DAYS:
                continue
            # 压缩归档
            arch = _archive_dir(data_dir)
            arch.mkdir(parents=True, exist_ok=True)
            gz = arch / (f.stem + ".jsonl.gz")
            try:
                with f.open("rb") as src, gzip.GzipFile(filename=str(gz), mode="wb", mtime=0) as dst:
                    dst.write(src.read())
                f.unlink()
            except Exception as e:
                logger.warning("alert_store archive %s failed: %s", f.name, e)
    except Exception as e:
        logger.warning("alert_store rotate scan failed: %s", e)
    # 归档超期清理
    try:
        arch_dir = _archive_dir(data_dir)
        if arch_dir.exists():
            for gz in arch_dir.glob("*.jsonl.gz"):
                try:
                    d = date.fromisoformat(gz.stem[:10])
                    if (today - d).days > ARCHIVE_DAYS:
                        gz.unlink()
                except ValueError:
                    continue
    except Exception as e:
        logger.warning("alert_store archive cleanup failed: %s", e)
    # 当日文件超上限截断 (保留最新)
    try:
        tp = _today_path(data_dir)
        if tp.exists() and sum(1 for _ in tp.open("r", encoding="utf-8")) > MAX_RECORDS:
            with tp.open("r", encoding="utf-8") as f:
                rows = [line for line in f if line.strip()]
            if len(rows) > MAX_RECORDS:
                rows = rows[-MAX_RECORDS:]
                with tp.open("w", encoding="utf-8") as f:
                    f.writelines(rows)
    except Exception as e:
        logger.warning("alert_store daily cap failed: %s", e)


def append(data_dir: Path, event: dict) -> None:
    """追加一条触发记录。event 应含 ts(毫秒)、rule_id、source 等字段。"""
    line = json.dumps(event, ensure_ascii=False)
    with _lock:
        p = _today_path(data_dir)
        try:
            p.parent.mkdir(parents=True, exist_ok=True)
            with p.open("a", encoding="utf-8") as f:
                f.write(line + "\n")
        except Exception as e:
            logger.warning("alert_store append failed: %s", e)
            return
        global _write_count
        _write_count += 1
        if _write_count >= PRUNE_EVERY:
            _write_count = 0
            _rotate_locked(data_dir)
    _publish_events([event])


def append_many(data_dir: Path, events: list[dict]) -> None:
    """批量追加。"""
    if not events:
        return
    with _lock:
        p = _today_path(data_dir)
        try:
            p.parent.mkdir(parents=True, exist_ok=True)
            with p.open("a", encoding="utf-8") as f:
                for ev in events:
                    f.write(json.dumps(ev, ensure_ascii=False) + "\n")
        except Exception as e:
            logger.warning("alert_store append_many failed: %s", e)
            return
        global _write_count
        _write_count += len(events)
        if _write_count >= PRUNE_EVERY:
            _write_count = 0
            _rotate_locked(data_dir)
    _publish_events(events)


def _publish_events(events: list[dict]) -> None:
    """落盘成功后广播到事件总线 (SSE 出口); 广播失败不影响落盘。"""
    try:
        from app.services.events import bus

        for ev in events:
            bus.publish("alert", ev, scope="read:analysis")
    except Exception:  # noqa: BLE001 — 事件通道绝不反噬主流程
        logger.debug("alert 事件广播失败 (忽略)", exc_info=True)


def _iter_hot_files(data_dir: Path):
    """产出热数据文件: 旧单文件(未迁移前兼容) + 按日文件, 按日期升序。"""
    lp = _legacy_path(data_dir)
    if lp.exists():
        yield lp
    base = _base(data_dir)
    if base.exists():
        for f in sorted(base.glob(f"{_FILE_PREFIX}*.jsonl")):
            yield f


def list_recent(
    data_dir: Path,
    days: int = MAX_DAYS,
    limit: int = MAX_RECORDS,
    source: str | None = None,
    type: str | None = None,
) -> list[dict]:
    """读取近 N 天记录,按时间倒序,支持按 source/type 过滤。

    按文件名日期定位(只读近 days 天的文件), 不读归档; 持锁防并发重写。
    """
    import time
    cutoff = (time.time() - days * 86400) * 1000  # 毫秒
    out: list[dict] = []
    try:
        with _lock:
            for f in _iter_hot_files(data_dir):
                # 按文件名日期跳过 (旧单文件不跳过, 靠 ts 过滤)
                try:
                    fday = date.fromisoformat(f.stem)
                    if (date.today() - fday).days > days:
                        continue
                except ValueError:
                    pass
                try:
                    with f.open("r", encoding="utf-8") as fh:
                        for line in fh:
                            line = line.strip()
                            if not line:
                                continue
                            try:
                                ev = json.loads(line)
                            except Exception:
                                continue
                            if ev.get("ts", 0) < cutoff:
                                continue
                            if source and ev.get("source") != source:
                                continue
                            if type and ev.get("type") != type:
                                continue
                            out.append(ev)
                except Exception:
                    continue
    except Exception as e:
        logger.warning("alert_store read failed: %s", e)
        return []
    out.sort(key=lambda x: x.get("ts", 0), reverse=True)
    return out[:limit]


def clear(data_dir: Path) -> int:
    """清空热数据记录,返回清除的条数。归档(历史审计)不受影响。"""
    with _lock:
        count = 0
        for f in list(_iter_hot_files(data_dir)):
            try:
                with f.open("r", encoding="utf-8") as fh:
                    count += sum(1 for line in fh if line.strip())
                f.unlink()
            except Exception:
                continue
        return count


def delete_one(data_dir: Path, ts: int) -> bool:
    """删除指定 ts 的单条记录,返回是否删除成功。

    JSONL 无主键, 用 ts(毫秒时间戳) 作为标识。遍历热文件, 只删第一条匹配。
    """
    with _lock:
        for f in list(_iter_hot_files(data_dir)):
            kept: list[dict] = []
            deleted = False
            try:
                with f.open("r", encoding="utf-8") as fh:
                    for line in fh:
                        line = line.strip()
                        if not line:
                            continue
                        try:
                            ev = json.loads(line)
                        except Exception:
                            continue
                        if not deleted and ev.get("ts") == ts:
                            deleted = True
                            continue
                        kept.append(ev)
            except Exception as e:
                logger.warning("alert_store delete_one read failed: %s", e)
                continue
            if deleted:
                try:
                    with f.open("w", encoding="utf-8") as fh:
                        for ev in kept:
                            fh.write(json.dumps(ev, ensure_ascii=False) + "\n")
                except Exception as e:
                    logger.warning("alert_store delete_one write failed: %s", e)
                    return False
                return True
        return False


def delete_many(data_dir: Path, ts_list: list[int]) -> int:
    """按 ts 集合批量删除热记录, 返回删除条数 (P2-3)。"""
    ts_set = set(ts_list or [])
    if not ts_set:
        return 0
    with _lock:
        deleted = 0
        for f in list(_iter_hot_files(data_dir)):
            kept: list[dict] = []
            hit = False
            try:
                with f.open("r", encoding="utf-8") as fh:
                    for line in fh:
                        line = line.strip()
                        if not line:
                            continue
                        try:
                            ev = json.loads(line)
                        except Exception:
                            continue
                        if ev.get("ts") in ts_set:
                            deleted += 1
                            hit = True
                            continue
                        kept.append(ev)
            except Exception as e:
                logger.warning("alert_store delete_many read failed: %s", e)
                continue
            if hit:
                try:
                    with f.open("w", encoding="utf-8") as fh:
                        for ev in kept:
                            fh.write(json.dumps(ev, ensure_ascii=False) + "\n")
                except Exception as e:
                    logger.warning("alert_store delete_many write failed: %s", e)
        return deleted


def delete_by_rule(data_dir: Path, rule_id: str) -> int:
    """按规则 id 删除该规则全部触发记录, 返回删除条数 (P2-3)。

    仅影响触发记录, 不影响监控规则本身。
    """
    if not rule_id:
        return 0
    with _lock:
        deleted = 0
        for f in list(_iter_hot_files(data_dir)):
            kept: list[dict] = []
            hit = False
            try:
                with f.open("r", encoding="utf-8") as fh:
                    for line in fh:
                        line = line.strip()
                        if not line:
                            continue
                        try:
                            ev = json.loads(line)
                        except Exception:
                            continue
                        if ev.get("rule_id") == rule_id:
                            deleted += 1
                            hit = True
                            continue
                        kept.append(ev)
            except Exception as e:
                logger.warning("alert_store delete_by_rule read failed: %s", e)
                continue
            if hit:
                try:
                    with f.open("w", encoding="utf-8") as fh:
                        for ev in kept:
                            fh.write(json.dumps(ev, ensure_ascii=False) + "\n")
                except Exception as e:
                    logger.warning("alert_store delete_by_rule write failed: %s", e)
        return deleted


def count(data_dir: Path) -> int:
    """返回当前热数据记录总数。持锁读, 防与整文件重写并发。"""
    with _lock:
        total = 0
        for f in _iter_hot_files(data_dir):
            try:
                with f.open("r", encoding="utf-8") as fh:
                    total += sum(1 for line in fh if line.strip())
            except Exception:
                continue
        return total
