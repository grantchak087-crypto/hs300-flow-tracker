import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Check, ChevronDown, Moon, Sun } from 'lucide-react';
import type {
  AppViewTab,
  BasketId,
  FlowDataset,
  MarketRankDataset,
  PeriodKey,
  ThemeMode,
  VisibleRangeSummary,
  WaterLevelTarget,
} from './types/flow';
import { aggregateRecords } from './utils/aggregation';
import { ALL_BASKET_OPTIONS, WATER_LEVEL_TARGETS } from './utils/waterLevel';
import { buildDailyBriefingText } from './utils/briefing';
import { useWatchlist } from './hooks/useWatchlist';
import { KpiHeader } from './components/KpiHeader';
import { LinkedFlowChart } from './components/LinkedFlowChart';
import { EtfBreakdownList } from './components/EtfBreakdownList';
import { WaterLevelView } from './components/WaterLevelView';
import { BroadOverviewView } from './components/BroadOverviewView';
import { MarketRankView } from './components/MarketRankView';

const THEME_STORAGE_KEY = 'hs300_flow_theme';
const BASKET_STORAGE_KEY = 'hs300_flow_active_basket';

function getInitialTheme(): ThemeMode {
  try {
    const saved = localStorage.getItem(THEME_STORAGE_KEY);
    if (saved === 'light' || saved === 'dark') return saved;
  } catch {
    // ignore storage errors
  }
  return 'dark';
}

function getInitialBasket(): BasketId {
  try {
    const saved = localStorage.getItem(BASKET_STORAGE_KEY) as BasketId | null;
    if (saved && ALL_BASKET_OPTIONS.some((b) => b.id === saved)) return saved;
  } catch {
    // ignore
  }
  return 'hs300';
}

