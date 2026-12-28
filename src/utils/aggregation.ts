import type {
  AggregatedBar,
  DailyFlowRecord,
  EtfDailyRecord,
  PeriodKey,
  VisibleRangeSummary,
} from '../types/flow';

export const PERIOD_OPTIONS: Array<{ key: PeriodKey; label: string }> = [
  { key: 'day', label: '日K' },
  { key: 'week', label: '周K' },
  { key: 'month', label: '月K' },
  { key: 'quarter', label: '季K' },
  { key: 'year', label: '年K' },
];

/**
 * 计算 ISO 周编号（周一为每周第一天，贴合 A 股交易周习惯）
 */
function getIsoWeekKey(dateStr: string): string {
  const [y, m, d] = dateStr.split('-').map(Number);
  const dt = new Date(Date.UTC(y, m - 1, d));
  const dayNum = dt.getUTCDay() || 7;
  dt.setUTCDate(dt.getUTCDate() + 4 - dayNum);
  const yearStart = new Date(Date.UTC(dt.getUTCFullYear(), 0, 1));
  const weekNo = Math.ceil(((dt.getTime() - yearStart.getTime()) / 86400000 + 1) / 7);
  return `${dt.getUTCFullYear()}-W${String(weekNo).padStart(2, '0')}`;
}

function getBucketKey(dateStr: string, period: PeriodKey): string {
  if (period === 'day') return dateStr;
  if (period === 'week') return getIsoWeekKey(dateStr);
  const year = dateStr.slice(0, 4);
  const month = Number(dateStr.slice(5, 7));
  if (period === 'month') return dateStr.slice(0, 7);
  if (period === 'quarter') {
    const q = Math.floor((month - 1) / 3) + 1;
    return `${year}-Q${q}`;
  }
  return year;
}

/**
 * 按周期（日/周/月/季/年）聚合 K 线与资金净流入柱状图，同时聚合单只 ETF 的周期变动
 */
export function aggregateRecords(
  records: DailyFlowRecord[],
  period: PeriodKey
): AggregatedBar[] {
  if (!records.length) return [];

  if (period === 'day') {
    return records.map((r) => ({
      key: r.date,
      label: r.date,
      startDate: r.date,
      endDate: r.date,
      tradingDays: 1,
      open: r.index.open,
      high: r.index.high,
      low: r.index.low,
      close: r.index.close,
      pctChg: r.index.pct_chg,
      volume: r.index.volume,
      totalNetFlow: r.total_net_flow,
      hasAnomaly: r.has_anomaly,
      etfs: r.etfs,
    }));
  }

  const buckets = new Map<string, DailyFlowRecord[]>();
  const order: string[] = [];
  for (const rec of records) {
    const key = getBucketKey(rec.date, period);
    const list = buckets.get(key);
    if (list) {
      list.push(rec);
    } else {
      buckets.set(key, [rec]);
      order.push(key);
    }
  }

  const bars: AggregatedBar[] = [];
  let prevBarClose: number | null = null;

  for (const key of order) {
    const group = buckets.get(key)!;
    const first = group[0];
    const last = group[group.length - 1];

    let high = -Infinity;
    let low = Infinity;
    let volume = 0;
    let totalNetFlow = 0;
    let hasAnomaly = false;

    const etfMap = new Map<string, EtfDailyRecord>();

    for (const day of group) {
      if (day.index.high > high) high = day.index.high;
      if (day.index.low < low) low = day.index.low;
      volume += day.index.volume;
      totalNetFlow += day.total_net_flow;
      if (day.has_anomaly) hasAnomaly = true;

      for (const etf of day.etfs) {
        const existing = etfMap.get(etf.code);
        if (!existing) {
          etfMap.set(etf.code, { ...etf });
        } else {
          existing.close = etf.close;
          existing.shares = etf.shares;
          existing.share_change = round(existing.share_change + etf.share_change, 2);
          existing.net_flow = round(existing.net_flow + etf.net_flow, 4);
          if (etf.anomaly) {
            existing.anomaly = true;
            existing.anomaly_reason = etf.anomaly_reason || existing.anomaly_reason;
          }
        }
      }
    }

    const baseClose = prevBarClose ?? first.index.open;
    const pctChg = baseClose > 0 ? round(((last.index.close - baseClose) / baseClose) * 100, 2) : 0;
    prevBarClose = last.index.close;

    bars.push({
      key,
      label: period === 'week' ? last.date : key,
      startDate: first.date,
      endDate: last.date,
      tradingDays: group.length,
      open: first.index.open,
      high,
      low,
      close: last.index.close,
      pctChg,
      volume,
      totalNetFlow: round(totalNetFlow, 4),
      hasAnomaly,
      etfs: Array.from(etfMap.values()),
    });
  }

  return bars;
}

