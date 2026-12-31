import React, { useMemo, useState } from 'react';
import { Search, Star, X } from 'lucide-react';
import type { MarketEtfCategory, MarketEtfItem, MarketRankDataset } from '../types/flow';
import { formatPct, formatSignedFlow, getFlowColorClass } from '../utils/format';

interface MarketRankViewProps {
  dataset: MarketRankDataset | null;
  loading: boolean;
  watchlist: string[];
  onToggleWatch: (code: string) => void;
}

type CategoryFilter = 'all' | 'watchlist' | MarketEtfCategory;
type SortKey = 'inflow_1d' | 'outflow_1d' | 'flow_5d' | 'flow_20d' | 'aum';

const CATEGORY_TABS: { key: CategoryFilter; label: string }[] = [
  { key: 'all', label: '全市场' },
  { key: 'watchlist', label: '自选' },
  { key: 'broad', label: '宽基' },
  { key: 'sector', label: '行业主题' },
  { key: 'cross_border', label: '跨境' },
  { key: 'commodity', label: '商品' },
  { key: 'bond_money', label: '债券货币' },
];

const SORT_OPTIONS: { key: SortKey; label: string }[] = [
  { key: 'inflow_1d', label: '当日流入' },
  { key: 'outflow_1d', label: '当日流出' },
  { key: 'flow_5d', label: '近5日' },
  { key: 'flow_20d', label: '近20日' },
  { key: 'aum', label: '规模' },
];

const CAT_BADGE: Record<MarketEtfCategory, string> = {
  broad: '宽基',
  sector: '行业',
  cross_border: '跨境',
  commodity: '商品',
  bond_money: '债/货',
};

const MiniSparkBars: React.FC<{ values: number[] }> = ({ values }) => {
  if (!values || values.length === 0) return null;
  const maxAbs = Math.max(0.05, ...values.map((v) => Math.abs(v)));
  const midY = 12;
  const barW = 4;
  const gap = 2;
  const totalW = values.length * (barW + gap);

  return (
    <svg
      width={totalW}
      height={24}
      viewBox={`0 0 ${totalW} 24`}
      className="mini-spark-svg"
      aria-hidden="true"
    >
      <line x1={0} y1={midY} x2={totalW} y2={midY} stroke="var(--border-subtle)" strokeWidth={1} />
      {values.map((v, i) => {
        const h = Math.max(1.5, (Math.abs(v) / maxAbs) * 10);
        const y = v >= 0 ? midY - h : midY;
        const fill =
          Math.abs(v) < 0.005
            ? 'var(--text-muted)'
            : v > 0
              ? 'var(--color-up)'
              : 'var(--color-down)';
        return (
          <rect
            key={i}
            x={i * (barW + gap)}
            y={y}
            width={barW}
            height={h}
            rx={1}
            fill={fill}
            opacity={i === values.length - 1 ? 1 : 0.72}
          />
        );
      })}
    </svg>
  );
};

