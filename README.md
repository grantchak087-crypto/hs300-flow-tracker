# 国家队核心宽基 ETF 资金流向每日追踪（H5 零服务器方案）

移动端优先的金融终端 H5 Web 应用，基于 **Python + GitHub Actions + Vite/React + ECharts** 构建，完全静态化部署，**零服务器成本**。

## 核心特性

- **四大核心指数一键切换**：页面左上角内置指数切换按钮，同步追踪 **沪深300**（`510300 / 510310 / 510330 / 159919`）、**科创50**（`588000 / 588080 / 588050 / 588090`）、**创业板**（`159915 / 159949 / 159952 / 159977`）与 **中证A500**（`512050 / 159338 / 560510 / 159339`），并可在 `config/etf_basket.json` 中自由增减。
- **零后端静态架构**：GitHub Actions 每日定时拉取交易所盘后 ETF 总份额与收盘价，增量更新静态文件 `public/data/*.json`，前端直接读取 JSON 渲染。
- **异常值自动保护**：当单只 ETF 单日份额变动超过 ±40% 且收盘价反向变动超过 20%（基金拆分/合并）时，自动标记并按总规模变动平滑剔除假天量柱。
- **移动端 H5 终端交互**：
  - 深色金融终端主题（默认），支持一键切换浅色模式，A 股红涨绿跌配色 + 等宽数字对齐。
  - 顶部 KPI 看板：当日净流入、近 5 日累计、近 20 日累计，以及**随图表双指缩放/拖动实时重算的可见区间累计净流入**。
  - 联动双图：支持 `日K / 周K / 月K / 季K / 年K` 切换（下方资金柱自动按周期汇总），主图叠加 `MA30 / MA60 / MA250`（可点击图例开关），支持十字光标联动与点击锁定交易日。
  - 底部成分拆解：按净流入绝对值排序展示每只 ETF 的总份额、份额变动（万份）与估算净流入（亿元）。

---

## 目录结构

```text
hs300-flow-tracker/
├── .github/workflows/
│   ├── update-data.yml        # 每个交易日 21:00 及次日 08:30 (BJT) 自动抓数并提交 JSON
│   └── deploy-pages.yml       # 推送 main 分支后自动打包发布 GitHub Pages
├── config/
│   └── etf_basket.json        # ETF 篮子与异常值保护配置（可扩展至上证50/中证500/中证1000）
├── public/data/
│   └── hs300_flow.json        # 前端读取的静态数据文件（默认内置 300 个交易日仿真数据）
├── scripts/
│   ├── fetch_data.py          # 真实数据抓取脚本（支持增量/全量/重试/节假日跳过/校验）
│   ├── generate_sample_data.py# 仿真测试数据生成脚本
│   └── requirements.txt       # Python 依赖（akshare / requests / pandas）
├── src/
│   ├── components/
│   │   ├── KpiHeader.tsx      # 顶部 KPI 看板（含可见区间动态累计）
│   │   ├── LinkedFlowChart.tsx# ECharts K线 + 资金柱联动双图
│   │   └── EtfBreakdownList.tsx# 底部成分 ETF 拆解列表
│   ├── styles/index.css       # 深浅双主题金融终端样式系统
│   ├── types/flow.ts          # TypeScript 类型定义
│   └── utils/aggregation.ts   # 周/月/季/年 K 线与资金聚合、MA 均线、区间累计计算
└── vite.config.ts             # 已配置 base: './'，直接兼容 GitHub Pages 子路径
```

---

## 1. 本地启动与预览（内置仿真数据立即可用）

项目已内置 300 个交易日的仿真测试数据（`public/data/hs300_flow.json`，含模拟拆分异常日），无需配置后端即可立刻预览：

```bash
# 1. 安装前端依赖
npm install

# 2. 启动本地开发服务器
npm run dev

# 3. 打包生产静态资源（输出至 dist/）
npm run build
```

如需重新生成仿真测试数据：

```bash
python3 scripts/generate_sample_data.py
```

---

## 2. 手动运行 Python 抓取真实历史数据

在推送到 GitHub 之前（或本地测试时），可手动拉取一次全量真实历史数据替换内置仿真数据：

```bash
# 1. 安装 Python 依赖（建议使用虚拟环境）
python3 -m venv .venv
source .venv/bin/activate
pip install -r scripts/requirements.txt

# 2. 校验现有 JSON 与异常值保护自检（不联网）
python3 scripts/fetch_data.py --validate-only

# 3. 手动拉取近 360 个交易日全量真实历史数据（建议 >= 260 以完整展示 MA250）
python3 scripts/fetch_data.py --mode full --days 360

# 4. 后续每日增量更新（自动跳过非交易日与未披露完整的日期）
python3 scripts/fetch_data.py --mode incremental
```

### 计算口径
- **单只 ETF 每日份额变化（万份）** = `当日总份额(万份) - 上一交易日总份额(万份)`
- **单只 ETF 每日净流入（亿元）** = `每日份额变化(万份) × 当日收盘价(不复权) / 10000`
- **篮子净流入合计（亿元）** = 当日篮子内所有 ETF 净流入之和

---

## 3. 推送到 GitHub 开启 Actions 自动更新 + GitHub Pages 部署

### 第一步：初始化并推送代码到 GitHub

```bash
git init
git branch -M main
git add .
git commit -m "feat: init hs300 national team etf flow tracker"
git remote add origin https://github.com/<你的用户名>/<你的仓库名>.git
git push -u origin main
```

### 第二步：开启 GitHub Actions 写入权限（用于自动提交每日 JSON）

1. 打开仓库页面，进入 **Settings → Actions → General**。
2. 滚动到 **Workflow permissions**，勾选 **Read and write permissions**，点击 **Save**。

### 第三步：首次在云端一键跑通全量历史数据

1. 进入仓库 **Actions** 标签页，选择左侧 **Update HS300 ETF Flow Data**。
2. 点击右上角 **Run workflow**：
   - `mode` 选择 `full`
   - `days` 填写 `360`（或你需要的回溯交易日数）
3. 等待约 1~2 分钟运行完毕，Action 会自动把真实历史数据提交到 `public/data/hs300_flow.json`。
4. 之后每个交易日 **北京时间 21:00** 与 **次日 08:30** 都会自动增量更新（若盘后份额延迟披露，次日 08:30 会自动补齐）。

### 第四步：开启 GitHub Pages 自动部署

1. 进入仓库 **Settings → Pages**。
2. 在 **Build and deployment → Source** 中选择 **GitHub Actions**。
3. 每次 `main` 分支有代码或数据更新提交时，`.github/workflows/deploy-pages.yml` 会自动打包并发布到 `https://<你的用户名>.github.io/<你的仓库名>/`，手机浏览器打开即可直接使用（支持“添加到主屏幕”作为类 App 体验）。

> 若使用 **Vercel** 或 **Cloudflare Pages**：直接导入 GitHub 仓库，Build Command 填 `npm run build`，Output Directory 填 `dist` 即可自动监听数据提交并重新发布。

---

## 4. 扩展追踪篮子（如上证50 / 中证500 / 中证1000）

编辑 `config/etf_basket.json`，在对应篮子中添加或修改 ETF 代码（`exchange` 为 `SH` 或 `SZ`），并将 `enabled` 设为 `true`，运行：

```bash
python3 scripts/fetch_data.py --basket sz50 --mode full --days 360
```

即可生成对应的 `public/data/sz50_flow.json`。
