import React, { useEffect, useMemo, useRef, useState } from 'react';
import * as echarts from 'echarts';
import type {
  FlowDataset,
  PeriodKey,
  QuickRangeKey,
  ThemeMode,
  WaterLevelMode,
  WaterLevelTarget,
} from '../types/flow';
import {
  WATER_LEVEL_PERIOD_OPTIONS,
  WATER_LEVEL_TARGETS,
  aggregateWaterLevelSeries,
  extractWaterLevelData,
} from '../utils/waterLevel';

const WL_QUICK_RANGES: { key: QuickRangeKey; label: string }[] = [
  { key: '1m', label: '近1月' },
  { key: '3m', label: '近3月' },
  { key: '1y', label: '近1年' },
  { key: 'since_base', label: '23-10以来' },
  { key: 'all', label: '全部' },
];

interface WaterLevelViewProps {
  theme: ThemeMode;
  target: WaterLevelTarget;
  dataset: FlowDataset | null;
  loading: boolean;
  error: string | null;
  onSelectTarget: (target: WaterLevelTarget) => void;
}

function getChartPalette(theme: ThemeMode) {
  if (theme === 'light') {
    return {
      line: '#2563EB',
      areaTop: 'rgba(37, 99, 235, 0.28)',
      areaBottom: 'rgba(37, 99, 235, 0.02)',
      peakLine: 'rgba(37, 99, 235, 0.45)',
      grid: 'rgba(15, 23, 42, 0.065)',
      axisText: '#64748B',
      crosshair: 'rgba(37, 99, 235, 0.5)',
      tooltipBg: 'rgba(15, 23, 42, 0.92)',
      tooltipText: '#F8FAFC',
      sliderBg: 'rgba(15, 23, 42, 0.03)',
      sliderFill: 'rgba(37, 99, 235, 0.14)',
      sliderBorder: 'rgba(15, 23, 42, 0.1)',
    };
  }
  return {
    line: '#38BDF8',
    areaTop: 'rgba(56, 189, 248, 0.32)',
    areaBottom: 'rgba(56, 189, 248, 0.02)',
    peakLine: 'rgba(56, 189, 248, 0.45)',
    grid: 'rgba(255, 255, 255, 0.055)',
    axisText: '#828DA1',
    crosshair: 'rgba(56, 189, 248, 0.55)',
    tooltipBg: 'rgba(19, 23, 34, 0.94)',
    tooltipText: '#EDF1F7',
    sliderBg: 'rgba(255, 255, 255, 0.03)',
    sliderFill: 'rgba(56, 189, 248, 0.18)',
    sliderBorder: 'rgba(255, 255, 255, 0.09)',
  };
}

