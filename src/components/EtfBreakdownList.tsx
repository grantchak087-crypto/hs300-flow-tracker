import React, { useState } from 'react';
import { ChevronDown, ChevronUp, Star } from 'lucide-react';
import type { AggregatedBar, PeriodKey } from '../types/flow';
import {
  formatShareChangeWan,
  formatSharesYi,
  formatSignedFlow,
} from '../utils/aggregation';

interface EtfBreakdownListProps {
  bar: AggregatedBar | undefined;
  period: PeriodKey;
  watchlist?: string[];
  onToggleWatch?: (code: string) => void;
}

const DEFAULT_VISIBLE_COUNT = 8;

export const EtfBreakdownList: React.FC<EtfBreakdownListProps> = ({
  bar,
  period,
  watchlist = [],
  onToggleWatch,
}) => {
  const [expanded, setExpanded] = useState(false);

  if (!bar) return null;

  const sortedEtfs = [...bar.etfs].sort(
    (a, b) => Math.abs(b.net_flow) - Math.abs(a.net_flow)
  );
  const hasMore = sortedEtfs.length > DEFAULT_VISIBLE_COUNT;
  const visibleEtfs = expanded ? sortedEtfs : sortedEtfs.slice(0, DEFAULT_VISIBLE_COUNT);

  const maxAbsFlow = Math.max(
    0.01,
    ...sortedEtfs.map((item) => Math.abs(item.net_flow))
  );
  const anomalyEtfs = sortedEtfs.filter((item) => item.anomaly);

  const periodSuffix =
    period === 'day'
      ? bar.label
      : `${bar.label}（${bar.startDate} ~ ${bar.endDate}，共${bar.tradingDays}日）`;

  return (
    <section className="panel-card" aria-label="篮子成分ETF资金流向拆解" id="etf-breakdown-section">
      <div className="section-header">
        <div className="section-title-group">
          <h2 className="section-title">全市场成分 ETF 拆解（{sortedEtfs.length}只）</h2>
          <span className="section-date mono">{periodSuffix}</span>
        </div>
        <span
          className={`section-total-pill mono ${
            bar.totalNetFlow >= 0 ? 'section-total-pill--up' : 'section-total-pill--down'
          }`}
        >
          合计 {formatSignedFlow(bar.totalNetFlow)} 亿
        </span>
      </div>

      {anomalyEtfs.length > 0 && (
        <div className="anomaly-banner" role="status">
          异常保护已触发：
          {anomalyEtfs
            .map((e) => `${e.code}(${e.anomaly_reason || '份额与价格异常折算，已平滑处理'})`)
            .join('；')}
        </div>
      )}

      <div className="etf-list-head" aria-hidden="true">
        <span>ETF / 代码</span>
        <span>总份额</span>
        <span>份额变动</span>
        <span>估算净流入</span>
      </div>

      <div role="list">
        {visibleEtfs.map((etf) => {
          const isUp = etf.net_flow >= 0;
          const colorClass =
            etf.net_flow > 0.0001
              ? 'text-up'
              : etf.net_flow < -0.0001
                ? 'text-down'
                : 'text-neutral';
          const barWidthPct = Math.min(100, (Math.abs(etf.net_flow) / maxAbsFlow) * 100);
          const watched = watchlist.includes(etf.code);

          return (
            <div className="etf-row" role="listitem" key={etf.code} id={`etf-row-${etf.code}`}>
              <div className="etf-name-col">
                <div className="etf-name-line">
                  {onToggleWatch && (
                    <button
                      type="button"
                      className={`star-btn star-btn--sm ${watched ? 'star-btn--active' : ''}`}
                      onClick={() => onToggleWatch(etf.code)}
                      aria-label={watched ? '取消自选' : '加入自选'}
                    >
                      <Star size={12} fill={watched ? 'currentColor' : 'none'} />
                    </button>
                  )}
                  <span className="etf-name">{etf.name}</span>
                  {etf.anomaly && <span className="anomaly-tag">异常平滑</span>}
                </div>
                <div className="etf-code-line mono">
                  <span>{etf.code}</span>
                  <span>收 {etf.close.toFixed(3)}</span>
                </div>
              </div>

              <div className="etf-num-col mono">{formatSharesYi(etf.shares)}</div>

              <div className={`etf-num-col mono ${colorClass}`}>
                {formatShareChangeWan(etf.share_change)}
              </div>

              <div className="etf-flow-col">
                <span className={`etf-flow-val mono ${colorClass}`}>
                  {formatSignedFlow(etf.net_flow)}亿
                </span>
                <div className="etf-flow-bar-track" aria-hidden="true">
                  <div
                    className="etf-flow-bar-fill"
                    style={{
                      width: `${barWidthPct}%`,
                      background: isUp ? 'var(--flow-up)' : 'var(--flow-down)',
                    }}
                  />
                </div>
              </div>
            </div>
          );
        })}
      </div>

      {hasMore && (
        <button
          id="btn-etf-expand"
          type="button"
          className="etf-expand-btn"
          onClick={() => setExpanded((prev) => !prev)}
        >
          {expanded ? (
            <>
              <span>收起成分列表</span>
              <ChevronUp size={14} />
            </>
          ) : (
            <>
              <span>展开全部 {sortedEtfs.length} 只成分 ETF</span>
              <ChevronDown size={14} />
            </>
          )}
        </button>
      )}
    </section>
  );
};