export const App: React.FC = () => {
  const [theme, setTheme] = useState<ThemeMode>(getInitialTheme);
  const [activeTab, setActiveTab] = useState<AppViewTab>('overview');
  const [activeBasketId, setActiveBasketId] = useState<BasketId>(getInitialBasket);
  const [wlTarget, setWlTarget] = useState<WaterLevelTarget>(WATER_LEVEL_TARGETS[0]);

  const [menuOpen, setMenuOpen] = useState<boolean>(false);
  const switcherRef = useRef<HTMLDivElement | null>(null);
  const cacheRef = useRef<Partial<Record<BasketId, FlowDataset>>>({});
  const [allDatasets, setAllDatasets] = useState<Partial<Record<BasketId, FlowDataset>>>({});
  const [overviewLoadingCount, setOverviewLoadingCount] = useState<number>(0);

  const [marketRank, setMarketRank] = useState<MarketRankDataset | null>(null);
  const [marketRankLoading, setMarketRankLoading] = useState<boolean>(false);

  const [dataset, setDataset] = useState<FlowDataset | null>(null);
  const [loading, setLoading] = useState<boolean>(true);
  const [error, setError] = useState<string | null>(null);

  const [period, setPeriod] = useState<PeriodKey>('day');
  const [selectedIndex, setSelectedIndex] = useState<number>(0);
  const [isPinned, setIsPinned] = useState<boolean>(false);
  const [visibleRange, setVisibleRange] = useState<VisibleRangeSummary | null>(null);

  const [copiedBriefing, setCopiedBriefing] = useState<boolean>(false);
  const { watchlist, toggleWatch } = useWatchlist();

  // 当前需要加载数据的篮子 ID
  const requiredBasketId: BasketId =
    activeTab === 'water-level' ? wlTarget.basketId : activeBasketId;

  const activeBasket = useMemo(
    () =>
      ALL_BASKET_OPTIONS.find((b) => b.id === requiredBasketId) ?? ALL_BASKET_OPTIONS[0],
    [requiredBasketId]
  );

  const loadSingleBasket = useCallback(async (optId: BasketId): Promise<FlowDataset | null> => {
    const cached = cacheRef.current[optId];
    if (cached) return cached;
    const opt = ALL_BASKET_OPTIONS.find((b) => b.id === optId);
    if (!opt) return null;
    try {
      const resp = await fetch(opt.dataFile, { cache: 'no-cache' });
      if (!resp.ok) return null;
      const json = (await resp.json()) as FlowDataset;
      if (!json.records || !Array.isArray(json.records) || json.records.length === 0) {
        return null;
      }
      cacheRef.current[optId] = json;
      setAllDatasets((prev) => ({ ...prev, [optId]: json }));
      return json;
    } catch {
      return null;
    }
  }, []);

  // 点击外部或按 ESC 关闭左上角切换下拉菜单
  useEffect(() => {
    if (!menuOpen) return;
    const handleClickOutside = (ev: MouseEvent | TouchEvent) => {
      if (switcherRef.current && !switcherRef.current.contains(ev.target as Node)) {
        setMenuOpen(false);
      }
    };
    const handleKeyDown = (ev: KeyboardEvent) => {
      if (ev.key === 'Escape') setMenuOpen(false);
    };
    document.addEventListener('mousedown', handleClickOutside);
    document.addEventListener('touchstart', handleClickOutside);
    document.addEventListener('keydown', handleKeyDown);
    return () => {
      document.removeEventListener('mousedown', handleClickOutside);
      document.removeEventListener('touchstart', handleClickOutside);
      document.removeEventListener('keydown', handleKeyDown);
    };
  }, [menuOpen]);

  useEffect(() => {
    document.documentElement.setAttribute('data-theme', theme);
    const metaTheme = document.querySelector('meta[name="theme-color"]');
    if (metaTheme) {
      metaTheme.setAttribute('content', theme === 'dark' ? '#0B0E14' : '#F3F5F9');
    }
    try {
      localStorage.setItem(THEME_STORAGE_KEY, theme);
    } catch {
      // ignore
    }
  }, [theme]);

  useEffect(() => {
    try {
      localStorage.setItem(BASKET_STORAGE_KEY, activeBasketId);
    } catch {
      // ignore
    }
  }, [activeBasketId]);

  // 加载全市场 1,100+ ETF 申赎榜单
  useEffect(() => {
    if (marketRank || marketRankLoading) return;
    let cancelled = false;
    setMarketRankLoading(true);
    fetch('./data/market_etf_rank.json', { cache: 'no-cache' })
      .then((resp) => (resp.ok ? (resp.json() as Promise<MarketRankDataset>) : null))
      .then((json) => {
        if (!cancelled && json && Array.isArray(json.etfs)) {
          setMarketRank(json);
        }
      })
      .catch(() => {
        // graceful fallback if market_etf_rank.json not yet generated
      })
      .finally(() => {
        if (!cancelled) setMarketRankLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [marketRank, marketRankLoading]);

  // 在总览页并发预加载全部 7 个宽基指数
  useEffect(() => {
    if (activeTab !== 'overview') return;
    let cancelled = false;
    const missing = ALL_BASKET_OPTIONS.filter((o) => !cacheRef.current[o.id]);
    if (missing.length === 0) return;

    setOverviewLoadingCount(missing.length);
    Promise.all(
      missing.map(async (o) => {
        await loadSingleBasket(o.id);
        if (!cancelled) {
          setOverviewLoadingCount((c) => Math.max(0, c - 1));
        }
      })
    );
    return () => {
      cancelled = true;
    };
  }, [activeTab, loadSingleBasket]);

  // 加载当前选中的单个宽基数据
  useEffect(() => {
    const titleMap: Record<AppViewTab, string> = {
      overview: '国家队ETF资金流向总览 · 每日追踪终端',
      flow: `${activeBasket.label}国家队资金流向 · 每日追踪终端`,
      'water-level': `${wlTarget.label}筹码水位 · 国家队ETF监控终端`,
      market: '全市场ETF每日申赎龙虎榜 · 资金追踪终端',
    };
    document.title = titleMap[activeTab];

    let cancelled = false;
    async function loadData() {
      const cached = cacheRef.current[requiredBasketId];
      if (cached) {
        setDataset(cached);
        setLoading(false);
        setError(null);
        return;
      }

      setLoading(true);
      setError(null);
      try {
        const resp = await fetch(activeBasket.dataFile, { cache: 'no-cache' });
        if (!resp.ok) {
          throw new Error(`数据加载失败 (HTTP ${resp.status})`);
        }
        const json = (await resp.json()) as FlowDataset;
        if (!json.records || !Array.isArray(json.records) || json.records.length === 0) {
          throw new Error('数据文件格式异常或暂无交易日记录');
        }
        cacheRef.current[requiredBasketId] = json;
        setAllDatasets((prev) => ({ ...prev, [requiredBasketId]: json }));
        if (!cancelled) {
          setDataset(json);
        }
      } catch (err) {
        if (!cancelled) {
          setError(err instanceof Error ? err.message : '未知加载错误');
        }
      } finally {
        if (!cancelled) {
          setLoading(false);
        }
      }
    }
    loadData();
    return () => {
      cancelled = true;
    };
  }, [requiredBasketId, activeBasket, activeTab, wlTarget.label]);

  const bars = useMemo(() => {
    if (!dataset) return [];
    return aggregateRecords(dataset.records, period);
  }, [dataset, period]);

  useEffect(() => {
    if (bars.length > 0) {
      setSelectedIndex(bars.length - 1);
      setIsPinned(false);
    }
  }, [bars]);

  const handleSelectBasket = (id: BasketId) => {
    setActiveBasketId(id);
    const matchingTarget = WATER_LEVEL_TARGETS.find(
      (t) => t.kind === 'basket' && t.basketId === id
    );
    if (matchingTarget) {
      setWlTarget(matchingTarget);
    }
    setMenuOpen(false);
    if (activeTab === 'overview' || activeTab === 'market') {
      setActiveTab('flow');
    }
  };

  const handleSelectWaterLevelTarget = (target: WaterLevelTarget) => {
    setWlTarget(target);
    if (target.kind === 'basket') {
      setActiveBasketId(target.basketId);
    }
  };

  const handleSelectIndex = (idx: number, pinned = false) => {
    if (pinned) {
      setIsPinned(true);
      setSelectedIndex(idx);
    } else if (!isPinned) {
      setSelectedIndex(idx);
    }
  };

  const handleResetPin = () => {
    setIsPinned(false);
    if (bars.length > 0) {
      setSelectedIndex(bars.length - 1);
    }
  };

  const handleCopyBriefing = async () => {
    const text = buildDailyBriefingText(
      { ...cacheRef.current, ...allDatasets },
      marketRank,
    );
    try {
      await navigator.clipboard.writeText(text);
    } catch {
      const ta = document.createElement('textarea');
      ta.value = text;
      document.body.appendChild(ta);
      ta.select();
      document.execCommand('copy');
      document.body.removeChild(ta);
    }
    setCopiedBriefing(true);
    window.setTimeout(() => setCopiedBriefing(false), 2000);
  };

  const toggleTheme = () => {
    setTheme((prev) => (prev === 'dark' ? 'light' : 'dark'));
  };

  const activeBar = bars[Math.max(0, Math.min(bars.length - 1, selectedIndex))];
  const etfCodesText = dataset
    ? dataset.meta.etfs.map((e) => e.code).join('、')
    : '核心ETF';

  const latestSubtitleDate =
    dataset?.meta.latest_date || marketRank?.meta.latest_date || null;

  return (
    <main className="app-shell">
      <header className="top-header">
        <div className="brand-block">
          <div className="brand-title-row">
            {/* 左上角指数切换按钮 */}
            <div className="basket-switcher" ref={switcherRef}>
              <button
                id="btn-basket-switcher"
                type="button"
                className={`basket-trigger ${menuOpen ? 'basket-trigger--open' : ''}`}
                aria-haspopup="listbox"
                aria-expanded={menuOpen}
                onClick={() => setMenuOpen((prev) => !prev)}
              >
                <span className="basket-trigger-label">{activeBasket.label}</span>
                <ChevronDown
                  size={15}
                  className={`basket-chevron ${menuOpen ? 'basket-chevron--open' : ''}`}
                />
              </button>

              {menuOpen && (
                <div
                  className="basket-dropdown"
                  role="listbox"
                  aria-label="切换追踪指数"
                  id="basket-dropdown-menu"
                >
                  {ALL_BASKET_OPTIONS.map((opt) => {
                    const isActive = opt.id === requiredBasketId;
                    return (
                      <button
                        key={opt.id}
                        id={`basket-option-${opt.id}`}
                        type="button"
                        role="option"
                        aria-selected={isActive}
                        className={`basket-option ${isActive ? 'basket-option--active' : ''}`}
                        onClick={() => handleSelectBasket(opt.id)}
                      >
                        <div className="basket-option-info">
                          <span className="basket-option-name">{opt.label}</span>
                          <span className="basket-option-code mono">{opt.indexCode}</span>
                        </div>
                        {isActive && <Check size={14} className="basket-option-check" />}
                      </button>
                    );
                  })}
                </div>
              )}
            </div>

            <h1 className="brand-title">
              {activeTab === 'water-level'
                ? '国家队筹码水位'
                : activeTab === 'market'
                  ? '全市场ETF申赎'
                  : '国家队资金流向'}
            </h1>
            <span className="beta-badge" title="v2 测试版">
              v2 Beta
            </span>
          </div>
          <div className="brand-subtitle mono">
            <span>
              {activeTab === 'market' && marketRank
                ? `两市 ${marketRank.meta.total_etfs} 只 ETF`
                : dataset
                  ? `${dataset.meta.etfs.length}只核心ETF篮子`
                  : '每日盘后追踪'}
            </span>
            <span className="subtitle-dot" />
            <span>{latestSubtitleDate ? `更新至 ${latestSubtitleDate}` : '加载中...'}</span>
          </div>
        </div>

        <div className="header-actions">
          <button
            id="btn-theme-toggle"
            type="button"
            className="icon-btn"
            onClick={toggleTheme}
            aria-label={theme === 'dark' ? '切换浅色主题' : '切换深色主题'}
            title={theme === 'dark' ? '切换浅色主题' : '切换深色主题'}
          >
            {theme === 'dark' ? <Sun size={15} /> : <Moon size={15} />}
            <span>{theme === 'dark' ? '浅色' : '深色'}</span>
          </button>
        </div>
      </header>

      {/* 顶部 4 功能视图 Tab 栏：总览 / 资金流向 / 筹码水位 / 全市场榜 */}
      <nav className="main-view-tabs main-view-tabs--4" role="tablist" aria-label="功能视图切换">
        <button
          id="tab-view-overview"
          type="button"
          role="tab"
          aria-selected={activeTab === 'overview'}
          className={`main-view-tab ${activeTab === 'overview' ? 'main-view-tab--active' : ''}`}
          onClick={() => setActiveTab('overview')}
        >
          宽基总览
        </button>
        <button
          id="tab-view-flow"
          type="button"
          role="tab"
          aria-selected={activeTab === 'flow'}
          className={`main-view-tab ${activeTab === 'flow' ? 'main-view-tab--active' : ''}`}
          onClick={() => setActiveTab('flow')}
        >
          资金流向
        </button>
        <button
          id="tab-view-water-level"
          type="button"
          role="tab"
          aria-selected={activeTab === 'water-level'}
          className={`main-view-tab ${activeTab === 'water-level' ? 'main-view-tab--active' : ''}`}
          onClick={() => setActiveTab('water-level')}
        >
          筹码水位
        </button>
        <button
          id="tab-view-market"
          type="button"
          role="tab"
          aria-selected={activeTab === 'market'}
          className={`main-view-tab ${activeTab === 'market' ? 'main-view-tab--active' : ''}`}
          onClick={() => setActiveTab('market')}
        >
          全市场榜
        </button>
      </nav>

      {activeTab === 'overview' && (
        <BroadOverviewView
          datasets={allDatasets}
          marketRank={marketRank}
          loadingCount={overviewLoadingCount}
          copiedBriefing={copiedBriefing}
          onCopyBriefing={handleCopyBriefing}
          onSelectBasketDetail={(id) => {
            handleSelectBasket(id);
            setActiveTab('flow');
          }}
          onSelectBasketWaterLevel={(id) => {
            handleSelectBasket(id);
            setActiveTab('water-level');
          }}
          onOpenMarketRank={() => setActiveTab('market')}
        />
      )}

      {activeTab === 'market' && (
        <MarketRankView
          dataset={marketRank}
          loading={marketRankLoading}
          watchlist={watchlist}
          onToggleWatch={toggleWatch}
        />
      )}

      {activeTab === 'water-level' && (
        <WaterLevelView
          theme={theme}
          target={wlTarget}
          dataset={dataset}
          loading={loading}
          error={error}
          onSelectTarget={handleSelectWaterLevelTarget}
        />
      )}

      {activeTab === 'flow' && (
        <>
          {loading && (
            <div className="panel-card status-box" role="status">
              <div className="spinner" />
              <span>正在加载{activeBasket.label}核心ETF资金流向数据...</span>
            </div>
          )}

          {!loading && error && (
            <div className="panel-card status-box" role="alert">
              <strong className="text-up">数据加载失败</strong>
              <span>{error}</span>
            </div>
          )}

          {!loading && !error && dataset && (
            <>
              <KpiHeader
                records={dataset.records}
                visibleRange={visibleRange}
                indexName={dataset.meta.index_name}
              />

              <LinkedFlowChart
                bars={bars}
                indexName={dataset.meta.index_name}
                period={period}
                theme={theme}
                selectedIndex={selectedIndex}
                isPinned={isPinned}
                onPeriodChange={setPeriod}
                onSelectIndex={handleSelectIndex}
                onResetPin={handleResetPin}
                onVisibleRangeChange={setVisibleRange}
              />

              <EtfBreakdownList
                bar={activeBar}
                period={period}
                watchlist={watchlist}
                onToggleWatch={toggleWatch}
              />

              <footer className="panel-card methodology-card">
                <div className="methodology-title">口径与异常保护说明</div>
                <p>
                  · 全市场覆盖：当前篮子（{activeBasket.label}）共统计 {dataset.meta.etfs.length} 只跟踪 ETF（{etfCodesText.length > 48 ? `${etfCodesText.slice(0, 48)} 等` : etfCodesText}），且每次自动更新均会从上交所/深交所官网自动发现新上市跟踪基金，避免漏统计偏差。
                </p>
                <p>
                  · 计算公式：单只 ETF 每日净流入（亿元）=（当日总份额 − 上一交易日总份额，万份）× 当日收盘价 / 10000；新上市首日不计入假流入。
                </p>
                <p>
                  · 异常保护：若单日份额变动超过 ±40% 且价格反向折算（基金拆分/合并），自动标记并按总规模变动平滑处理。
                </p>
                {dataset.meta.szse_history_source === 'quarterly_f10' && (
                  <p className="quarterly-disclosure" id="flow-quarterly-disclosure">
                    · <strong>数据口径标注（早期为季度数据）</strong>：深交所官方日频 ETF 份额归档自{' '}
                    {dataset.meta.szse_daily_start_date || '2026-12-28'} 起完整提供；该日期之前的深市成分 ETF 历史存量基于<strong>公募基金季度报告（季度数据）</strong>还原（不伪造单日柱），自{' '}
                    {dataset.meta.szse_daily_start_date || '2026-12-28'} 起均为深交所官方真实日频份额与每日净流入/流出。
                  </p>
                )}
              </footer>
            </>
          )}
        </>
      )}
    </main>
  );
};

export default App;