export const MarketRankView: React.FC<MarketRankViewProps> = ({
  dataset,
  loading,
  watchlist,
  onToggleWatch,
}) => {
  const [query, setQuery] = useState('');
  const [category, setCategory] = useState<CategoryFilter>('all');
  const [sortBy, setSortBy] = useState<SortKey>('inflow_1d');
  const [visibleCount, setVisibleCount] = useState(30);

  const watchSet = useMemo(() => new Set(watchlist), [watchlist]);

  const filtered = useMemo<MarketEtfItem[]>(() => {
    if (!dataset) return [];
    const q = query.trim().toLowerCase();
    let list = dataset.etfs;

    if (category === 'watchlist') {
      list = list.filter((e) => watchSet.has(e.c));
    } else if (category !== 'all') {
      list = list.filter((e) => e.cat === category);
    }

    if (q) {
      list = list.filter(
        (e) => e.c.toLowerCase().includes(q) || e.n.toLowerCase().includes(q),
      );
    }

    const sorted = [...list];
    switch (sortBy) {
      case 'inflow_1d':
        sorted.sort((a, b) => b.f1 - a.f1);
        break;
      case 'outflow_1d':
        sorted.sort((a, b) => a.f1 - b.f1);
        break;
      case 'flow_5d':
        sorted.sort((a, b) => b.f5 - a.f5);
        break;
      case 'flow_20d':
        sorted.sort((a, b) => b.f20 - a.f20);
        break;
      case 'aum':
        sorted.sort((a, b) => b.aum - a.aum);
        break;
    }
    return sorted;
  }, [dataset, category, query, sortBy, watchSet]);

  if (loading && !dataset) {
    return (
      <div className="panel-card state-card">
        <div className="spinner" />
        <p>正在加载沪深两市全市场 ETF 申赎数据...</p>
      </div>
    );
  }

  if (!dataset) {
    return (
      <div className="panel-card state-card">
        <p>全市场 ETF 申赎榜单尚未生成，请等待自动更新任务完成。</p>
      </div>
    );
  }

  const { summary, meta } = dataset;
  const shownList = filtered.slice(0, visibleCount);

  return (
    <div className="market-rank-container" id="market-rank-view">
      {/* 1. 全市场汇总 KPI 卡片 */}
      <section className="panel-card market-summary-card">
        <div className="market-summary-top">
          <div>
            <div className="market-summary-meta">
              沪深两市全部 ETF · 共 <span className="mono">{meta.total_etfs}</span> 只 · 更新至{' '}
              <span className="mono">{meta.latest_date}</span>
            </div>
            <div className="market-summary-main">
              <span className={`market-total-val mono ${getFlowColorClass(summary.total_flow_1d)}`}>
                {formatSignedFlow(summary.total_flow_1d)}
                <small> 亿</small>
              </span>
              <span className="market-breadth mono">
                <span className="is-up">流入 {summary.inflow_count}</span>
                {' / '}
                <span className="is-down">流出 {summary.outflow_count}</span>
              </span>
            </div>
          </div>
          <div className="market-multi-day mono">
            <div>
              <span>5日 </span>
              <strong className={getFlowColorClass(summary.total_flow_5d)}>
                {formatSignedFlow(summary.total_flow_5d)}亿
              </strong>
            </div>
            <div>
              <span>20日 </span>
              <strong className={getFlowColorClass(summary.total_flow_20d)}>
                {formatSignedFlow(summary.total_flow_20d)}亿
              </strong>
            </div>
          </div>
        </div>

        {/* 5 大类资金流向速览条（点击可直接筛选） */}
        <div className="market-cat-grid">
          {(Object.keys(summary.by_category) as MarketEtfCategory[]).map((catKey) => {
            const info = summary.by_category[catKey];
            const active = category === catKey;
            return (
              <button
                key={catKey}
                type="button"
                className={`market-cat-chip ${active ? 'market-cat-chip--active' : ''}`}
                onClick={() => {
                  setCategory(active ? 'all' : catKey);
                  setVisibleCount(30);
                }}
              >
                <span className="market-cat-name">
                  {info.label} <small>({info.count})</small>
                </span>
                <span className={`market-cat-flow mono ${getFlowColorClass(info.flow_1d)}`}>
                  {formatSignedFlow(info.flow_1d)}亿
                </span>
              </button>
            );
          })}
        </div>
      </section>

      {/* 2. 搜索 + 分类 + 排序工具栏 */}
      <section className="panel-card market-toolbar-card">
        <div className="market-search-box">
          <Search size={15} className="market-search-icon" />
          <input
            id="market-etf-search"
            type="text"
            className="market-search-input"
            placeholder="搜索任意 ETF 代码或简称（如 半导体、红利、512480）"
            value={query}
            onChange={(e) => {
              setQuery(e.target.value);
              setVisibleCount(30);
            }}
          />
          {query && (
            <button
              type="button"
              className="market-search-clear"
              onClick={() => setQuery('')}
              aria-label="清空搜索"
            >
              <X size={14} />
            </button>
          )}
        </div>

        <div className="market-filter-row" role="tablist" aria-label="ETF 类别筛选">
          {CATEGORY_TABS.map((t) => (
            <button
              key={t.key}
              type="button"
              id={`market-cat-${t.key}`}
              className={`wl-pill ${category === t.key ? 'wl-pill--active' : ''}`}
              onClick={() => {
                setCategory(t.key);
                setVisibleCount(30);
              }}
            >
              {t.key === 'watchlist' ? `★ 自选(${watchlist.length})` : t.label}
            </button>
          ))}
        </div>

        <div className="market-sort-row">
          <span className="market-sort-label">排序：</span>
          <div className="period-tabs">
            {SORT_OPTIONS.map((opt) => (
              <button
                key={opt.key}
                type="button"
                id={`market-sort-${opt.key}`}
                className={`period-btn ${sortBy === opt.key ? 'period-btn--active' : ''}`}
                onClick={() => setSortBy(opt.key)}
              >
                {opt.label}
              </button>
            ))}
          </div>
        </div>
      </section>

      {/* 3. ETF 榜单列表 */}
      <section className="panel-card market-list-card">
        <div className="market-list-head">
          <span>
            匹配 <strong className="mono">{filtered.length}</strong> 只 ETF
          </span>
          <span>近10日流向 · 当日 / 5日 / 20日(亿)</span>
        </div>

        {shownList.length === 0 ? (
          <div className="market-empty">
            {category === 'watchlist'
              ? '暂无自选 ETF，点击任意基金左侧星标即可收藏置顶。'
              : '未找到匹配的 ETF，请更换关键词重试。'}
          </div>
        ) : (
          <div className="market-list-body">
            {shownList.map((e, idx) => {
              const watched = watchSet.has(e.c);
              return (
                <div key={e.c} className="market-etf-row">
                  <div className="market-etf-left">
                    <button
                      type="button"
                      className={`star-btn ${watched ? 'star-btn--active' : ''}`}
                      onClick={() => onToggleWatch(e.c)}
                      aria-label={watched ? '取消自选' : '加入自选'}
                    >
                      <Star size={14} fill={watched ? 'currentColor' : 'none'} />
                    </button>
                    <div className="market-etf-info">
                      <div className="market-etf-title-line">
                        <span className="market-rank-num mono">{idx + 1}</span>
                        <span className="market-etf-name">{e.n}</span>
                        {Math.abs(e.st) >= 3 && (
                          <span
                            className={`streak-badge ${
                              e.st > 0 ? 'streak-badge--up' : 'streak-badge--down'
                            }`}
                          >
                            {e.st > 0 ? `连买${e.st}日` : `连卖${Math.abs(e.st)}日`}
                          </span>
                        )}
                      </div>
                      <div className="market-etf-sub-line mono">
                        <span>{e.c}</span>
                        <span className="cat-mini-tag">{CAT_BADGE[e.cat]}</span>
                        <span>{e.p.toFixed(3)}</span>
                        <span className={getFlowColorClass(e.chg)}>{formatPct(e.chg)}</span>
                        <span>规模 {e.aum.toFixed(1)}亿</span>
                      </div>
                    </div>
                  </div>

                  <div className="market-etf-right">
                    <MiniSparkBars values={e.rf} />
                    <div className="market-flow-stack mono">
                      <span className={`market-flow-1d ${getFlowColorClass(e.f1)}`}>
                        {formatSignedFlow(e.f1)}亿
                      </span>
                      <span className="market-flow-5-20">
                        <em className={getFlowColorClass(e.f5)}>{formatSignedFlow(e.f5)}</em>
                        {' / '}
                        <em className={getFlowColorClass(e.f20)}>{formatSignedFlow(e.f20)}</em>
                      </span>
                    </div>
                  </div>
                </div>
              );
            })}
          </div>
        )}

        {visibleCount < filtered.length && (
          <button
            type="button"
            className="load-more-btn"
            onClick={() => setVisibleCount((c) => c + 30)}
          >
            加载更多（剩余 {filtered.length - visibleCount} 只）
          </button>
        )}
      </section>
    </div>
  );
};
