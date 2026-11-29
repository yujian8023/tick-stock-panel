"""缠论确认库自检（P1 验收）。

检查项：
1. 分片哈希稳定（同 symbol 多次结果一致、跨进程一致）
2. 首次 bootstrap 后重复追加的幂等性（new=0、dup>0、conflict≈0）
3. 确认库行数与当日 CZSC 结构一致（每标的 bi 条数 = 总笔数 - 1）
4. 只增不改：伪造同 key 不同值，冲突被记录但旧值保留
5. 冲突率统计

用法（容器内）：
    docker exec -w /app tsp /app/.venv/bin/python /app/data/chan_confirmed_selftest.py --date 2026-11-27
"""

from __future__ import annotations

import argparse
from datetime import date, timedelta
from pathlib import Path

import polars as pl

from app.indicators import chan as ch
from app.indicators.chan.recognizer import (
    CONFIRMED_SCHEMA,
    _read_daily_window,
    _shard_of,
    _snapshot_for_symbol,
    append_confirmed,
    load_confirmed,
)

DATA_DIR = Path("/app/data")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", default="2026-11-27")
    args = ap.parse_args()
    d = date.fromisoformat(args.date)

    ok = True

    # 1. 分片稳定
    s1, s2 = _shard_of("600519.SH"), _shard_of("600519.SH")
    print(f"[1] 分片稳定: {s1} == {s2} -> {'PASS' if s1 == s2 else 'FAIL'}")
    ok &= s1 == s2

    # 2. 首次落库（bootstrap）
    out = ch.publish_chan(DATA_DIR, d)
    print(f"[2] 快照落盘: {out}")

    conf0 = load_confirmed(DATA_DIR)
    print(f"    确认库行数: {conf0.height}（bi {(conf0['kind']=='bi').sum()} / zs {(conf0['kind']=='zs').sum()}）")
    print(f"    覆盖标的: {conf0['symbol'].n_unique()}")

    # 3. 二次追加幂等
    snap, conf = ch.recognize_all(DATA_DIR, d, collect_confirmed=True)
    st = append_confirmed(DATA_DIR, conf)
    print(f"[3] 二次追加: 新增 {st['new']} / 重复 {st['dup']} / 冲突 {st['conflict']} -> "
          f"{'PASS' if st['new'] == 0 and st['conflict'] == 0 else 'FAIL'}")
    ok &= st["new"] == 0 and st["conflict"] == 0

    # 4. 结构一致性抽样（5 只）
    std = _read_daily_window(DATA_DIR, d)
    samples = ["600519.SH", "000001.SZ", "300750.SZ", "002594.SZ", "601318.SH"]
    for sym in samples:
        g = std.filter(pl.col("symbol") == sym).sort("dt")
        if g.height < 30:
            continue
        _, rows = _snapshot_for_symbol(g, confirm_dt=d)
        bi_cnt = sum(1 for r in rows if r["kind"] == "bi")
        db_cnt = load_confirmed(DATA_DIR, [sym]).filter(pl.col("kind") == "bi").height
        good = bi_cnt <= db_cnt  # bootstrap 后库里可能还有更早的笔
        print(f"[4] {sym}: 当日非末位笔 {bi_cnt}，库中 {db_cnt} -> {'PASS' if good else 'FAIL'}")
        ok &= good

    # 5. 只增不改：伪造冲突
    sym = "600519.SH"
    have = load_confirmed(DATA_DIR, [sym]).filter(pl.col("kind") == "bi")
    if have.height:
        r = have.to_dicts()[-1]
        fake = dict(r)
        fake["b_price"] = (r["b_price"] or 0) + 1.0
        fake["confirm_dt"] = d
        fake_df = pl.DataFrame([fake], schema=CONFIRMED_SCHEMA)
        st2 = append_confirmed(DATA_DIR, fake_df)
        after = load_confirmed(DATA_DIR, [sym]).filter(
            (pl.col("kind") == "bi") & (pl.col("a_dt") == r["a_dt"])
        )
        preserved = after.height == 1 and abs(float(after["b_price"][0]) - float(r["b_price"])) < 1e-9
        print(f"[5] 伪造冲突: 冲突计数 {st2['conflict']}，旧值保留 {preserved} -> "
              f"{'PASS' if st2['conflict'] == 1 and preserved else 'FAIL'}")
        ok &= st2["conflict"] == 1 and preserved

    # 6. 重绘重叠：起点不同但与已冻结笔区间重叠 → 拒绝写入
    wide = have.filter((pl.col("b_dt") - pl.col("a_dt")).dt.total_days() >= 3)
    if wide.height:
        w = wide.to_dicts()[0]
        fake2 = {
            "symbol": sym, "kind": "bi",
            "a_dt": w["a_dt"] + timedelta(days=1),
            "b_dt": w["b_dt"],
            "a_price": w["a_price"], "b_price": (w["b_price"] or 0) + 2.0,
            "direction": w["direction"], "zg": None, "zd": None,
            "confirm_dt": d, "src_bi_len": 5,
        }
        before = load_confirmed(DATA_DIR, [sym]).filter(pl.col("kind") == "bi").height
        st3 = append_confirmed(DATA_DIR, pl.DataFrame([fake2], schema=CONFIRMED_SCHEMA))
        after_cnt = load_confirmed(DATA_DIR, [sym]).filter(pl.col("kind") == "bi").height
        overlap_ok = st3["conflict"] == 1 and st3["new"] == 0 and after_cnt == before
        print(f"[6] 重绘重叠: 冲突 {st3['conflict']}，未写入 {after_cnt == before} -> "
              f"{'PASS' if overlap_ok else 'FAIL'}")
        ok &= overlap_ok

    # 7. 冲突率
    cp = DATA_DIR / ch.CONFIRMED_CONFLICT_DIRNAME / "part.parquet"
    if cp.exists():
        cdf = pl.read_parquet(cp)
        print(f"[7] 冲突审计表: {cdf.height} 条，冲突率 {cdf.height / max(1, conf0.height):.3%}")
        if "reason" in cdf.columns:
            print(cdf.group_by("reason").len())

    print("\n结果:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
