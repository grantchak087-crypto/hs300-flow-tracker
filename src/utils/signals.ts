import type { DailyFlowRecord, FlowSignalInfo } from '../types/flow';

/**
 * 基于历史资金流向分布，计算当前交易日的护盘/派发强度分位数与连买/连卖天数。
 */
export function computeFlowSignal(records: DailyFlowRecord[]): FlowSignalInfo | null {
  if (!records || records.length < 5) return null;

  const latest = records[records.length - 1];
  const latestFlow = latest.total_net_flow;

  // 近 1 年（250 交易日）分位数
  const window250 = records.slice(-250).map((r) => r.total_net_flow);
  const leCount = window250.filter((v) => v <= latestFlow).length;
  const percentile1y = Math.round((leCount / window250.length) * 100);

  // 连续净流入/流出天数
  let streak = 0;
  for (let i = records.length - 1; i >= 0; i -= 1) {
    const fv = records[i].total_net_flow;
    if (fv > 0.05) {
      if (streak < 0) break;
      streak += 1;
    } else if (fv < -0.05) {
      if (streak > 0) break;
      streak -= 1;
    } else {
      break;
    }
  }

  let level: FlowSignalInfo['level'] = 'neutral';
  let badgeText = '常态波动';
  if (percentile1y >= 92 && latestFlow > 5) {
    level = 'strong_buy';
    badgeText = '显著护盘信号';
  } else if ((percentile1y >= 80 && latestFlow > 2) || streak >= 4) {
    level = 'buy';
    badgeText = streak >= 4 ? `连续吸金 ${streak} 日` : '偏强流入';
  } else if (percentile1y <= 8 && latestFlow < -5) {
    level = 'strong_sell';
    badgeText = '显著派发警惕';
  } else if ((percentile1y <= 20 && latestFlow < -2) || streak <= -4) {
    level = 'sell';
    badgeText = streak <= -4 ? `连续流出 ${Math.abs(streak)} 日` : '偏弱流出';
  }

  const streakStr =
    streak >= 2
      ? `连买 ${streak} 日`
      : streak <= -2
        ? `连卖 ${Math.abs(streak)} 日`
        : '单日切换';

  return {
    percentile1y,
    streak,
    level,
    badgeText,
    detailText: `近1年 ${percentile1y}% 分位 · ${streakStr}`,
  };
}

/**
 * 找出序列中用于 K 线图标注的极端护盘/派发日索引（前 2% 大买与前 2% 大卖，且间隔至少 5 根 K 线）。
 */
export function findExtremeSignalIndices(
  flows: number[],
): { buyIndices: number[]; sellIndices: number[] } {
  if (flows.length < 30) return { buyIndices: [], sellIndices: [] };
  const sorted = [...flows].sort((a, b) => a - b);
  const highTh = sorted[Math.floor(sorted.length * 0.98)];
  const lowTh = sorted[Math.floor(sorted.length * 0.02)];

  const buyIndices: number[] = [];
  const sellIndices: number[] = [];
  let lastBuy = -10;
  let lastSell = -10;

  for (let i = 0; i < flows.length; i += 1) {
    const v = flows[i];
    if (v >= highTh && v > 10 && i - lastBuy >= 5) {
      buyIndices.push(i);
      lastBuy = i;
    } else if (v <= lowTh && v < -10 && i - lastSell >= 5) {
      sellIndices.push(i);
      lastSell = i;
    }
  }
  return { buyIndices, sellIndices };
}