export const WaterLevelView: React.FC<WaterLevelViewProps> = ({
  theme,
  target,
  dataset,
  loading,
  error,
  onSelectTarget,
}) => {
  const [mode, setMode] = useState<WaterLevelMode>('absolute');
  const [period, setPeriod] = useState<PeriodKey>('day');
  const [showIndexOverlay, setShowIndexOverlay] = useState<boolean>(true);
  const [activeRange, setActiveRange] = useState<QuickRangeKey>('all');
  const [zoomRange, setZoomRange] = useState<{ start: number; end: number }>({ start: 0, end: 100 });
  const chartElRef = useRef<HTMLDivElement | null>(null);
  const chartInstanceRef = useRef<echarts.ECharts | null>(null);

  const extracted = useMemo(() => {
    if (!dataset) return null;
    return extractWaterLevelData(dataset, target);
  }, [dataset, target]);

  // 严格按期末值（LAST）聚合存量份额与水位
  const displaySeries = useMemo(() => {
    if (!extracted) return [];
    return aggregateWaterLevelSeries(extracted.series, period);
  }, [extracted, period]);

  // 对齐每个日期对应的标的指数收盘价（用于叠加量价背离走势线）
  const indexCloseData = useMemo<(number | null)[]>(() => {
    if (!dataset || !displaySeries.length) return [];
    const byDate = new Map<string, number>();
    for (const rec of dataset.records) {
      byDate.set(rec.date, rec.index.close);
    }
    return displaySeries.map((pt) => byDate.get(pt.date) ?? null);
  }, [dataset, displaySeries]);

  const handleQuickRange = (key: QuickRangeKey) => {
    setActiveRange(key);
    const n = displaySeries.length;
    if (n <= 1 || key === 'all') {
      setZoomRange({ start: 0, end: 100 });
      return;
    }
    const lastDate = displaySeries[n - 1].date;
    let cutoff = '';
    if (key === 'since_base') {
      cutoff = '2023-10-23';
    } else {
      const d = new Date(`${lastDate}T00:00:00`);
      if (key === '1m') d.setMonth(d.getMonth() - 1);
      else if (key === '3m') d.setMonth(d.getMonth() - 3);
      else if (key === '1y') d.setFullYear(d.getFullYear() - 1);
      cutoff = d.toISOString().slice(0, 10);
    }
    const idx = displaySeries.findIndex((pt) => pt.date >= cutoff);
    const start = idx <= 0 ? 0 : (idx / (n - 1)) * 100;
    setZoomRange({ start, end: 100 });
  };

  useEffect(() => {
    const el = chartElRef.current;
    if (!el) return;

    const chart = echarts.init(el, undefined, { renderer: 'canvas' });
    chartInstanceRef.current = chart;

    const onResize = () => chart.resize();
    window.addEventListener('resize', onResize);
    const observer = new ResizeObserver(() => chart.resize());
    observer.observe(el);

    return () => {
      window.removeEventListener('resize', onResize);
      observer.disconnect();
      chart.dispose();
      chartInstanceRef.current = null;
    };
  }, []);

  useEffect(() => {
    const chart = chartInstanceRef.current;
    if (!chart || !extracted || !displaySeries.length) return;

    const { summary } = extracted;
    const palette = getChartPalette(theme);

    const dates = displaySeries.map((pt) => pt.date);
    const sharesData = displaySeries.map((pt) => pt.standardized_shares);
    const wlData = displaySeries.map((pt) =>
      mode === 'absolute' ? pt.water_level : pt.incremental_water_level
    );

    // 左 Y 轴与右 Y 轴（0% ~ 100%，步长 20%）严格等比对齐
    const leftMin = mode === 'absolute' ? 0 : summary.base_shares;
    const leftMax = Math.max(leftMin + 0.01, summary.max_shares);
    const leftInterval = (leftMax - leftMin) / 5;

    const option: echarts.EChartsOption = {
      animation: false,
      backgroundColor: 'transparent',
      grid: {
        left: 56,
        right: 44,
        top: 26,
        bottom: 52,
      },
      tooltip: {
        trigger: 'axis',
        alwaysShowContent: false,
        confine: true,
        // 固定悬浮在图表顶部居中，手机端单指长按不被手指遮挡
        position: (_point, _params, _dom, _rect, size) => {
          const x = Math.max(8, (size.viewSize[0] - size.contentSize[0]) / 2);
          return [x, 4];
        },
        backgroundColor: palette.tooltipBg,
        borderColor: palette.line,
        borderWidth: 1,
        padding: [5, 10],
        textStyle: {
          color: palette.tooltipText,
          fontSize: 11.5,
          fontFamily: "'JetBrains Mono', monospace",
        },
        axisPointer: {
          type: 'line',
          lineStyle: {
            color: palette.crosshair,
            width: 1,
            type: 'dashed',
          },
        },
        formatter: (params: unknown) => {
          const list = Array.isArray(params) ? params : [params];
          const first = list[0] as { dataIndex?: number } | undefined;
          const idx = first?.dataIndex ?? -1;
          const pt = displaySeries[idx];
          if (!pt) return '';
          const wlVal = mode === 'absolute' ? pt.water_level : pt.incremental_water_level;
          const idxClose = indexCloseData[idx];
          const idxPart =
            showIndexOverlay && idxClose != null
              ? `&nbsp;&nbsp;指数 <b>${idxClose.toFixed(1)}</b>`
              : '';
          return `${pt.date}&nbsp;&nbsp;份额 <b>${pt.standardized_shares.toFixed(2)}</b> 亿份&nbsp;&nbsp;水位 <b>${wlVal.toFixed(1)}%</b>${idxPart}`;
        },
      },
      xAxis: {
        type: 'category',
        data: dates,
        boundaryGap: false,
        axisLine: { lineStyle: { color: palette.grid } },
        axisTick: { show: false },
        axisLabel: {
          color: palette.axisText,
          fontSize: 10,
          fontFamily: "'JetBrains Mono', monospace",
          margin: 8,
          formatter: (val: string) => (val.length >= 10 ? val.slice(2) : val),
        },
      },
      yAxis: [
        {
          type: 'value',
          name: '亿份',
          nameTextStyle: {
            color: palette.axisText,
            fontSize: 10,
            padding: [0, 26, 0, 0],
          },
          min: leftMin,
          max: leftMax,
          interval: leftInterval,
          axisLine: { show: false },
          axisTick: { show: false },
          splitLine: {
            lineStyle: {
              color: palette.grid,
              type: 'dashed',
            },
          },
          axisLabel: {
            color: palette.axisText,
            fontSize: 10,
            fontFamily: "'JetBrains Mono', monospace",
            formatter: (v: number) =>
              v >= 1000 ? v.toFixed(0) : v >= 100 ? v.toFixed(0) : v.toFixed(1),
          },
        },
        {
          type: 'value',
          min: 0,
          max: 100,
          interval: 20,
          axisLine: { show: false },
          axisTick: { show: false },
          splitLine: { show: false },
          axisLabel: {
            color: palette.axisText,
            fontSize: 10,
            fontFamily: "'JetBrains Mono', monospace",
            formatter: (v: number) => `${Math.round(v)}%`,
          },
        },
        {
          type: 'value',
          scale: true,
          show: false,
          splitLine: { show: false },
        },
      ],
      dataZoom: [
        {
          type: 'inside',
          start: zoomRange.start,
          end: zoomRange.end,
          zoomOnMouseWheel: true,
          moveOnMouseMove: true,
          moveOnMouseWheel: false,
        },
        {
          type: 'slider',
          bottom: 6,
          height: 20,
          start: zoomRange.start,
          end: zoomRange.end,
          borderColor: palette.sliderBorder,
          backgroundColor: palette.sliderBg,
          fillerColor: palette.sliderFill,
          handleSize: '110%',
          handleStyle: {
            color: palette.line,
            borderColor: palette.sliderBorder,
          },
          showDetail: false,
          brushSelect: false,
        },
      ],
      series: [
        {
          name: '标准化份额',
          type: 'line',
          yAxisIndex: 0,
          data: sharesData,
          smooth: 0.2,
          showSymbol: false,
          symbol: 'circle',
          symbolSize: 6,
          lineStyle: {
            width: 2,
            color: palette.line,
          },
          itemStyle: {
            color: palette.line,
          },
          areaStyle: {
            color: new echarts.graphic.LinearGradient(0, 0, 0, 1, [
              { offset: 0, color: palette.areaTop },
              { offset: 1, color: palette.areaBottom },
            ]),
          },
          markLine: {
            silent: true,
            symbol: ['none', 'none'],
            lineStyle: {
              color: palette.peakLine,
              type: 'dotted',
              width: 1,
            },
            label: {
              show: true,
              position: 'insideEndTop',
              color: palette.line,
              fontSize: 10,
              fontFamily: "'JetBrains Mono', monospace",
              formatter: `历史最高 ${summary.max_shares.toFixed(2)}亿`,
            },
            data: [{ yAxis: summary.max_shares }],
          },
        },
        {
          name: '筹码水位',
          type: 'line',
          yAxisIndex: 1,
          data: wlData,
          showSymbol: false,
          lineStyle: { width: 0, opacity: 0 },
          itemStyle: { opacity: 0 },
          silent: true,
        },
        {
          name: '标的指数',
          type: 'line',
          yAxisIndex: 2,
          data: showIndexOverlay ? indexCloseData : [],
          smooth: 0.15,
          showSymbol: false,
          lineStyle: {
            width: 1.4,
            color: theme === 'light' ? 'rgba(217, 119, 6, 0.78)' : 'rgba(245, 158, 11, 0.75)',
            type: 'solid',
          },
          silent: true,
        },
      ],
    };

    chart.setOption(option, true);
  }, [displaySeries, extracted, indexCloseData, mode, showIndexOverlay, theme, zoomRange]);

  const summary = extracted?.summary;
  const activeWaterLevel = summary
    ? mode === 'absolute'
      ? summary.current_water_level
      : summary.current_incremental_water_level
    : 0;
  const clampedBarPct = Math.max(0, Math.min(100, activeWaterLevel));

  return (
    <div className="wl-stack" id="water-level-view">
      {/* 1. 顶部水位总览卡片 */}
      <section className="panel-card wl-overview-card" id="wl-overview-card">
        {loading && (
          <div className="status-box" role="status">
            <div className="spinner" />
            <span>正在加载 {target.label} 筹码水位数据...</span>
          </div>
        )}

        {!loading && error && (
          <div className="status-box" role="alert">
            <strong className="text-up">水位数据加载失败</strong>
            <span>{error}</span>
          </div>
        )}

        {!loading && !error && summary && (
          <>
            <div className="wl-meta-line">
              {summary.is_single_etf ? (
                <span>
                  {summary.label} ({summary.etf_code}) · 单只复权份额 · 共 {summary.trading_days} 天
                </span>
              ) : (
                <span>
                  {summary.label}合计 · 成员 {summary.member_count} 只 · 日合计份额{' '}
                  {summary.trading_days} 天
                </span>
              )}
            </div>

            <div className="wl-core-row">
              <div className="wl-headline-group">
                <div className="wl-value-line">
                  <span className="wl-value-label">水位</span>
                  <span className="wl-value-num mono" id="wl-current-pct">
                    {activeWaterLevel.toFixed(1)}%
                  </span>
                </div>
                <div
                  className="wl-progress-track"
                  role="progressbar"
                  aria-valuenow={Number(clampedBarPct.toFixed(1))}
                  aria-valuemin={0}
                  aria-valuemax={100}
                >
                  <div
                    className="wl-progress-fill"
                    style={{ width: `${clampedBarPct}%` }}
                  />
                </div>
              </div>

              <div className="wl-mode-switch" role="group" aria-label="水位计算口径">
                <button
                  id="wl-mode-absolute"
                  type="button"
                  className={`wl-mode-btn ${mode === 'absolute' ? 'wl-mode-btn--active' : ''}`}
                  onClick={() => setMode('absolute')}
                >
                  绝对水位
                </button>
                <button
                  id="wl-mode-incremental"
                  type="button"
                  className={`wl-mode-btn ${mode === 'incremental' ? 'wl-mode-btn--active' : ''}`}
                  onClick={() => setMode('incremental')}
                >
                  去底仓水位
                </button>
              </div>
            </div>

            <div className="wl-foot-line mono">
              {mode === 'absolute' ? (
                <span>
                  当前 {summary.current_shares.toFixed(2)} / 历史最高{' '}
                  {summary.max_shares.toFixed(2)} 亿份 ({summary.max_date}) · 成员折算已复权
                </span>
              ) : (
                <span>
                  当前 {summary.current_shares.toFixed(2)} / 基准 {summary.actual_base_date} (
                  {summary.base_shares.toFixed(2)}) / 最高 {summary.max_shares.toFixed(2)} 亿份
                </span>
              )}
            </div>
          </>
        )}
      </section>

      {/* 2. 标的胶囊切换栏 (Tag Pills) */}
      <section className="panel-card wl-pills-card" aria-label="筹码水位标的切换">
        <div className="wl-pills-wrap" id="wl-target-pills">
          {WATER_LEVEL_TARGETS.map((item) => {
            const isActive = item.key === target.key;
            return (
              <button
                key={item.key}
                id={`wl-pill-${item.key.replace(':', '-')}`}
                type="button"
                className={`wl-pill ${isActive ? 'wl-pill--active' : ''} ${
                  item.kind === 'single_etf' ? 'wl-pill--etf' : ''
                }`}
                onClick={() => onSelectTarget(item)}
              >
                {item.shortLabel}
              </button>
            );
          })}
        </div>
      </section>

      {/* 3. 周期切换栏 + 双 Y 轴水位面积图 */}
      <section className="panel-card" aria-label="标准化份额与筹码水位面积图">
        <div className="chart-header">
          <div className="period-tabs" role="tablist" aria-label="水位周期切换">
            {WATER_LEVEL_PERIOD_OPTIONS.map((opt) => (
              <button
                key={opt.key}
                id={`wl-period-${opt.key}`}
                type="button"
                role="tab"
                aria-selected={period === opt.key}
                className={`period-tab ${period === opt.key ? 'period-tab--active' : ''}`}
                onClick={() => setPeriod(opt.key)}
              >
                {opt.label}
              </button>
            ))}
          </div>

          <div className="wl-toolbar-right">
            <button
              id="toggle-wl-index-overlay"
              type="button"
              className={`ma-toggle ${!showIndexOverlay ? 'ma-toggle--off' : ''}`}
              onClick={() => setShowIndexOverlay((v) => !v)}
            >
              <span className="ma-dot" style={{ background: '#F59E0B' }} />
              叠加指数
            </button>
            <span className="wl-stock-tag">
              {period === 'day' ? '日度存量' : '期末(LAST)'}
            </span>
          </div>
        </div>

        <div className="quick-range-bar" role="group" aria-label="水位快捷时间区间">
          {WL_QUICK_RANGES.map((r) => (
            <button
              key={r.key}
              id={`wl-range-${r.key}`}
              type="button"
              className={`quick-range-btn ${activeRange === r.key ? 'quick-range-btn--active' : ''}`}
              onClick={() => handleQuickRange(r.key)}
            >
              {r.label}
            </button>
          ))}
        </div>

        <div className="wl-chart-canvas" ref={chartElRef} id="water-level-chart" />

        <div className="chart-hint-bar">
          <span>左轴: 标准化份额(亿份) · 右轴: 水位% · 橙线: 指数</span>
          <span>长按查看明细 · 快捷区间/滑块缩放</span>
        </div>
      </section>

      {/* 4. 口径说明 */}
      <footer className="panel-card methodology-card">
        <div className="methodology-title">筹码水位计算口径</div>
        <p>
          · 标准化复权份额（亿份）= Σ(成分ETF份额 × 收盘净值) / (标的指数收盘点位 / 1000)，同步消除 ETF 单位净值差异、基金拆分/合并折算及指数涨跌影响。
        </p>
        <p>
          · 绝对水位 = 当前份额 / 历史最高份额 × 100%；去底仓水位以 2023-10-23（或上市首日）为 0% 基准，衡量本轮增持筹码留存比例。
        </p>
        <p>
          · 周期聚合规则：份额水位属于“存量”指标，切换周/月/季/年视图时严格取各周期最后一个交易日的期末值（LAST），不做累加。
        </p>
        {dataset?.meta.szse_history_source === 'quarterly_f10' && (
          <p className="quarterly-disclosure" id="wl-quarterly-disclosure">
            · <strong>数据口径标注（早期为季度数据）</strong>：深交所官方日频 ETF 份额归档自{' '}
            {dataset?.meta.szse_daily_start_date || '2026-12-28'} 起完整提供；该日期之前的深市成分 ETF 历史存量基于<strong>公募基金季度报告（季度数据）</strong>还原，自{' '}
            {dataset?.meta.szse_daily_start_date || '2026-12-28'} 起均为深交所官方真实日频份额。
          </p>
        )}
      </footer>
    </div>
  );
};
