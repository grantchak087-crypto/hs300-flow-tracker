import React, { useEffect, useMemo, useRef, useState } from 'react';
import * as echarts from 'echarts';
import type {
  AggregatedBar,
  MaVisibility,
  PeriodKey,
  QuickRangeKey,
  ThemeMode,
  VisibleRangeSummary,
} from '../types/flow';
import {
  PERIOD_OPTIONS,
  calculateMA,
  calculateVisibleRangeSummary,
  formatSignedFlow,
  formatSignedPct,
} from '../utils/aggregation';
import { findExtremeSignalIndices } from '../utils/signals';

const QUICK_RANGES: { key: QuickRangeKey; label: string }[] = [
  { key: '1m', label: '近1月' },
  { key: '3m', label: '近3月' },
  { key: '1y', label: '近1年' },
  { key: 'since_base', label: '23-10以来' },
  { key: 'all', label: '全部' },
];

function computeQuickZoom(bars: AggregatedBar[], key: QuickRangeKey): { start: number; end: number } {
  const n = bars.length;
  if (n <= 1 || key === 'all') return { start: 0, end: 100 };
  const lastDate = bars[n - 1].endDate;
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
  const idx = bars.findIndex((b) => b.endDate >= cutoff);
  if (idx <= 0) return { start: 0, end: 100 };
  return { start: (idx / (n - 1)) * 100, end: 100 };
}

interface LinkedFlowChartProps {
  bars: AggregatedBar[];
  indexName: string;
  period: PeriodKey;
  theme: ThemeMode;
  selectedIndex: number;
  isPinned: boolean;
  onPeriodChange: (period: PeriodKey) => void;
  onSelectIndex: (index: number, pinned?: boolean) => void;
  onResetPin: () => void;
  onVisibleRangeChange: (summary: VisibleRangeSummary | null) => void;
}

function getThemeColors(theme: ThemeMode) {
  if (theme === 'light') {
    return {
      up: '#E11D48',
      down: '#059669',
      ma30: '#D97706',
      ma60: '#0284C7',
      ma250: '#DB2777',
      cumLine: '#0284C7',
      grid: 'rgba(15, 23, 42, 0.065)',
      axisText: '#64748B',
      crosshair: 'rgba(15, 23, 42, 0.35)',
      pointerLabelBg: '#1E293B',
      pointerLabelText: '#F8FAFC',
      sliderBg: 'rgba(15, 23, 42, 0.03)',
      sliderFill: 'rgba(2, 132, 199, 0.14)',
      sliderBorder: 'rgba(15, 23, 42, 0.1)',
      anomalyBorder: '#D97706',
    };
  }
  return {
    up: '#F23645',
    down: '#00B578',
    ma30: '#F59E0B',
    ma60: '#38BDF8',
    ma250: '#F472B6',
    cumLine: '#38BDF8',
    grid: 'rgba(255, 255, 255, 0.055)',
    axisText: '#7D879B',
    crosshair: 'rgba(237, 241, 247, 0.38)',
    pointerLabelBg: '#262E40',
    pointerLabelText: '#EDF1F7',
    sliderBg: 'rgba(255, 255, 255, 0.03)',
    sliderFill: 'rgba(56, 189, 248, 0.16)',
    sliderBorder: 'rgba(255, 255, 255, 0.09)',
    anomalyBorder: '#F59E0B',
  };
}

function getDefaultZoomRange(totalBars: number, period: PeriodKey): { start: number; end: number } {
  if (totalBars <= 1) return { start: 0, end: 100 };
  const targetVisible =
    period === 'day' ? 75 : period === 'week' ? 48 : period === 'month' ? 24 : totalBars;
  if (totalBars <= targetVisible) return { start: 0, end: 100 };
  const startPct = Math.max(0, ((totalBars - targetVisible) / totalBars) * 100);
  return { start: startPct, end: 100 };
}

