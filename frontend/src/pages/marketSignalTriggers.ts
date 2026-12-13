// 自动生成：scripts/market_metrics/gen_signal_bands.py
// 每侧收录所有达到判定门槛（≥1.8× 基线）的档位；读数落在任一带内即可算击中。
export type SignalTrigger = {
  /** 缺省=5年分位；填写则用该 variants 的最新原始值判档（如 amount_ratio250） */
  source?: string
  bands: [number, number][]
  best: number
  mult: number
  cnt: number
}
export type SignalSides = { top?: SignalTrigger; bot?: SignalTrigger }

export const SIGNAL_TRIGGERS: Record<string, SignalSides> = {
  limit_up: { top: { bands: [[95, 100]], best: 11.5, mult: 1.91, cnt: 3 } },
  above_ma20_pct: { bot: { bands: [[0, 5]], best: 11.0, mult: 1.83, cnt: 3 } },
  max_consecutive: { top: { bands: [[95, 100]], best: 11.0, mult: 1.83, cnt: 4 } },
  erp: { top: { bands: [[5, 10], [0, 5]], best: 32.2, mult: 5.27, cnt: 3 }, bot: { bands: [[60, 80]], best: 17.2, mult: 2.81, cnt: 4 } },
  ma60_dev: { top: { bands: [[95, 100], [80, 90]], best: 12.3, mult: 2.02, cnt: 5 }, bot: { bands: [[10, 20], [5, 10], [0, 5]], best: 18.0, mult: 2.95, cnt: 2 } },
  ma250_dev: { top: { bands: [[95, 100], [80, 90]], best: 11.7, mult: 1.85, cnt: 3 }, bot: { bands: [[10, 20], [5, 10], [0, 5]], best: 31.1, mult: 4.91, cnt: 2 } },
  dd250: { top: { bands: [[95, 100]], best: 11.9, mult: 1.88, cnt: 4 }, bot: { bands: [[20, 40], [5, 10], [0, 5]], best: 26.7, mult: 4.22, cnt: 2 } },
  amount_yi: {
    top: { bands: [[95, 100]], best: 13.3, mult: 2.32, cnt: 4 },
    bot: { source: 'amount_ratio250', bands: [[0, 0.6]], best: 23.6, mult: 4.12, cnt: 4 },
  },
  avg_turnover: { top: { bands: [[95, 100]], best: 14.9, mult: 2.47, cnt: 4 } },
  ind_conc5: { bot: { bands: [[95, 100]], best: 11.2, mult: 1.86, cnt: 2 } },
  ind_dispersion: { top: { bands: [[95, 100], [90, 95]], best: 13.8, mult: 2.29, cnt: 4 } },
  tc_top5_share: {
    top: { bands: [[95, 100]], best: 17.2, mult: 2.86, cnt: 3 },
    bot: { bands: [[5, 10], [0, 5]], best: 15.9, mult: 2.65, cnt: 2 },
  },
}
