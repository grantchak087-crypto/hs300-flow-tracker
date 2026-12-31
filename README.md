# 宽基 ETF 资金流向与全市场申赎追踪（H5 零服务器方案 v2.0）

移动端优先的金融终端 H5 Web 应用，基于 **Python + GitHub Actions + Vite/React/TypeScript + ECharts** 构建，完全静态化部署在 GitHub Pages，**零服务器成本**。

## 核心特性

- **7 大宽基指数全量覆盖（2012 年至今）**：一键切换追踪 **沪深300**（`hs300`）、**上证50**（`sz50`）、**中证500**（`zz500`）、**中证1000**（`zz1000`）、**中证A500**（`a500`）、**科创50**（`kc50`）、**创业板指**（`cyb`）。
- **4 大核心视图（顶部导航切换）**：
  1. **宽基总览**：7 大宽基当日/5日/20日资金流向、国家队筹码水位一览与一键复制盘后简报。
  2. **资金流向**：顶部 KPI 看板 + 交易信号条（连续流入/流出/放量异动）+ K 线/资金柱联动双图（`日K / 周K / 月K / 季K / 年K`、快捷区间、`MA30/60/250`、累计曲线与极端信号点开关）+ 成分 ETF 拆解（支持自选星标，本地 `localStorage` 持久化）。
  3. **筹码水位**：标准化总份额与相对历史高点水位走势，支持叠加对应宽基指数走势（第 3 根 Y 轴）与快捷区间切换。
  4. **全市场榜**：覆盖沪深两市 **1,700+ 只 ETF**（宽基 / 行业主题 / 跨境 / 商品 / 债券货币），展示当日/5日/20日净流入、规模、连涨连跌天数与近 10 日缩略柱。
- **数据口径与历史回填说明**：
  - 上交所：通过上交所公开接口 `query.sse.com.cn` 拉取每日总份额。
  - 深交所：2017-01-03 起使用深交所官方日频接口 `scsj_fund_jjgm`；更早年份使用天天基金 F10 季报份额插值兜底（页面底部保留季度数据披露说明）。
  - 跨日份额拆分/合并清洗：自动识别并修复 T 日份额变动、T+1 日价格调整导致的假巨额流入流出。
  - **全市场榜估算口径**：`market_etf_rank.json` 基于两市每日份额与新浪实时现货快照价估算，当日（`f1`）为准确收盘价口径，近 5 日/20 日累计（`f5/f20`）为按最新收盘价估算值（用于快速横向对比排行）。
- **零后端自动更新**：GitHub Actions 每个交易日北京时间 **21:00** 与次日 **08:30** 自动增量抓取数据、校验提交并内联部署 GitHub Pages。

---

## 目录结构

```text
hs300-flow-tracker/
├── .github/workflows/
│   ├── update-data.yml          # 自动抓数、提交 JSON 并在 main 分支内联部署 Pages
│   └── deploy-pages.yml         # 人工推送 main 分支后自动构建发布 GitHub Pages
├── config/
│   └── etf_basket.json          # 7 大宽基 ETF 篮子与异常值保护配置
├── public/data/
│   ├── *_flow.json              # 7 大宽基日度历史数据（2012 年至今）
│   └── market_etf_rank.json     # 沪深两市全市场 ETF 申赎榜数据
├── scripts/
│   ├── fetch_data.py            # 数据抓取脚本（支持增量/全量/单篮子/全市场榜/校验）
│   └── requirements.txt         # Python 依赖（akshare / requests / pandas）
├── src/
│   ├── components/
│   │   ├── BroadOverviewView.tsx # 7 大宽基总览视图
│   │   ├── KpiHeader.tsx         # KPI 看板与交易信号条
│   │   ├── LinkedFlowChart.tsx   # K线 + 资金柱联动双图
│   │   ├── WaterLevelView.tsx    # 筹码水位与指数叠加视图
│   │   ├── MarketRankView.tsx    # 全市场 ETF 申赎榜视图
│   │   └── EtfBreakdownList.tsx  # 成分 ETF 拆解与自选星标
│   ├── hooks/useWatchlist.ts     # 自选 ETF 本地持久化 Hook
│   ├── utils/                    # 聚合、信号、水位、简报与格式化工具
│   ├── types/flow.ts             # TypeScript 类型定义
│   └── styles/index.css          # 深浅双主题 A 股金融终端样式（红涨绿跌）
└── vite.config.ts                # base: './'，兼容 GitHub Pages 子路径
```

---

## 常用命令

### 前端开发与构建

```bash
npm install
npm run dev      # 本地开发
npm run build    # TypeScript 检查 + Vite 生产打包（输出至 dist/）
```

### 数据抓取与校验

```bash
# 1. 仅校验现有 JSON 数据（不联网）
python3 scripts/fetch_data.py --validate-only

# 2. 增量更新全部 7 个宽基 + 全市场申赎榜
python3 scripts/fetch_data.py --mode incremental --all

# 3. 仅更新全市场 ETF 申赎榜
python3 scripts/fetch_data.py --market-rank-only

# 4. 更新单个篮子（例如创业板）
python3 scripts/fetch_data.py --mode incremental --basket cyb

# 5. 全量历史回填（从 2012-01-01 起）
python3 scripts/fetch_data.py --mode full --all --start-date 2012-01-01
```

---

## 版本备份与回退

项目已保留完整的 v1.0 稳定版备份（Git 标签 `v1.0-stable` 与分支 `backup/v1.0-stable`）。如需临时查看或回退：

```bash
# 切换到 v1.0 稳定版查看
git checkout v1.0-stable

# 或基于 v1.0 创建回退分支
git checkout -b rollback/v1.0 v1.0-stable
```
