import type {
  BasketOption,
  FlowDataset,
  PeriodKey,
  WaterLevelPoint,
  WaterLevelSummary,
  WaterLevelTarget,
} from '../types/flow';
import { round } from './aggregation';

export const ALL_BASKET_OPTIONS: BasketOption[] = [
  { id: 'hs300', label: '沪深300', indexCode: '000300', dataFile: './data/hs300_flow.json' },
  { id: 'sz50', label: '上证50', indexCode: '000016', dataFile: './data/sz50_flow.json' },
  { id: 'zz500', label: '中证500', indexCode: '000905', dataFile: './data/zz500_flow.json' },
  { id: 'zz1000', label: '中证1000', indexCode: '000852', dataFile: './data/zz1000_flow.json' },
  { id: 'a500', label: '中证A500', indexCode: '000510', dataFile: './data/a500_flow.json' },
  { id: 'kc50', label: '科创50', indexCode: '000688', dataFile: './data/kc50_flow.json' },
  { id: 'cyb', label: '创业板指', indexCode: '399006', dataFile: './data/cyb_flow.json' },
];

export const WATER_LEVEL_TARGETS: WaterLevelTarget[] = [
  { key: 'basket:hs300', kind: 'basket', basketId: 'hs300', label: '沪深300', shortLabel: '沪深300' },
  { key: 'basket:sz50', kind: 'basket', basketId: 'sz50', label: '上证50', shortLabel: '上证50' },
  { key: 'basket:zz500', kind: 'basket', basketId: 'zz500', label: '中证500', shortLabel: '中证500' },
  { key: 'basket:zz1000', kind: 'basket', basketId: 'zz1000', label: '中证1000', shortLabel: '中证1000' },
  { key: 'basket:a500', kind: 'basket', basketId: 'a500', label: '中证A500', shortLabel: '中证A500' },
  { key: 'basket:kc50', kind: 'basket', basketId: 'kc50', label: '科创50', shortLabel: '科创50' },
  { key: 'basket:cyb', kind: 'basket', basketId: 'cyb', label: '创业板指', shortLabel: '创业板指' },
  {
    key: 'etf:510300',
    kind: 'single_etf',
    basketId: 'hs300',
    etfCode: '510300',
    label: '沪深300ETF华泰柏瑞',
    shortLabel: '沪深300ETF华泰柏瑞',
  },
  {
    key: 'etf:510310',
    kind: 'single_etf',
    basketId: 'hs300',
    etfCode: '510310',
    label: '沪深300ETF易方达',
    shortLabel: '沪深300ETF易方达',
  },
  {
    key: 'etf:510330',
    kind: 'single_etf',
    basketId: 'hs300',
    etfCode: '510330',
    label: '沪深300ETF华夏',
    shortLabel: '沪深300ETF华夏',
  },
  {
    key: 'etf:510050',
    kind: 'single_etf',
    basketId: 'sz50',
    etfCode: '510050',
    label: '上证50ETF华夏',
    shortLabel: '上证50ETF华夏',
  },
];

export const WATER_LEVEL_PERIOD_OPTIONS: Array<{ key: PeriodKey; label: string }> = [
  { key: 'day', label: '日' },
  { key: 'week', label: '周' },
  { key: 'month', label: '月' },
  { key: 'quarter', label: '季' },
  { key: 'year', label: '年' },
];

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
 * 筹码水位是“存量”指标：切换周/月/季/年周期时，严格取该周期最后一个交易日的期末值（LAST），
 * 绝对不做求和（SUM），避免把存量份额错误累加。
 */
export function aggregateWaterLevelSeries(
  series: WaterLevelPoint[],
  period: PeriodKey
): WaterLevelPoint[] {
  if (!series.length || period === 'day') return series;

  const bucketLast = new Map<string, WaterLevelPoint>();
  const order: string[] = [];

  for (const pt of series) {
    const key = getBucketKey(pt.date, period);
    if (!bucketLast.has(key)) {
      order.push(key);
    }
    // 持续覆盖为同一周期的最后一天（LAST）
    bucketLast.set(key, pt);
  }

  return order.map((key) => bucketLast.get(key)!);
}

/**
 * 从篮子 JSON 提取宽基合计或单只核心 ETF 的标准化复权份额与水位序列
 */
export function extractWaterLevelData(
  dataset: FlowDataset,
  target: WaterLevelTarget,
  baseDateConfig = '2023-10-23'
): { summary: WaterLevelSummary; series: WaterLevelPoint[] } | null {
  if (!dataset.records.length) return null;

  if (target.kind === 'basket' && dataset.summary && dataset.water_level_series?.length) {
    return {
      summary: {
        ...dataset.summary,
        label: target.label,
        is_single_etf: false,
      },
      series: dataset.water_level_series,
    };
  }

  // 计算单只 ETF 或兜底计算宽基合计的标准化复权份额
  const rawPoints: Array<{ date: string; shares: number }> = [];
  for (const rec of dataset.records) {
    const divisor = rec.index.close > 0 ? rec.index.close / 1000 : 1;
    if (target.kind === 'single_etf' && target.etfCode) {
      const found = rec.etfs.find((e) => e.code === target.etfCode);
      if (!found) continue;
      const std =
        typeof found.standardized_shares === 'number'
          ? found.standardized_shares
          : (found.shares * found.close) / 10000 / divisor;
      rawPoints.push({ date: rec.date, shares: round(std, 2) });
    } else {
      let totalAumYi = 0;
      for (const etf of rec.etfs) {
        totalAumYi += (etf.shares * etf.close) / 10000;
      }
      rawPoints.push({ date: rec.date, shares: round(totalAumYi / divisor, 2) });
    }
  }

  if (!rawPoints.length) return null;

  let maxPt = rawPoints[0];
  for (const pt of rawPoints) {
    if (pt.shares > maxPt.shares) maxPt = pt;
  }
  const maxShares = maxPt.shares > 0 ? maxPt.shares : 1;

  let basePt = rawPoints[0];
  for (const pt of rawPoints) {
    if (pt.date >= baseDateConfig) {
      basePt = pt;
      break;
    }
  }

  const denomInc = maxShares - basePt.shares;
  const series: WaterLevelPoint[] = rawPoints.map((pt) => {
    const absWl = round((pt.shares / maxShares) * 100, 2);
    const incWl =
      denomInc > 1e-6 ? round(((pt.shares - basePt.shares) / denomInc) * 100, 2) : absWl;
    return {
      date: pt.date,
      standardized_shares: pt.shares,
      water_level: absWl,
      incremental_water_level: incWl,
    };
  });

  const latest = series[series.length - 1];
  const summary: WaterLevelSummary = {
    basket_id: target.basketId,
    label: target.label,
    member_count: target.kind === 'single_etf' ? 1 : dataset.meta.etfs.length,
    trading_days: series.length,
    current_shares: latest.standardized_shares,
    current_date: latest.date,
    max_shares: round(maxShares, 2),
    max_date: maxPt.date,
    current_water_level: latest.water_level,
    base_date_config: baseDateConfig,
    actual_base_date: basePt.date,
    base_shares: round(basePt.shares, 2),
    current_incremental_water_level: latest.incremental_water_level,
    is_single_etf: target.kind === 'single_etf',
    etf_code: target.etfCode,
  };

  return { summary, series };
}
