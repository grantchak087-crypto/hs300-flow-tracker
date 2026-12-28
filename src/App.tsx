import React, { useEffect, useMemo, useRef, useState } from 'react';
import { Check, ChevronDown, Moon, Sun } from 'lucide-react';
import type {
  BasketId,
  BasketOption,
  FlowDataset,
  PeriodKey,
  ThemeMode,
  VisibleRangeSummary,
} from './types/flow';
import { aggregateRecords } from './utils/aggregation';
import { KpiHeader } from './components/KpiHeader';
import { LinkedFlowChart } from './components/LinkedFlowChart';
import { EtfBreakdownList } from './components/EtfBreakdownList';

const THEME_STORAGE_KEY = 'hs300_flow_theme';
const BASKET_STORAGE_KEY = 'hs300_flow_active_basket';

const BASKET_OPTIONS: BasketOption[] = [
  { id: 'hs300', label: '沪深300', indexCode: '000300', dataFile: './data/hs300_flow.json' },
  { id: 'kc50', label: '科创50', indexCode: '000688', dataFile: './data/kc50_flow.json' },
  { id: 'cyb', label: '创业板', indexCode: '399006', dataFile: './data/cyb_flow.json' },
  { id: 'a500', label: '中证A500', indexCode: '000510', dataFile: './data/a500_flow.json' },
];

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
    if (saved && BASKET_OPTIONS.some((b) => b.id === saved)) return saved;
  } catch {
    // ignore
  }
  return 'hs300';
}

export const App: React.FC = () => {
  const [theme, setTheme] = useState<ThemeMode>(getInitialTheme);
  const [activeBasketId, setActiveBasketId] = useState<BasketId>(getInitialBasket);
  const [menuOpen, setMenuOpen] = useState<boolean>(false);
  const switcherRef = useRef<HTMLDivElement | null>(null);
  const cacheRef = useRef<Partial<Record<BasketId, FlowDataset>>>({});

  const [dataset, setDataset] = useState<FlowDataset | null>(null);
  const [loading, setLoading] = useState<boolean>(true);
  const [error, setError] = useState<string | null>(null);

  const [period, setPeriod] = useState<PeriodKey>('day');
  const [selectedIndex, setSelectedIndex] = useState<number>(0);
  const [isPinned, setIsPinned] = useState<boolean>(false);
  const [visibleRange, setVisibleRange] = useState<VisibleRangeSummary | null>(null);

  const activeBasket = useMemo(
    () => BASKET_OPTIONS.find((b) => b.id === activeBasketId) ?? BASKET_OPTIONS[0],
    [activeBasketId]
  );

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
    document.title = `${activeBasket.label}国家队资金流向 · 每日追踪终端`;

    let cancelled = false;
    async function loadData() {
      const cached = cacheRef.current[activeBasketId];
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
        cacheRef.current[activeBasketId] = json;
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
  }, [activeBasketId, activeBasket]);

  const bars = useMemo(() => {
    if (!dataset) return [];
    return aggregateRecords(dataset.records, period);
  }, [dataset, period]);

  // 切换周期或指数时，默认选中最新一根 K 线
  useEffect(() => {
    if (bars.length > 0) {
      setSelectedIndex(bars.length - 1);
      setIsPinned(false);
    }
  }, [bars]);

  const handleSelectBasket = (id: BasketId) => {
    setActiveBasketId(id);
    setMenuOpen(false);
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

  const toggleTheme = () => {
    setTheme((prev) => (prev === 'dark' ? 'light' : 'dark'));
  };

  const activeBar = bars[Math.max(0, Math.min(bars.length - 1, selectedIndex))];
  const etfCodesText = dataset
    ? dataset.meta.etfs.map((e) => e.code).join('、')
    : '核心ETF';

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
                  {BASKET_OPTIONS.map((opt) => {
                    const isActive = opt.id === activeBasketId;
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

            <h1 className="brand-title">资金流向</h1>
            {dataset?.meta.is_sample_data && (
              <span
                className="sample-badge"
                title="当前展示为仿真测试数据，运行 fetch_data.py 后自动切换为真实盘后数据"
              >
                仿真数据
              </span>
            )}
          </div>
          <div className="brand-subtitle mono">
            <span>{dataset ? `${dataset.meta.etfs.length}只核心ETF篮子` : '每日盘后追踪'}</span>
            <span className="subtitle-dot" />
            <span>{dataset ? `更新至 ${dataset.meta.latest_date}` : '加载中...'}</span>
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

          <EtfBreakdownList bar={activeBar} period={period} />

          <footer className="panel-card methodology-card">
            <div className="methodology-title">口径与异常保护说明</div>
            <p>
              · 计算公式：单只 ETF 每日净流入（亿元）=（当日总份额 − 上一交易日总份额，万份）× 当日收盘价 / 10000；当前篮子（{activeBasket.label}）为 {etfCodesText} 之和。
            </p>
            <p>
              · 异常保护：若单日份额变动超过 ±40% 且价格出现反向折算（基金拆分/合并），系统自动标记并按总规模变动平滑处理，避免假天量柱失真。
            </p>
            <p>
              · 更新机制：GitHub Actions 每个交易日北京时间 21:00 与次日 08:30 自动抓取交易所盘后份额，同步更新沪深300、科创50、创业板、中证A500 四大指数静态 JSON。
            </p>
          </footer>
        </>
      )}
    </main>
  );
};

export default App;
