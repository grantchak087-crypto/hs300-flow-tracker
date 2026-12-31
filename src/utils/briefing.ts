import type { BasketId, FlowDataset, MarketRankDataset } from '../types/flow';
import { ALL_BASKET_OPTIONS } from './waterLevel';
import { formatSignedFlow } from './format';

/**
 * 生成适合微信/笔记一键粘贴的每日盘后资金复盘简报。
 */
export function buildDailyBriefingText(
  datasets: Partial<Record<BasketId, FlowDataset>>,
  marketRank: MarketRankDataset | null,
): string {
  const latestDate =
    datasets.hs300?.meta.latest_date ||
    marketRank?.meta.latest_date ||
    new Date().toISOString().slice(0, 10);

  const lines: string[] = [
    `📊 A股ETF国家队资金流向盘后简报 (${latestDate})`,
    '━━━━━━━━━━━━━━━━',
    '【七大宽基核心资金 & 筹码水位】',
  ];

  let broadSum1d = 0;
  for (const opt of ALL_BASKET_OPTIONS) {
    const ds = datasets[opt.id];
    if (!ds || ds.records.length === 0) continue;
    const latest = ds.records[ds.records.length - 1];
    const sum5 = ds.records.slice(-5).reduce((s, r) => s + r.total_net_flow, 0);
    const wl = ds.summary?.current_water_level;
    broadSum1d += latest.total_net_flow;
    lines.push(
      `· ${opt.label}：当日 ${formatSignedFlow(latest.total_net_flow)}亿 | 5日 ${formatSignedFlow(sum5)}亿 | 水位 ${wl !== undefined ? `${wl.toFixed(1)}%` : '--'}`,
    );
  }
  lines.push(`▶ 七大宽基当日合计：${formatSignedFlow(broadSum1d)} 亿元`);

  if (marketRank && marketRank.etfs.length > 0) {
    lines.push('');
    lines.push(
      `【全市场 ${marketRank.meta.total_etfs} 只 ETF 当日净流入：${formatSignedFlow(marketRank.summary.total_flow_1d)} 亿】`,
    );
    const topIn = [...marketRank.etfs].sort((a, b) => b.f1 - a.f1).slice(0, 3);
    const topOut = [...marketRank.etfs].sort((a, b) => a.f1 - b.f1).slice(0, 3);
    lines.push(
      `🔥 吸金前三：${topIn.map((e) => `${e.n}(${formatSignedFlow(e.f1)}亿)`).join('、')}`,
    );
    lines.push(
      `❄️ 流出前三：${topOut.map((e) => `${e.n}(${formatSignedFlow(e.f1)}亿)`).join('、')}`,
    );
  }

  return lines.join('\n');
}
