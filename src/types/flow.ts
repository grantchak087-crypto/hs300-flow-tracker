export type BasketId = 'hs300' | 'sz50' | 'zz500' | 'zz1000' | 'a500' | 'kc50' | 'cyb';

export type AppViewTab = 'overview' | 'flow' | 'water-level' | 'market';

export type WaterLevelMode = 'absolute' | 'incremental';

export type QuickRangeKey = '1m' | '3m' | '1y' | 'since_base' | 'all';

export type MarketEtfCategory =
  | 'broad'
  | 'sector'
  | 'cross_border'
  | 'commodity'
  | 'bond_money';

export interface MarketCategorySummary {
  label: string;
  count: number;
  flow_1d: number;
  flow_5d: number;
  flow_20d: number;
  aum: number;
}

export interface MarketEtfItem {
  c: string; // code
  n: string; // name
  x: 'SH' | 'SZ'; // exchange
  cat: MarketEtfCategory;
  p: number; // latest close
  chg: number; // pct_chg %
  sh: number; // shares (万份)
  aum: number; // 亿元
  f1: number; // 1d net flow (亿元)
  f5: number; // 5d net flow (亿元)
  f20: number; // 20d net flow (亿元)
  st: number; // streak days (+inflow / -outflow)
  rf: number[]; // recent 10d daily flows (亿元)
}

export interface MarketRankDataset {
  meta: {
    updated_at: string;
    latest_date: string;
    total_etfs: number;
    dates: string[];
  };
  summary: {
    total_flow_1d: number;
    total_flow_5d: number;
    total_flow_20d: number;
    inflow_count: number;
    outflow_count: number;
    by_category: Record<MarketEtfCategory, MarketCategorySummary>;
  };
  etfs: MarketEtfItem[];
}

export interface FlowSignalInfo {
  percentile1y: number;
  streak: number;
  level: 'strong_buy' | 'buy' | 'neutral' | 'sell' | 'strong_sell';
  badgeText: string;
  detailText: string;
}

export interface BasketOption {
  id: BasketId;
  label: string;
  indexCode: string;
  dataFile: string;
}

export interface WaterLevelTarget {
  key: string;
  kind: 'basket' | 'single_etf';
  basketId: BasketId;
  etfCode?: string;
  label: string;
  shortLabel: string;
}

export type PeriodKey = 'day' | 'week' | 'month' | 'quarter' | 'year';

export type ThemeMode = 'dark' | 'light';

export interface EtfMeta {
  code: string;
  name: string;
  short_name: string;
  exchange: 'SH' | 'SZ';
}

export interface EtfDailyRecord {
  code: string;
  name: string;
  short_name?: string;
  close: number;
  shares: number;                // 总份额（万份）
  share_change: number;          // 份额变动（万份）
  net_flow: number;              // 估算净流入（亿元）
  standardized_shares?: number;  // 标准化复权份额（亿份）
  anomaly: boolean;
  anomaly_reason: string | null;
}

export interface IndexOhlcv {
  open: number;
  high: number;
  low: number;
  close: number;
  pct_chg: number;
  volume: number;
}

export interface DailyFlowRecord {
  date: string; // YYYY-MM-DD
  index: IndexOhlcv;
  total_net_flow: number; // 亿元
  has_anomaly: boolean;
  etfs: EtfDailyRecord[];
}

export interface WaterLevelPoint {
  date: string;
  standardized_shares: number;     // 亿份
  water_level: number;             // 绝对水位 %
  incremental_water_level: number; // 去底仓增量水位 %
}

export interface WaterLevelSummary {
  basket_id: string;
  label: string;
  member_count: number;
  trading_days: number;
  current_shares: number;
  current_date: string;
  max_shares: number;
  max_date: string;
  current_water_level: number;
  base_date_config: string;
  actual_base_date: string;
  base_shares: number;
  current_incremental_water_level: number;
  is_single_etf?: boolean;
  etf_code?: string;
}

export interface FlowDatasetMeta {
  basket_id: string;
  basket_name: string;
  index_code: string;
  index_name: string;
  updated_at: string;
  latest_date: string;
  is_sample_data?: boolean;
  trading_days: number;
  szse_history_source?: string | null;
  szse_daily_start_date?: string | null;
  etfs: EtfMeta[];
}

export interface FlowDataset {
  meta: FlowDatasetMeta;
  summary?: WaterLevelSummary;
  water_level_series?: WaterLevelPoint[];
  records: DailyFlowRecord[];
}

export interface AggregatedBar {
  key: string;
  label: string;
  startDate: string;
  endDate: string;
  tradingDays: number;
  open: number;
  high: number;
  low: number;
  close: number;
  pctChg: number;
  volume: number;
  totalNetFlow: number;
  hasAnomaly: boolean;
  etfs: EtfDailyRecord[];
}

export interface VisibleRangeSummary {
  startIndex: number;
  endIndex: number;
  startDate: string;
  endDate: string;
  barCount: number;
  tradingDays: number;
  cumulativeFlow: number;
  indexReturnPct: number;
}

export interface MaVisibility {
  ma30: boolean;
  ma60: boolean;
  ma250: boolean;
}