export const LinkedFlowChart: React.FC<LinkedFlowChartProps> = ({
  bars,
  indexName,
  period,
  theme,
  selectedIndex,
  isPinned,
  onPeriodChange,
  onSelectIndex,
  onResetPin,
  onVisibleRangeChange,
}) => {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const chartRef = useRef<echarts.ECharts | null>(null);
  const zoomRangeRef = useRef<{ start: number; end: number }>({ start: 0, end: 100 });
  const barsRef = useRef<AggregatedBar[]>(bars);
  useEffect(() => {
    barsRef.current = bars;
  }, [bars]);

  const [maVisible, setMaVisible] = useState<MaVisibility>({
    ma30: true,
    ma60: true,
    ma250: true,
  });
  const [showCumLine, setShowCumLine] = useState<boolean>(true);
  const [showSignals, setShowSignals] = useState<boolean>(true);
  const [rangeState, setRangeState] = useState<{
    period: PeriodKey;
    barsLen: number;
    range: QuickRangeKey | null;
  }>({ period: 'day', barsLen: 0, range: '3m' });
  const activeRange: QuickRangeKey | null =
    rangeState.period === period && rangeState.barsLen === bars.length
      ? rangeState.range
      : period === 'day'
        ? '3m'
        : null;

  const ma30 = useMemo(() => calculateMA(bars, 30), [bars]);
  const ma60 = useMemo(() => calculateMA(bars, 60), [bars]);
  const ma250 = useMemo(() => calculateMA(bars, 250), [bars]);

  const activeIndex = Math.max(0, Math.min(bars.length - 1, selectedIndex));
  const activeBar = bars[activeIndex];

  // 计算并上报当前缩放窗口内的累计资金流
  const emitVisibleRange = (startPct: number, endPct: number, currentBars: AggregatedBar[]) => {
    if (!currentBars.length) {
      onVisibleRangeChange(null);
      return;
    }
    const maxIdx = currentBars.length - 1;
    const startIdx = Math.round((startPct / 100) * maxIdx);
    const endIdx = Math.round((endPct / 100) * maxIdx);
    const summary = calculateVisibleRangeSummary(currentBars, startIdx, endIdx);
    onVisibleRangeChange(summary);
  };

  const handleQuickRange = (key: QuickRangeKey) => {
    const next = computeQuickZoom(bars, key);
    zoomRangeRef.current = next;
    setRangeState({ period, barsLen: bars.length, range: key });
    emitVisibleRange(next.start, next.end, bars);
    if (chartRef.current) {
      chartRef.current.dispatchAction({
        type: 'dataZoom',
        start: next.start,
        end: next.end,
      });
    }
  };

  // 切换周期时重置默认缩放范围
  useEffect(() => {
    const def = getDefaultZoomRange(bars.length, period);
    zoomRangeRef.current = def;
    emitVisibleRange(def.start, def.end, bars);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [period, bars]);

  // 初始化 ECharts 实例与事件监听
  useEffect(() => {
    const el = containerRef.current;
    if (!el) return;

    const chart = echarts.init(el, undefined, { renderer: 'canvas' });
    chartRef.current = chart;

    const handleResize = () => {
      chart.resize();
    };
    window.addEventListener('resize', handleResize);

    const resizeObserver = new ResizeObserver(() => {
      chart.resize();
    });
    resizeObserver.observe(el);

    // 监听缩放和平移事件，实时重算可见区间累计净流入
    chart.on('datazoom', () => {
      const opt = chart.getOption() as {
        dataZoom?: Array<{ start?: number; end?: number; startValue?: number; endValue?: number }>;
      };
      const dz = opt.dataZoom?.[0];
      if (!dz) return;
      const startPct = typeof dz.start === 'number' ? dz.start : zoomRangeRef.current.start;
      const endPct = typeof dz.end === 'number' ? dz.end : zoomRangeRef.current.end;
      zoomRangeRef.current = { start: startPct, end: endPct };
      emitVisibleRange(startPct, endPct, barsRef.current);
    });

    // 十字光标联动（桌面 hover / 移动端单指长按拖动）
    chart.on('updateAxisPointer', (event: unknown) => {
      const ev = event as { axesInfo?: Array<{ value?: number }> };
      const idx = ev.axesInfo?.[0]?.value;
      if (typeof idx === 'number' && idx >= 0 && idx < barsRef.current.length) {
        onSelectIndex(idx, false);
      }
    });

    // 点击锁定某交易日，便于手机端查看下方成分拆解
    chart.on('click', (params: { dataIndex?: number }) => {
      if (
        typeof params.dataIndex === 'number' &&
        params.dataIndex >= 0 &&
        params.dataIndex < barsRef.current.length
      ) {
        onSelectIndex(params.dataIndex, true);
      }
    });

    return () => {
      window.removeEventListener('resize', handleResize);
      resizeObserver.disconnect();
      chart.dispose();
      chartRef.current = null;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // 渲染和更新 ECharts 配置
  useEffect(() => {
    const chart = chartRef.current;
    if (!chart || !bars.length) return;

    const colors = getThemeColors(theme);
    const categories = bars.map((b) => b.label);
    const ohlcData = bars.map((b) => [b.open, b.close, b.low, b.high]);
    const flowValues = bars.map((b) => b.totalNetFlow);
    const flowData = bars.map((b) => ({
      value: b.totalNetFlow,
      itemStyle: {
        color: b.totalNetFlow >= 0 ? colors.up : colors.down,
        borderColor: b.hasAnomaly ? colors.anomalyBorder : 'transparent',
        borderWidth: b.hasAnomaly ? 1.5 : 0,
        borderRadius: b.totalNetFlow >= 0 ? [2, 2, 0, 0] : [0, 0, 2, 2],
      },
    }));

    // 累计净流入折线数据
    let runningCum = 0;
    const cumFlowData = bars.map((b) => {
      runningCum += b.totalNetFlow;
      return Number(runningCum.toFixed(2));
    });

    // 极端护盘/派发日标注点（仅日K且开启开关时展示）
    const signalMarkPoints: NonNullable<echarts.MarkPointComponentOption['data']> = [];
    if (showSignals && period === 'day') {
      const { buyIndices, sellIndices } = findExtremeSignalIndices(flowValues);
      for (const idx of buyIndices) {
        signalMarkPoints.push({
          name: '护盘',
          coord: [idx, bars[idx].low],
          value: '护',
          symbol: 'pin',
          symbolSize: 22,
          symbolRotate: 180,
          symbolOffset: [0, 12],
          itemStyle: { color: colors.up },
          label: { color: '#fff', fontSize: 9, fontWeight: 700, offset: [0, 1] },
        });
      }
      for (const idx of sellIndices) {
        signalMarkPoints.push({
          name: '派发',
          coord: [idx, bars[idx].high],
          value: '卖',
          symbol: 'pin',
          symbolSize: 22,
          symbolOffset: [0, -10],
          itemStyle: { color: colors.down },
          label: { color: '#fff', fontSize: 9, fontWeight: 700, offset: [0, -1] },
        });
      }
    }

    const option: echarts.EChartsOption = {
      animation: false,
      backgroundColor: 'transparent',
      axisPointer: {
        link: [{ xAxisIndex: 'all' }],
        lineStyle: {
          color: colors.crosshair,
          width: 1,
          type: 'dashed',
        },
        label: {
          backgroundColor: colors.pointerLabelBg,
          color: colors.pointerLabelText,
          fontFamily: "'JetBrains Mono', monospace",
          fontSize: 10,
        },
      },
      tooltip: {
        trigger: 'axis',
        axisPointer: {
          type: 'cross',
        },
        // 将详细数值放到图表顶部固定信息条，避免手机端浮层挡住手指和 K 线
        formatter: () => '',
        backgroundColor: 'transparent',
        borderWidth: 0,
        padding: 0,
        extraCssText: 'box-shadow:none;pointer-events:none;',
      },
      grid: [
        {
          left: 48,
          right: 12,
          top: 14,
          height: '53%',
        },
        {
          left: 48,
          right: 12,
          top: '70%',
          height: '19%',
        },
      ],
      xAxis: [
        {
          type: 'category',
          gridIndex: 0,
          data: categories,
          boundaryGap: true,
          axisLine: { lineStyle: { color: colors.grid } },
          axisTick: { show: false },
          axisLabel: { show: false },
          splitLine: { show: false },
          axisPointer: {
            label: { show: false },
          },
        },
        {
          type: 'category',
          gridIndex: 1,
          data: categories,
          boundaryGap: true,
          axisLine: { lineStyle: { color: colors.grid } },
          axisTick: { show: false },
          axisLabel: {
            color: colors.axisText,
            fontSize: 10,
            fontFamily: "'JetBrains Mono', monospace",
            margin: 6,
            formatter: (val: string) => {
              if (period === 'day' || period === 'week') {
                return val.length >= 10 ? val.slice(2) : val;
              }
              return val;
            },
          },
          splitLine: { show: false },
        },
      ],
      yAxis: [
        {
          type: 'value',
          gridIndex: 0,
          scale: true,
          splitNumber: 4,
          axisLine: { show: false },
          axisTick: { show: false },
          splitLine: {
            lineStyle: {
              color: colors.grid,
              type: 'dashed',
            },
          },
          axisLabel: {
            color: colors.axisText,
            fontSize: 10,
            fontFamily: "'JetBrains Mono', monospace",
            formatter: (v: number) => Math.round(v).toString(),
          },
        },
        {
          type: 'value',
          gridIndex: 1,
          scale: true,
          splitNumber: 2,
          axisLine: { show: false },
          axisTick: { show: false },
          splitLine: {
            lineStyle: {
              color: colors.grid,
              type: 'dashed',
            },
          },
          axisLabel: {
            color: colors.axisText,
            fontSize: 10,
            fontFamily: "'JetBrains Mono', monospace",
            formatter: (v: number) => `${v > 0 ? '+' : ''}${Math.round(v)}`,
          },
        },
        {
          type: 'value',
          gridIndex: 1,
          scale: true,
          show: false,
          splitLine: { show: false },
        },
      ],
      dataZoom: [
        {
          type: 'inside',
          xAxisIndex: [0, 1],
          start: zoomRangeRef.current.start,
          end: zoomRangeRef.current.end,
          zoomOnMouseWheel: true,
          moveOnMouseMove: true,
          moveOnMouseWheel: false,
          preventDefaultMouseMove: true,
        },
        {
          type: 'slider',
          xAxisIndex: [0, 1],
          bottom: 4,
          height: 18,
          start: zoomRangeRef.current.start,
          end: zoomRangeRef.current.end,
          borderColor: colors.sliderBorder,
          backgroundColor: colors.sliderBg,
          fillerColor: colors.sliderFill,
          handleSize: '110%',
          handleStyle: {
            color: colors.axisText,
            borderColor: colors.sliderBorder,
          },
          showDetail: false,
          brushSelect: false,
        },
      ],
      series: [
        {
          name: indexName,
          type: 'candlestick',
          xAxisIndex: 0,
          yAxisIndex: 0,
          data: ohlcData,
          itemStyle: {
            color: colors.up,
            color0: colors.down,
            borderColor: colors.up,
            borderColor0: colors.down,
          },
          markPoint: signalMarkPoints.length
            ? {
                silent: true,
                data: signalMarkPoints,
              }
            : undefined,
        },
        {
          name: 'MA30',
          type: 'line',
          xAxisIndex: 0,
          yAxisIndex: 0,
          data: maVisible.ma30 ? ma30 : [],
          smooth: false,
          showSymbol: false,
          lineStyle: { width: 1.25, color: colors.ma30 },
        },
        {
          name: 'MA60',
          type: 'line',
          xAxisIndex: 0,
          yAxisIndex: 0,
          data: maVisible.ma60 ? ma60 : [],
          smooth: false,
          showSymbol: false,
          lineStyle: { width: 1.25, color: colors.ma60 },
        },
        {
          name: 'MA250',
          type: 'line',
          xAxisIndex: 0,
          yAxisIndex: 0,
          data: maVisible.ma250 ? ma250 : [],
          smooth: false,
          showSymbol: false,
          lineStyle: { width: 1.35, color: colors.ma250 },
        },
        {
          name: '净流入(亿)',
          type: 'bar',
          xAxisIndex: 1,
          yAxisIndex: 1,
          barMaxWidth: 16,
          data: flowData,
        },
        {
          name: '累计净流入',
          type: 'line',
          xAxisIndex: 1,
          yAxisIndex: 2,
          data: showCumLine ? cumFlowData : [],
          smooth: 0.2,
          showSymbol: false,
          lineStyle: { width: 1.5, color: colors.cumLine },
          silent: true,
        },
      ],
    };

    chart.setOption(option, true);
  }, [bars, indexName, ma30, ma60, ma250, maVisible, period, showCumLine, showSignals, theme]);

  const toggleMa = (key: keyof MaVisibility) => {
    setMaVisible((prev) => ({ ...prev, [key]: !prev[key] }));
  };

  const activeMa30 = ma30[activeIndex];
  const activeMa60 = ma60[activeIndex];
  const activeMa250 = ma250[activeIndex];

  const flowColorClass =
    activeBar && activeBar.totalNetFlow > 0.0001
      ? 'text-up'
      : activeBar && activeBar.totalNetFlow < -0.0001
        ? 'text-down'
        : 'text-neutral';

  const pctColorClass =
    activeBar && activeBar.pctChg > 0.0001
      ? 'text-up'
      : activeBar && activeBar.pctChg < -0.0001
        ? 'text-down'
        : 'text-neutral';

  return (
    <section className="panel-card" aria-label="指数 K线与资金流向联动双图">
      {/* 周期切换与均线/叠加图例 */}
      <div className="chart-header">
        <div className="period-tabs" role="tablist" aria-label="K线周期切换">
          {PERIOD_OPTIONS.map((opt) => (
            <button
              key={opt.key}
              id={`period-tab-${opt.key}`}
              type="button"
              role="tab"
              aria-selected={period === opt.key}
              className={`period-tab ${period === opt.key ? 'period-tab--active' : ''}`}
              onClick={() => onPeriodChange(opt.key)}
            >
              {opt.label}
            </button>
          ))}
        </div>

        <div className="ma-legend-row" aria-label="均线与叠加开关">
          <button
            id="toggle-ma30"
            type="button"
            className={`ma-toggle mono ${!maVisible.ma30 ? 'ma-toggle--off' : ''}`}
            onClick={() => toggleMa('ma30')}
          >
            <span className="ma-dot" style={{ background: 'var(--ma30-color)' }} />
            MA30 {activeMa30 !== null ? activeMa30.toFixed(0) : '--'}
          </button>
          <button
            id="toggle-ma60"
            type="button"
            className={`ma-toggle mono ${!maVisible.ma60 ? 'ma-toggle--off' : ''}`}
            onClick={() => toggleMa('ma60')}
          >
            <span className="ma-dot" style={{ background: 'var(--ma60-color)' }} />
            MA60 {activeMa60 !== null ? activeMa60.toFixed(0) : '--'}
          </button>
          <button
            id="toggle-ma250"
            type="button"
            className={`ma-toggle mono ${!maVisible.ma250 ? 'ma-toggle--off' : ''}`}
            onClick={() => toggleMa('ma250')}
          >
            <span className="ma-dot" style={{ background: 'var(--ma250-color)' }} />
            MA250 {activeMa250 !== null ? activeMa250.toFixed(0) : '--'}
          </button>
          <button
            id="toggle-cum-line"
            type="button"
            className={`ma-toggle ${!showCumLine ? 'ma-toggle--off' : ''}`}
            onClick={() => setShowCumLine((v) => !v)}
          >
            <span className="ma-dot" style={{ background: '#38BDF8' }} />
            累计曲线
          </button>
          {period === 'day' && (
            <button
              id="toggle-signal-marks"
              type="button"
              className={`ma-toggle ${!showSignals ? 'ma-toggle--off' : ''}`}
              onClick={() => setShowSignals((v) => !v)}
            >
              <span className="ma-dot" style={{ background: 'var(--flow-up)' }} />
              护盘标注
            </button>
          )}
        </div>
      </div>

      {/* 快捷时间区间胶囊 */}
      <div className="quick-range-bar" role="group" aria-label="快捷时间区间">
        {QUICK_RANGES.map((r) => (
          <button
            key={r.key}
            id={`flow-range-${r.key}`}
            type="button"
            className={`quick-range-btn ${activeRange === r.key ? 'quick-range-btn--active' : ''}`}
            onClick={() => handleQuickRange(r.key)}
          >
            {r.label}
          </button>
        ))}
      </div>

      {/* 十字光标联动实时读数条 */}
      {activeBar && (
        <div className="crosshair-bar" id="crosshair-readout">
          <div className="crosshair-metrics mono">
            <span className="crosshair-date">
              {period === 'day'
                ? activeBar.label
                : `${activeBar.label} (${activeBar.startDate.slice(5)}~${activeBar.endDate.slice(5)})`}
            </span>
            <span className="crosshair-item">
              <span className="crosshair-item-label">收</span>
              <span className={pctColorClass}>{activeBar.close.toFixed(2)}</span>
            </span>
            <span className="crosshair-item">
              <span className="crosshair-item-label">幅</span>
              <span className={pctColorClass}>{formatSignedPct(activeBar.pctChg)}</span>
            </span>
            <span className="crosshair-item">
              <span className="crosshair-item-label">高</span>
              <span>{activeBar.high.toFixed(1)}</span>
            </span>
            <span className="crosshair-item">
              <span className="crosshair-item-label">低</span>
              <span>{activeBar.low.toFixed(1)}</span>
            </span>
            <span className="crosshair-item">
              <span className="crosshair-item-label">净流入</span>
              <span className={flowColorClass}>
                {formatSignedFlow(activeBar.totalNetFlow)}亿
              </span>
            </span>
          </div>

          {isPinned && activeIndex !== bars.length - 1 && (
            <button
              id="btn-reset-pin"
              type="button"
              className="reset-pin-btn"
              onClick={onResetPin}
            >
              回到最新
            </button>
          )}
        </div>
      )}

      {/* ECharts 双图画布 */}
      <div className="chart-canvas-wrap" ref={containerRef} id="linked-flow-chart" />

      <div className="chart-hint-bar">
        <span>主图: {indexName} K线 · 附图: 红绿柱(日流) + 蓝线(累计)</span>
        <span>快捷区间 / 双指缩放 · 点击锁定日期</span>
      </div>
    </section>
  );
};