/**
 * 计算简单移动平均线（SMA）
 */
export function calculateMA(bars: AggregatedBar[], window: number): Array<number | null> {
  const result: Array<number | null> = new Array(bars.length).fill(null);
  if (window <= 0 || bars.length < window) return result;

  let sum = 0;
  for (let i = 0; i < bars.length; i++) {
    sum += bars[i].close;
    if (i >= window) {
      sum -= bars[i - window].close;
    }
    if (i >= window - 1) {
      result[i] = round(sum / window, 2);
    }
  }
  return result;
}

/**
 * 计算近 N 日累计净流入（基于原始日度数据）
 */
export function sumRecentDaysFlow(records: DailyFlowRecord[], days: number): number {
  if (!records.length) return 0;
  const slice = records.slice(-days);
  return round(
    slice.reduce((acc, item) => acc + item.total_net_flow, 0),
    2
  );
}

/**
 * 根据 ECharts dataZoom 的可见起止索引，实时重算当前图表可见区间的累计净流入
 */
export function calculateVisibleRangeSummary(
  bars: AggregatedBar[],
  startIndex: number,
  endIndex: number
): VisibleRangeSummary | null {
  if (!bars.length) return null;
  const s = Math.max(0, Math.min(bars.length - 1, Math.floor(startIndex)));
  const e = Math.max(s, Math.min(bars.length - 1, Math.ceil(endIndex)));

  let cumulativeFlow = 0;
  let tradingDays = 0;
  for (let i = s; i <= e; i++) {
    cumulativeFlow += bars[i].totalNetFlow;
    tradingDays += bars[i].tradingDays;
  }

  const firstBar = bars[s];
  const lastBar = bars[e];
  const basePrice = s > 0 ? bars[s - 1].close : firstBar.open;
  const indexReturnPct =
    basePrice > 0 ? round(((lastBar.close - basePrice) / basePrice) * 100, 2) : 0;

  return {
    startIndex: s,
    endIndex: e,
    startDate: firstBar.startDate,
    endDate: lastBar.endDate,
    barCount: e - s + 1,
    tradingDays,
    cumulativeFlow: round(cumulativeFlow, 2),
    indexReturnPct,
  };
}

export function round(val: number, digits = 2): number {
  const factor = 10 ** digits;
  return Math.round(val * factor) / factor;
}

export function formatSignedFlow(val: number, digits = 2): string {
  const fixed = Math.abs(val).toFixed(digits);
  if (val > 0.00005) return `+${fixed}`;
  if (val < -0.00005) return `-${fixed}`;
  return `0.${'0'.repeat(digits)}`;
}

export function formatSignedPct(val: number): string {
  const fixed = Math.abs(val).toFixed(2);
  if (val > 0.0001) return `+${fixed}%`;
  if (val < -0.0001) return `-${fixed}%`;
  return `0.00%`;
}

export function formatSharesYi(sharesWan: number): string {
  const yi = sharesWan / 10000;
  return `${yi.toFixed(1)}亿`;
}

export function formatShareChangeWan(changeWan: number): string {
  const abs = Math.abs(changeWan);
  const formatted = abs >= 10000 ? `${(abs / 10000).toFixed(2)}亿` : `${abs.toFixed(0)}万`;
  if (changeWan > 0.01) return `+${formatted}`;
  if (changeWan < -0.01) return `-${formatted}`;
  return '0万';
}

export function formatShortDate(dateStr: string): string {
  return dateStr.length === 10 ? dateStr.slice(5) : dateStr;
}
