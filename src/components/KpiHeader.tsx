import React, { useMemo } from 'react';
import { Activity } from 'lucide-react';
import type { DailyFlowRecord, VisibleRangeSummary } from '../types/flow';
import {
  formatShortDate,
  formatSignedFlow,
  formatSignedPct,
  sumRecentDaysFlow,
} from '../utils/aggregation';
import { computeFlowSignal } from '../utils/signals';

interface KpiHeaderProps {
  records: DailyFlowRecord[];
  visibleRange: VisibleRangeSummary | null;
  indexName: string;
}

function getFlowColorClass(val: number): string {
  if (val > 0.0001) return 'text-up';
  if (val < -0.0001) return 'text-down';
  return 'text-neutral';
}

export const KpiHeader: React.FC<KpiHeaderProps> = ({
  records,
  visibleRange,
  indexName,
}) => {
  const signal = useMemo(() => computeFlowSignal(records), [records]);
  const latest = records[records.length - 1];
  if (!latest) return null;

  const flow5d = sumRecentDaysFlow(records, 5);
  const flow20d = sumRecentDaysFlow(records, 20);
  const dynamicFlow = visibleRange ? visibleRange.cumulativeFlow : latest.total_net_flow;

  return (
    <div className="kpi-wrapper">
      {signal && (
        <div
          className={`signal-strip signal-strip--${signal.level}`}
          id="flow-signal-strip"
          role="status"
        >
          <div className="signal-strip-left">
            <Activity size={14} />
            <span className="signal-strip-badge">{signal.badgeText}</span>
          </div>
          <span className="signal-strip-detail mono">{signal.detailText}</span>
        </div>
      )}

      <section className="kpi-grid" aria-label="核心资金流向指标">
        {/* 当日净流入 */}
        <article className="kpi-card" id="kpi-latest-flow">
          <div className="kpi-label-row">
            <span className="kpi-label">当日净流入</span>
            <span className="kpi-tag mono">{formatShortDate(latest.date)}</span>
          </div>
          <div className="kpi-value-row">
            <span className={`kpi-value mono ${getFlowColorClass(latest.total_net_flow)}`}>
              {formatSignedFlow(latest.total_net_flow)}
            </span>
            <span className="kpi-unit">亿元</span>
          </div>
          <div className="kpi-sub mono">
            {indexName} {latest.index.close.toFixed(2)}{' '}
            <span className={getFlowColorClass(latest.index.pct_chg)}>
              {formatSignedPct(latest.index.pct_chg)}
            </span>
          </div>
        </article>

        {/* 当前图表可见区间动态累计 */}
        <article className="kpi-card kpi-card--dynamic" id="kpi-visible-range-flow">
          <div className="kpi-label-row">
            <span className="kpi-label">可见区间累计</span>
            <span className="kpi-tag mono">
              {visibleRange ? `${visibleRange.tradingDays}日` : '--'}
            </span>
          </div>
          <div className="kpi-value-row">
            <span className={`kpi-value mono ${getFlowColorClass(dynamicFlow)}`}>
              {formatSignedFlow(dynamicFlow)}
            </span>
            <span className="kpi-unit">亿元</span>
          </div>
          <div className="kpi-sub mono">
            {visibleRange
              ? `${formatShortDate(visibleRange.startDate)}~${formatShortDate(visibleRange.endDate)}`
              : '缩放图表实时重算'}
          </div>
        </article>

        {/* 近5日累计 */}
        <article className="kpi-card" id="kpi-5d-flow">
          <div className="kpi-label-row">
            <span className="kpi-label">近5日累计</span>
            <span className="kpi-tag">短期</span>
          </div>
          <div className="kpi-value-row">
            <span className={`kpi-value mono ${getFlowColorClass(flow5d)}`}>
              {formatSignedFlow(flow5d)}
            </span>
            <span className="kpi-unit">亿元</span>
          </div>
          <div className="kpi-sub">近5个交易日合计</div>
        </article>

        {/* 近20日累计 */}
        <article className="kpi-card" id="kpi-20d-flow">
          <div className="kpi-label-row">
            <span className="kpi-label">近20日累计</span>
            <span className="kpi-tag">月度</span>
          </div>
          <div className="kpi-value-row">
            <span className={`kpi-value mono ${getFlowColorClass(flow20d)}`}>
              {formatSignedFlow(flow20d)}
            </span>
            <span className="kpi-unit">亿元</span>
          </div>
          <div className="kpi-sub">近20个交易日合计</div>
        </article>
      </section>
    </div>
  );
};
