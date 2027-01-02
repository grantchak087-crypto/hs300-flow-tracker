import React, { useMemo } from 'react';
import { Copy, Check, ArrowRight, Flame, Snowflake } from 'lucide-react';
import type { BasketId, FlowDataset, MarketRankDataset } from '../types/flow';
import { ALL_BASKET_OPTIONS } from '../utils/waterLevel';
import { computeFlowSignal } from '../utils/signals';
import { formatPct, formatSignedFlow, getFlowColorClass } from '../utils/format';

interface BroadOverviewViewProps {
  datasets: Partial<Record<BasketId, FlowDataset>>;
  marketRank: MarketRankDataset | null;
  loadingCount: number;
  copiedBriefing: boolean;
  onCopyBriefing: () => void;
  onSelectBasketDetail: (basketId: BasketId) => void;
  onSelectBasketWaterLevel: (basketId: BasketId) => void;
  onOpenMarketRank: () => void;
}

export const BroadOverviewView: React.FC<BroadOverviewViewProps> = ({
  datasets,
  marketRank,
  loadingCount,
  copiedBriefing,
  onCopyBriefing,
  onSelectBasketDetail,
  onSelectBasketWaterLevel,
  onOpenMarketRank,
}) => {
  const dateBounds = useMemo(() => {
    let minDate = '';
    let maxDate = '';
    for (const opt of ALL_BASKET_OPTIONS) {
      const ds = datasets[opt.id];
      if (!ds || ds.records.length === 0) continue;
      const d = ds.records[ds.records.length - 1].date;
      if (!minDate || d < minDate) minDate = d;
      if (!maxDate || d > maxDate) maxDate = d;
    }
    return {
      commonDate: minDate,
      maxDate,
      hasMismatch: Boolean(minDate && maxDate && minDate !== maxDate),
    };
  }, [datasets]);

  const rows = useMemo(() => {
    return ALL_BASKET_OPTIONS.map((opt) => {
      const ds = datasets[opt.id];
      if (!ds || ds.records.length === 0) {
        return { opt, loaded: false as const };
      }
      const latest = ds.records[ds.records.length - 1];
      const flow1d = latest.total_net_flow;
      const flow5d = ds.records.slice(-5).reduce((s, r) => s + r.total_net_flow, 0);
      const flow20d = ds.records.slice(-20).reduce((s, r) => s + r.total_net_flow, 0);

      // 当沪深两市存在披露时间差时，合计口径严格按全部篮子共同最新日期对齐，避免混加不同交易日
      const alignedRecords =
        dateBounds.hasMismatch && dateBounds.commonDate
          ? ds.records.filter((r) => r.date <= dateBounds.commonDate)
          : ds.records;
      const alignedLatest = alignedRecords[alignedRecords.length - 1] ?? latest;
      const alignedFlow1d = alignedLatest.total_net_flow;
      const alignedFlow5d = alignedRecords.slice(-5).reduce((s, r) => s + r.total_net_flow, 0);
      const alignedFlow20d = alignedRecords.slice(-20).reduce((s, r) => s + r.total_net_flow, 0);

      const wl = ds.summary?.current_water_level ?? 0;
      const signal = computeFlowSignal(ds.records);
      return {
        opt,
        loaded: true as const,
        latestDate: latest.date,
        isAhead: dateBounds.hasMismatch && latest.date > dateBounds.commonDate,
        close: latest.index.close,
        pctChg: latest.index.pct_chg,
        flow1d,
        flow5d,
        flow20d,
        alignedFlow1d,
        alignedFlow5d,
        alignedFlow20d,
        waterLevel: wl,
        signal,
      };
    });
  }, [datasets, dateBounds]);

  const totals = useMemo(() => {
    let f1 = 0;
    let f5 = 0;
    let f20 = 0;
    let large1d = 0; // hs300 + sz50 + a500
    let small1d = 0; // zz500 + zz1000 + kc50 + cyb
    let posCount = 0;
    let negCount = 0;

    for (const r of rows) {
      if (!r.loaded) continue;
      f1 += r.alignedFlow1d;
      f5 += r.alignedFlow5d;
      f20 += r.alignedFlow20d;
      if (r.alignedFlow1d > 0.05) posCount += 1;
      else if (r.alignedFlow1d < -0.05) negCount += 1;

      if (r.opt.id === 'hs300' || r.opt.id === 'sz50' || r.opt.id === 'a500') {
        large1d += r.alignedFlow1d;
      } else {
        small1d += r.alignedFlow1d;
      }
    }

    let styleTag = '均衡震荡';
    let styleTone: 'up' | 'down' | 'flat' = 'flat';
    if (posCount >= 6) {
      styleTag = '全线普买护盘';
      styleTone = 'up';
    } else if (negCount >= 6) {
      styleTag = '全线普卖派发';
      styleTone = 'down';
    } else if (large1d > small1d + 10) {
      styleTag = '大盘蓝筹占优';
      styleTone = large1d > 0 ? 'up' : 'flat';
    } else if (small1d > large1d + 10) {
      styleTag = '中小成长占优';
      styleTone = small1d > 0 ? 'up' : 'flat';
    }

    return {
      f1,
      f5,
      f20,
      large1d,
      small1d,
      styleTag,
      styleTone,
      latestDate: dateBounds.commonDate,
    };
  }, [rows, dateBounds.commonDate]);

  const topIn = useMemo(
    () => (marketRank ? [...marketRank.etfs].sort((a, b) => b.f1 - a.f1).slice(0, 3) : []),
    [marketRank],
  );
  const topOut = useMemo(
    () => (marketRank ? [...marketRank.etfs].sort((a, b) => a.f1 - b.f1).slice(0, 3) : []),
    [marketRank],
  );

  return (
    <div className="overview-container" id="broad-overview-view">
      {/* 1. 七大宽基总览汇总卡片 */}
      <section className="panel-card overview-hero-card">
        <div className="overview-hero-top">
          <div>
            <div className="overview-hero-label">
              七大宽基当日合计净流入 · <span className="mono">{totals.latestDate || '--'}</span>
            </div>
            <div className="overview-hero-main">
              <span className={`overview-hero-value mono ${getFlowColorClass(totals.f1)}`}>
                {formatSignedFlow(totals.f1)}
                <small> 亿元</small>
              </span>
              <span className={`style-pill style-pill--${totals.styleTone}`}>
                {totals.styleTag}
              </span>
            </div>
          </div>

          <button
            id="btn-copy-briefing"
            type="button"
            className="briefing-copy-btn"
            onClick={onCopyBriefing}
            title="一键复制盘后复盘简报"
          >
            {copiedBriefing ? <Check size={14} /> : <Copy size={14} />}
            <span>{copiedBriefing ? '已复制' : '复盘简报'}</span>
          </button>
        </div>

        {dateBounds.hasMismatch && (
          <div className="overview-date-notice" role="status">
            沪深披露时间差：部分篮子已先更新至 <span className="mono">{dateBounds.maxDate}</span>，上方合计口径已自动对齐全部篮子共同日{' '}
            <span className="mono">{dateBounds.commonDate}</span>。
          </div>
        )}

        <div className="overview-sub-metrics">
          <div className="overview-sub-item">
            <span className="overview-sub-label">宽基近5日</span>
            <span className={`overview-sub-val mono ${getFlowColorClass(totals.f5)}`}>
              {formatSignedFlow(totals.f5)}亿
            </span>
          </div>
          <div className="overview-sub-item">
            <span className="overview-sub-label">宽基近20日</span>
            <span className={`overview-sub-val mono ${getFlowColorClass(totals.f20)}`}>
              {formatSignedFlow(totals.f20)}亿
            </span>
          </div>
          <div className="overview-sub-item">
            <span className="overview-sub-label">大盘(300/50/A500)</span>
            <span className={`overview-sub-val mono ${getFlowColorClass(totals.large1d)}`}>
              {formatSignedFlow(totals.large1d)}亿
            </span>
          </div>
          <div className="overview-sub-item">
            <span className="overview-sub-label">中小成长(500/1000/双创)</span>
            <span className={`overview-sub-val mono ${getFlowColorClass(totals.small1d)}`}>
              {formatSignedFlow(totals.small1d)}亿
            </span>
          </div>
        </div>
      </section>

      {/* 2. 七大宽基一屏横向对比矩阵 */}
      <section className="panel-card overview-matrix-card" aria-label="七大宽基一屏总览">
        <div className="overview-section-head">
          <span className="overview-section-title">
            七大宽基资金与水位矩阵
            {loadingCount > 0 && <small className="loading-hint"> (加载中…)</small>}
          </span>
          <span className="overview-section-tip">点击行看 K 线 · 点水位看筹码</span>
        </div>

        <div className="overview-matrix-header">
          <span>指数</span>
          <span className="align-right">当日净流入</span>
          <span className="align-right">5日 / 20日</span>
          <span className="align-right">筹码水位</span>
        </div>

        <div className="overview-matrix-body">
          {rows.map((r) => {
            if (!r.loaded) {
              return (
                <div key={r.opt.id} className="overview-matrix-row overview-matrix-row--loading">
                  <span>{r.opt.label}</span>
                  <span className="align-right mono">--</span>
                  <span className="align-right mono">--</span>
                  <span className="align-right mono">--</span>
                </div>
              );
            }
            const barW = Math.max(4, Math.min(100, r.waterLevel));
            return (
              <div key={r.opt.id} className="overview-matrix-row" id={`overview-row-${r.opt.id}`}>
                <button
                  type="button"
                  className="overview-row-name-btn"
                  onClick={() => onSelectBasketDetail(r.opt.id)}
                >
                  <span className="overview-idx-name">
                    {r.opt.label}
                    {r.isAhead && (
                      <span className="overview-date-badge mono">{r.latestDate.slice(5)}</span>
                    )}
                  </span>
                  <span className={`overview-idx-pct mono ${getFlowColorClass(r.pctChg)}`}>
                    {formatPct(r.pctChg)}
                  </span>
                </button>

                <button
                  type="button"
                  className="overview-row-cell-btn align-right"
                  onClick={() => onSelectBasketDetail(r.opt.id)}
                >
                  <span className={`overview-flow-1d mono ${getFlowColorClass(r.flow1d)}`}>
                    {formatSignedFlow(r.flow1d)}亿
                  </span>
                  {r.signal && r.signal.level !== 'neutral' && (
                    <span className={`mini-sig-tag mini-sig-tag--${r.signal.level}`}>
                      {r.signal.badgeText}
                    </span>
                  )}
                </button>

                <button
                  type="button"
                  className="overview-row-cell-btn align-right"
                  onClick={() => onSelectBasketDetail(r.opt.id)}
                >
                  <span className={`overview-flow-sub mono ${getFlowColorClass(r.flow5d)}`}>
                    {formatSignedFlow(r.flow5d)}
                  </span>
                  <span className={`overview-flow-sub2 mono ${getFlowColorClass(r.flow20d)}`}>
                    {formatSignedFlow(r.flow20d)}
                  </span>
                </button>

                <button
                  type="button"
                  className="overview-wl-btn"
                  onClick={() => onSelectBasketWaterLevel(r.opt.id)}
                  title={`查看${r.opt.label}筹码水位`}
                >
                  <span className="overview-wl-pct mono">{r.waterLevel.toFixed(1)}%</span>
                  <span className="overview-wl-track">
                    <span className="overview-wl-fill" style={{ width: `${barW}%` }} />
                  </span>
                </button>
              </div>
            );
          })}
        </div>
      </section>

      {/* 3. 全市场 1,100+ ETF 吸金/流出速览卡片 */}
      {marketRank && (
        <section className="panel-card overview-market-teaser">
          <div className="overview-section-head">
            <span className="overview-section-title">
              全市场 {marketRank.meta.total_etfs} 只 ETF 动向 ({marketRank.meta.latest_date.slice(5)})
            </span>
            <button
              type="button"
              className="link-more-btn"
              onClick={onOpenMarketRank}
              id="btn-overview-to-market"
            >
              <span>完整龙虎榜</span>
              <ArrowRight size={13} />
            </button>
          </div>

          <div className="teaser-cols">
            <div className="teaser-col">
              <div className="teaser-col-title is-up">
                <Flame size={13} />
                <span>当日吸金 Top 3</span>
              </div>
              {topIn.map((e) => (
                <div key={e.c} className="teaser-item" onClick={onOpenMarketRank}>
                  <span className="teaser-name">{e.n}</span>
                  <span className="teaser-val mono is-up">{formatSignedFlow(e.f1)}亿</span>
                </div>
              ))}
            </div>

            <div className="teaser-col">
              <div className="teaser-col-title is-down">
                <Snowflake size={13} />
                <span>当日流出 Top 3</span>
              </div>
              {topOut.map((e) => (
                <div key={e.c} className="teaser-item" onClick={onOpenMarketRank}>
                  <span className="teaser-name">{e.n}</span>
                  <span className="teaser-val mono is-down">{formatSignedFlow(e.f1)}亿</span>
                </div>
              ))}
            </div>
          </div>
        </section>
      )}
    </div>
  );
};
