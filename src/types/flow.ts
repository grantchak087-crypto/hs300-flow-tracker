export type BasketId = 'hs300' | 'kc50' | 'cyb' | 'a500';

export interface BasketOption {
  id: BasketId;
  label: string;
  indexCode: string;
  dataFile: string;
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
  shares: number;        // 总份额（万份）
  share_change: number;  // 份额变动（万份）
  net_flow: number;      // 估算净流入（亿元）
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

export interface FlowDatasetMeta {
  basket_id: string;
  basket_name: string;
  index_code: string;
  index_name: string;
  updated_at: string;
  latest_date: string;
  is_sample_data?: boolean;
  trading_days: number;
  etfs: EtfMeta[];
}

export interface FlowDataset {
  meta: FlowDatasetMeta;
  records: DailyFlowRecord[];
}

export interface AggregatedBar {
  key: string;           // 周期标识，用于 X 轴显示
  label: string;         // 展示标签（如 2026-12-25 / 2026-W52 / 2026-12 / 2026-Q4 / 2026）
  startDate: string;
  endDate: string;
  tradingDays: number;
  open: number;
  high: number;
  low: number;
  close: number;
  pctChg: number;
  volume: number;
  totalNetFlow: number;  // 周期内累计净流入（亿元）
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
