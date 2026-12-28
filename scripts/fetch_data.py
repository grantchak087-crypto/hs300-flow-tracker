#!/usr/bin/env python3
"""
沪深300国家队资金流向每日自动抓取与增量更新脚本（零服务器架构数据层）

数据源策略（内置重试与双源容灾）：
  1. 指数日线 OHLCV：优先 akshare (index_zh_a_hist)，降级直连东方财富历史 K 线接口。
  2. ETF 日线收盘价（不复权）：优先 akshare (fund_etf_hist_em, adjust="")，降级东方财富不复权接口。
  3. ETF 每日总份额（万份）：
     - 上交所（SH）：直连上交所官网公开 ETF 规模接口 (query.sse.com.cn)
     - 深交所（SZ）：直连深交所官网公开 ETF 份额接口 (www.szse.cn)
     - 降级：akshare 实时/盘后 ETF 规模接口（仅用于最新交易日兜底）

用法示例：
  # 每日增量更新（GitHub Actions 默认运行模式）
  python3 scripts/fetch_data.py --mode incremental

  # 首次全量拉取近 500 个交易日历史数据
  python3 scripts/fetch_data.py --mode full --days 500

  # 仅校验现有 JSON 文件完整性与异常保护逻辑自检
  python3 scripts/fetch_data.py --validate-only
"""

from __future__ import annotations

import argparse
import json
import logging
import math
import os
import random
import sys
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, TypeVar

try:
    import requests
except ImportError:
    requests = None  # type: ignore[assignment]

try:
    import akshare as ak
except ImportError:
    ak = None  # type: ignore[assignment]

ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = ROOT / "config" / "etf_basket.json"
BJT = timezone(timedelta(hours=8))

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger("hs300_flow_fetcher")

T = TypeVar("T")

COMMON_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json, text/plain, */*",
}


def with_retry(
    fn: Callable[[], T],
    desc: str,
    retries: int = 3,
    base_delay: float = 1.2,
) -> T:
    """带指数退避与随机抖动的通用重试包装器。"""
    last_err: Exception | None = None
    for attempt in range(1, retries + 1):
        try:
            return fn()
        except Exception as exc:  # noqa: BLE001
            last_err = exc
            if attempt < retries:
                sleep_s = base_delay * (2 ** (attempt - 1)) + random.uniform(0.1, 0.6)
                logger.warning(
                    "%s 失败（第 %d/%d 次）：%s；%.1f 秒后重试...",
                    desc,
                    attempt,
                    retries,
                    exc,
                    sleep_s,
                )
                time.sleep(sleep_s)
    raise RuntimeError(f"{desc} 在 {retries} 次尝试后仍然失败: {last_err}") from last_err


def load_config(config_path: Path = CONFIG_PATH) -> dict[str, Any]:
    with config_path.open("r", encoding="utf-8") as f:
        return json.load(f)


def get_trading_calendar(start_date: str, end_date: str) -> list[str]:
    """获取 A 股交易日历，自动跳过周末与法定节假日。"""
    if ak is not None:
        try:
            df = with_retry(
                lambda: ak.tool_trade_date_hist_sina(),
                desc="获取A股交易日历(akshare)",
                retries=2,
            )
            dates = [
                str(d)[:10]
                for d in df["trade_date"].tolist()
                if start_date <= str(d)[:10] <= end_date
            ]
            if dates:
                return sorted(set(dates))
        except Exception as exc:  # noqa: BLE001
            logger.warning("获取交易日历失败，将退化为工作日过滤：%s", exc)

    cur = date.fromisoformat(start_date)
    end = date.fromisoformat(end_date)
    res: list[str] = []
    while cur <= end:
        if cur.weekday() < 5:
            res.append(cur.isoformat())
        cur += timedelta(days=1)
    return res


def fetch_eastmoney_kline(
    secid: str,
    start_date: str,
    end_date: str,
    fqt: int = 0,
) -> dict[str, dict[str, float]]:
    """直连东方财富历史日线接口（fqt=0 表示不复权）。"""
    if requests is None:
        raise RuntimeError("缺少 requests 依赖，请先安装 scripts/requirements.txt")

    url = "https://push2his.eastmoney.com/api/qt/stock/kline/get"
    params = {
        "secid": secid,
        "fields1": "f1,f2,f3,f4,f5,f6",
        "fields2": "f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61",
        "klt": "101",  # 日K
        "fqt": str(fqt),
        "beg": start_date.replace("-", ""),
        "end": end_date.replace("-", ""),
        "lmt": "10000",
    }

    def _req() -> dict[str, Any]:
        resp = requests.get(url, params=params, headers=COMMON_HEADERS, timeout=15)
        resp.raise_for_status()
        data = resp.json()
        if not data or not data.get("data") or not data["data"].get("klines"):
            raise ValueError(f"东方财富接口未返回 K 线数据: secid={secid}")
        return data

    payload = with_retry(_req, desc=f"东方财富K线({secid})")
    result: dict[str, dict[str, float]] = {}
    for row in payload["data"]["klines"]:
        parts = row.split(",")
        # date, open, close, high, low, volume, amount, amplitude, pct_chg, ...
        d = parts[0]
        result[d] = {
            "open": float(parts[1]),
            "close": float(parts[2]),
            "high": float(parts[3]),
            "low": float(parts[4]),
            "volume": float(parts[5]),
            "pct_chg": float(parts[8]) if len(parts) > 8 and parts[8] not in ("", "-") else 0.0,
        }
    return result


def fetch_index_ohlcv(
    index_code: str,
    index_secid: str,
    start_date: str,
    end_date: str,
) -> dict[str, dict[str, float]]:
    """抓取指数日线 OHLCV（优先 akshare，失败降级东方财富直连）。"""
    if ak is not None:
        try:
            df = with_retry(
                lambda: ak.index_zh_a_hist(
                    symbol=index_code,
                    period="daily",
                    start_date=start_date.replace("-", ""),
                    end_date=end_date.replace("-", ""),
                ),
                desc=f"指数日线akshare({index_code})",
                retries=2,
            )
            if df is not None and not df.empty:
                out: dict[str, dict[str, float]] = {}
                for _, row in df.iterrows():
                    d = str(row["日期"])[:10]
                    out[d] = {
                        "open": float(row["开盘"]),
                        "close": float(row["收盘"]),
                        "high": float(row["最高"]),
                        "low": float(row["最低"]),
                        "volume": float(row["成交量"]),
                        "pct_chg": float(row["涨跌幅"]),
                    }
                if out:
                    return out
        except Exception as exc:  # noqa: BLE001
            logger.warning("akshare 指数接口失败，降级东方财富直连：%s", exc)

    return fetch_eastmoney_kline(index_secid, start_date, end_date, fqt=0)


def fetch_etf_ohlcv(
    code: str,
    secid: str,
    start_date: str,
    end_date: str,
) -> dict[str, dict[str, float]]:
    """抓取单只 ETF 不复权日线收盘价（优先 akshare，失败降级东方财富直连）。"""
    if ak is not None:
        try:
            df = with_retry(
                lambda: ak.fund_etf_hist_em(
                    symbol=code,
                    period="daily",
                    start_date=start_date.replace("-", ""),
                    end_date=end_date.replace("-", ""),
                    adjust="",
                ),
                desc=f"ETF日线akshare({code})",
                retries=2,
            )
            if df is not None and not df.empty:
                out: dict[str, dict[str, float]] = {}
                for _, row in df.iterrows():
                    d = str(row["日期"])[:10]
                    out[d] = {
                        "open": float(row["开盘"]),
                        "close": float(row["收盘"]),
                        "high": float(row["最高"]),
                        "low": float(row["最低"]),
                        "volume": float(row["成交量"]),
                        "pct_chg": float(row["涨跌幅"]),
                    }
                if out:
                    return out
        except Exception as exc:  # noqa: BLE001
            logger.warning("akshare ETF日线(%s)失败，降级东方财富直连：%s", code, exc)

    return fetch_eastmoney_kline(secid, start_date, end_date, fqt=0)


def fetch_sse_etf_shares_by_date(trade_date: str, codes: set[str]) -> dict[str, float]:
    """
    直连上交所公开 ETF 规模接口，返回指定交易日各上交所 ETF 的总份额（单位：万份）。
    """
    if requests is None or not codes:
        return {}

    url = "https://query.sse.com.cn/commonQuery.do"
    headers = {
        **COMMON_HEADERS,
        "Referer": "https://www.sse.com.cn/market/funddata/volumn/etfvolumn/",
    }
    params = {
        "isPagination": "false",
        "sqlId": "COMMON_SSE_ZQPZ_ETFZL_XXPL_ETFGM_SEARCH_L",
        "STAT_DATE": trade_date,
    }

    def _req() -> dict[str, Any]:
        resp = requests.get(url, params=params, headers=headers, timeout=15)
        resp.raise_for_status()
        return resp.json()

    data = with_retry(_req, desc=f"上交所ETF份额({trade_date})", retries=3)
    rows = data.get("result") or []
    result: dict[str, float] = {}
    for item in rows:
        sec_code = str(item.get("SEC_CODE", "")).strip()
        if sec_code in codes:
            raw_vol = item.get("TOT_VOL")
            if raw_vol is not None and str(raw_vol).strip() not in ("", "-"):
                # 上交所 TOT_VOL 单位为万份
                result[sec_code] = float(str(raw_vol).replace(",", ""))
    return result


def fetch_szse_etf_shares_by_date(trade_date: str, codes: set[str]) -> dict[str, float]:
    """
    直连深交所公开 ETF 份额接口，返回指定交易日各深交所 ETF 的总份额（单位：万份）。
    """
    if requests is None or not codes:
        return {}

    url = "https://www.szse.cn/api/report/ShowReport/data"
    headers = {
        **COMMON_HEADERS,
        "Referer": "https://www.szse.cn/market/product/list/etfList/index.html",
    }
    result: dict[str, float] = {}

    for code in sorted(codes):
        params = {
            "SHOWTYPE": "JSON",
            "CATALOGID": "1945",
            "TABKEY": "tab1",
            "txtQueryKey": code,
            "txtQueryDate": trade_date,
            "PAGENO": "1",
            "random": str(random.random()),
        }

        def _req(p: dict[str, str] = params) -> Any:
            resp = requests.get(url, params=p, headers=headers, timeout=15)
            resp.raise_for_status()
            return resp.json()

        payload = with_retry(_req, desc=f"深交所ETF份额({code}@{trade_date})", retries=3)
        if not isinstance(payload, list) or not payload:
            continue
        rows = payload[0].get("data") or []
        for item in rows:
            item_code = str(item.get("jjdm", "")).strip()
            # 去掉可能包含的 HTML <a> 标签
            if ">" in item_code and "<" in item_code:
                item_code = item_code.split(">")[1].split("<")[0].strip()
            if item_code == code:
                # 深交所 dqgm（当前规模/总份额）单位通常为份或万份，按数值量级标准化为万份
                raw_val = item.get("dqgm") or item.get("fe")
                if raw_val is not None and str(raw_val).strip() not in ("", "-"):
                    val = float(str(raw_val).replace(",", ""))
                    # 若数值大于 1e8，说明接口返回单位为“份”，需除以 10000 转为“万份”
                    result[code] = val / 10000.0 if val > 1e8 else val
                break
    return result


def compute_etf_daily_flow(
    *,
    code: str,
    name: str,
    short_name: str,
    cur_close: float,
    prev_close: float | None,
    cur_shares: float,
    prev_shares: float | None,
    index_pct_chg: float,
    anomaly_cfg: dict[str, Any],
) -> dict[str, Any]:
    """
    核心计算公式 + 异常值保护（基金拆分/合并检测）：
      - 每日份额变化(万份) = 当日总份额(万份) - 上一交易日总份额(万份)
      - 每日净流入(亿元)   = 每日份额变化(万份) * 当日收盘价 / 10000
      - 异常值保护：若 |份额变动率| > 40% 且 价格反向变动 > 20%，标记异常并按总规模差平滑处理
    """
    if prev_shares is None or prev_shares <= 0:
        return {
            "code": code,
            "name": name,
            "short_name": short_name,
            "close": round(cur_close, 4),
            "shares": round(cur_shares, 2),
            "share_change": 0.0,
            "net_flow": 0.0,
            "anomaly": False,
            "anomaly_reason": None,
        }

    share_change = round(cur_shares - prev_shares, 2)
    share_chg_pct = (cur_shares - prev_shares) / prev_shares
    price_chg_pct = (
        (cur_close - prev_close) / prev_close
        if prev_close is not None and prev_close > 0
        else 0.0
    )

    share_thresh = float(anomaly_cfg.get("share_change_pct_threshold", 0.40))
    price_thresh = float(anomaly_cfg.get("price_inverse_pct_threshold", 0.20))
    handling = str(anomaly_cfg.get("handling", "smooth_aum"))

    is_inverse_split = (
        abs(share_chg_pct) > share_thresh
        and abs(price_chg_pct) > price_thresh
        and (share_chg_pct * price_chg_pct < 0)
    )

    if is_inverse_split:
        reason = (
            f"单日份额变动{share_chg_pct:+.1%}且收盘价反向折算{price_chg_pct:+.1%}"
            "（疑似基金拆分/合并），已按总规模平滑剔除假天量"
        )
        if handling == "zero" or prev_close is None:
            net_flow = 0.0
        else:
            prev_aum_yi = (prev_shares * prev_close) / 10000.0
            cur_aum_yi = (cur_shares * cur_close) / 10000.0
            expected_aum_yi = prev_aum_yi * (1.0 + index_pct_chg / 100.0)
            net_flow = round(cur_aum_yi - expected_aum_yi, 4)

        return {
            "code": code,
            "name": name,
            "short_name": short_name,
            "close": round(cur_close, 4),
            "shares": round(cur_shares, 2),
            "share_change": share_change,
            "net_flow": net_flow,
            "anomaly": True,
            "anomaly_reason": reason,
        }

    net_flow = round(share_change * cur_close / 10000.0, 4)
    return {
        "code": code,
        "name": name,
        "short_name": short_name,
        "close": round(cur_close, 4),
        "shares": round(cur_shares, 2),
        "share_change": share_change,
        "net_flow": net_flow,
        "anomaly": False,
        "anomaly_reason": None,
    }


def build_water_level_payload(
    *,
    records: list[dict[str, Any]],
    basket: dict[str, Any],
    base_date_config: str = "2023-10-23",
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """
    计算标准化复权份额（亿份）与国家队筹码水位序列：
      standardized_shares(亿份) = sum(etf_shares_i(万份) * etf_nav_i / 10000) / (index_close / 1000)
      - 绝对水位：current / max_historical * 100%
      - 去底仓增量水位：(current - base) / (max_historical - base) * 100%
    """
    raw_points: list[tuple[str, float]] = []
    for rec in records:
        idx_close = float(rec["index"]["close"])
        divisor = idx_close / 1000.0 if idx_close > 0 else 1.0
        total_aum_yi = 0.0
        for etf in rec["etfs"]:
            etf_aum_yi = (float(etf["shares"]) * float(etf["close"])) / 10000.0
            etf["standardized_shares"] = round(etf_aum_yi / divisor, 4)
            total_aum_yi += etf_aum_yi
        std_shares = round(total_aum_yi / divisor, 4)
        raw_points.append((rec["date"], std_shares))

    if not raw_points:
        raise ValueError("无法从空记录计算筹码水位")

    max_date, max_shares = max(raw_points, key=lambda x: x[1])
    if max_shares <= 0:
        max_shares = 1.0

    # 定位底仓基准日：优先取 >= base_date_config 的首个交易日，否则回退首日
    base_date, base_shares = raw_points[0]
    for d, val in raw_points:
        if d >= base_date_config:
            base_date, base_shares = d, val
            break

    denom_inc = max_shares - base_shares
    series: list[dict[str, Any]] = []
    for d, val in raw_points:
        abs_wl = round((val / max_shares) * 100.0, 2)
        if denom_inc > 1e-6:
            inc_wl = round(((val - base_shares) / denom_inc) * 100.0, 2)
        else:
            inc_wl = abs_wl
        series.append({
            "date": d,
            "standardized_shares": round(val, 2),
            "water_level": abs_wl,
            "incremental_water_level": inc_wl,
        })

    latest = series[-1]
    summary = {
        "basket_id": basket["id"],
        "label": basket.get("short_name", basket["index_name"]),
        "member_count": len(basket["etfs"]),
        "trading_days": len(series),
        "current_shares": latest["standardized_shares"],
        "current_date": latest["date"],
        "max_shares": round(max_shares, 2),
        "max_date": max_date,
        "current_water_level": latest["water_level"],
        "base_date_config": base_date_config,
        "actual_base_date": base_date,
        "base_shares": round(base_shares, 2),
        "current_incremental_water_level": latest["incremental_water_level"],
    }
    return summary, series


def validate_dataset(payload: dict[str, Any]) -> None:
    """校验输出 JSON 的结构完整性、日期单调性与数值有效性。"""
    if "meta" not in payload or "records" not in payload:
        raise ValueError("JSON 缺少 meta 或 records 顶层字段")
    records = payload["records"]
    if not isinstance(records, list) or not records:
        raise ValueError("records 不能为空")

    prev_date = ""
    for rec in records:
        d = rec.get("date", "")
        if not d or d <= prev_date:
            raise ValueError(f"日期未严格递增: prev={prev_date}, cur={d}")
        prev_date = d

        idx = rec.get("index") or {}
        for k in ("open", "high", "low", "close"):
            val = idx.get(k)
            if not isinstance(val, (int, float)) or not math.isfinite(val) or val <= 0:
                raise ValueError(f"{d} 指数字段 {k} 非法: {val}")

        total_flow = rec.get("total_net_flow")
        if not isinstance(total_flow, (int, float)) or not math.isfinite(total_flow):
            raise ValueError(f"{d} total_net_flow 非法: {total_flow}")

        etfs = rec.get("etfs") or []
        if not etfs:
            raise ValueError(f"{d} 缺少成分 ETF 明细")
        for etf in etfs:
            if etf.get("shares", -1) < 0 or not math.isfinite(etf.get("net_flow", math.nan)):
                raise ValueError(f"{d} ETF {etf.get('code')} 数值异常: {etf}")

    # 校验筹码水位序列与元数据
    wl_series = payload.get("water_level_series")
    summary = payload.get("summary")
    if not isinstance(wl_series, list) or len(wl_series) != len(records):
        raise ValueError("water_level_series 缺失或长度与 records 不一致")
    if not isinstance(summary, dict) or summary.get("max_shares", 0) <= 0:
        raise ValueError("summary 元数据缺失或 max_shares 非法")


def atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(".json.tmp")
    with tmp_path.open("w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp_path, path)


def update_basket(
    cfg: dict[str, Any],
    basket_id: str,
    mode: str,
    days: int,
    dry_run: bool,
) -> bool:
    basket = cfg["baskets"][basket_id]
    anomaly_cfg = cfg.get("anomaly_protection", {})
    output_path = ROOT / basket["output_file"]
    etf_defs: list[dict[str, Any]] = basket["etfs"]
    sh_codes = {e["code"] for e in etf_defs if e["exchange"] == "SH"}
    sz_codes = {e["code"] for e in etf_defs if e["exchange"] == "SZ"}

    existing_records: dict[str, dict[str, Any]] = {}
    is_existing_sample = False
    if mode == "incremental" and output_path.exists():
        with output_path.open("r", encoding="utf-8") as f:
            old_payload = json.load(f)
        is_existing_sample = bool(old_payload.get("meta", {}).get("is_sample_data"))
        if not is_existing_sample:
            for rec in old_payload.get("records", []):
                existing_records[rec["date"]] = rec
            logger.info(
                "已加载现有历史数据 %d 条（最新日期：%s）",
                len(existing_records),
                max(existing_records.keys()) if existing_records else "无",
            )
        else:
            logger.info("检测到现有文件为仿真测试数据，将自动切换为全量拉取真实历史数据。")
            mode = "full"

    today_bjt = datetime.now(BJT).date()
    end_str = today_bjt.isoformat()
    if mode == "full" or not existing_records:
        # 约 1.5 倍自然日覆盖目标交易日数
        start_str = (today_bjt - timedelta(days=int(days * 1.6) + 20)).isoformat()
    else:
        latest_existing = max(existing_records.keys())
        # 向前多回看 5 个自然日，防止交易所延迟补发或修正份额
        start_str = (date.fromisoformat(latest_existing) - timedelta(days=5)).isoformat()

    trade_dates = get_trading_calendar(start_str, end_str)
    if mode == "full" and len(trade_dates) > days:
        trade_dates = trade_dates[-days:]

    if not trade_dates:
        logger.info("区间 %s ~ %s 内无交易日（可能为周末或节假日），跳过更新。", start_str, end_str)
        return False

    fetch_start = trade_dates[0]
    fetch_end = trade_dates[-1]
    logger.info("开始抓取 [%s] 行情数据：%s ~ %s（共 %d 个交易日）", basket_id, fetch_start, fetch_end, len(trade_dates))

    index_map = fetch_index_ohlcv(
        basket["index_code"], basket["index_secid"], fetch_start, fetch_end
    )
    etf_price_maps: dict[str, dict[str, dict[str, float]]] = {}
    for etf in etf_defs:
        etf_price_maps[etf["code"]] = fetch_etf_ohlcv(
            etf["code"], etf["secid"], fetch_start, fetch_end
        )

    # 筛选确实有指数行情的交易日（自动跳过尚未收盘/非交易日）
    valid_dates = [d for d in trade_dates if d in index_map]
    if not valid_dates:
        logger.info("尚无新交易日收盘行情（可能为节假日或盘中），退出。")
        return False

    # 确定需要抓取份额的日期列表
    dates_to_fetch_shares = [
        d for d in valid_dates if d not in existing_records or d == valid_dates[-1]
    ]
    if not dates_to_fetch_shares:
        logger.info("数据已是最新（%s），无需更新。", valid_dates[-1])
        return False

    logger.info("正在从交易所接口抓取 %d 个交易日的 ETF 总份额...", len(dates_to_fetch_shares))
    shares_by_date: dict[str, dict[str, float]] = {}
    for idx_i, d in enumerate(dates_to_fetch_shares, start=1):
        day_shares: dict[str, float] = {}
        try:
            if sh_codes:
                day_shares.update(fetch_sse_etf_shares_by_date(d, sh_codes))
            if sz_codes:
                day_shares.update(fetch_szse_etf_shares_by_date(d, sz_codes))
        except Exception as exc:  # noqa: BLE001
            logger.warning("日期 %s 抓取交易所份额失败，跳过该日：%s", d, exc)
            continue

        missing = [e["code"] for e in etf_defs if e["code"] not in day_shares]
        if missing:
            logger.warning(
                "日期 %s 份额尚未披露完整（缺失 %s，可能交易所盘后延迟），暂不写入该日。",
                d,
                ",".join(missing),
            )
            continue

        shares_by_date[d] = day_shares
        if idx_i % 20 == 0 or idx_i == len(dates_to_fetch_shares):
            logger.info("份额抓取进度：%d / %d（最新完成 %s）", idx_i, len(dates_to_fetch_shares), d)
        # 温和限速，避免触发交易所反爬
        time.sleep(0.15)

    if not shares_by_date:
        logger.info("未获取到新的完整盘后份额数据，保留现有文件不变。")
        return False

    # 合并历史与新抓取数据，按日期升序重算每日份额变动与净流入
    all_dates = sorted(set(existing_records.keys()) | set(shares_by_date.keys()))
    merged_records: list[dict[str, Any]] = []
    prev_etf_state: dict[str, tuple[float, float]] = {}  # code -> (prev_shares, prev_close)

    for d in all_dates:
        if d in shares_by_date and d in index_map:
            idx_bar = index_map[d]
            day_shares = shares_by_date[d]
            etf_rows = []
            total_net_flow = 0.0
            has_anomaly = False

            for etf in etf_defs:
                code = etf["code"]
                price_bar = etf_price_maps.get(code, {}).get(d)
                if not price_bar:
                    # 若单只 ETF 当日停牌无成交，沿用前一交易日收盘价
                    prev_close_fallback = prev_etf_state.get(code, (0.0, 0.0))[1]
                    cur_close = prev_close_fallback
                else:
                    cur_close = price_bar["close"]

                cur_shares = day_shares[code]
                prev_shares, prev_close = prev_etf_state.get(code, (None, None))  # type: ignore[assignment]

                row = compute_etf_daily_flow(
                    code=code,
                    name=etf["name"],
                    short_name=etf["short_name"],
                    cur_close=cur_close,
                    prev_close=prev_close,
                    cur_shares=cur_shares,
                    prev_shares=prev_shares,
                    index_pct_chg=idx_bar["pct_chg"],
                    anomaly_cfg=anomaly_cfg,
                )
                etf_rows.append(row)
                total_net_flow += row["net_flow"]
                if row["anomaly"]:
                    has_anomaly = True
                prev_etf_state[code] = (cur_shares, cur_close)

            merged_records.append({
                "date": d,
                "index": {
                    "open": round(idx_bar["open"], 2),
                    "high": round(idx_bar["high"], 2),
                    "low": round(idx_bar["low"], 2),
                    "close": round(idx_bar["close"], 2),
                    "pct_chg": round(idx_bar["pct_chg"], 2),
                    "volume": int(idx_bar["volume"]),
                },
                "total_net_flow": round(total_net_flow, 4),
                "has_anomaly": has_anomaly,
                "etfs": etf_rows,
            })
        elif d in existing_records:
            rec = existing_records[d]
            merged_records.append(rec)
            for etf_row in rec["etfs"]:
                prev_etf_state[etf_row["code"]] = (etf_row["shares"], etf_row["close"])

    base_date_config = cfg.get("water_level", {}).get("base_date", "2023-10-23")
    wl_summary, wl_series = build_water_level_payload(
        records=merged_records,
        basket=basket,
        base_date_config=base_date_config,
    )

    now_bjt = datetime.now(BJT).isoformat(timespec="seconds")
    payload = {
        "meta": {
            "basket_id": basket["id"],
            "basket_name": basket["name"],
            "index_code": basket["index_code"],
            "index_name": basket["index_name"],
            "updated_at": now_bjt,
            "latest_date": merged_records[-1]["date"],
            "is_sample_data": False,
            "trading_days": len(merged_records),
            "etfs": [
                {
                    "code": e["code"],
                    "name": e["name"],
                    "short_name": e["short_name"],
                    "exchange": e["exchange"],
                }
                for e in etf_defs
            ],
        },
        "summary": wl_summary,
        "water_level_series": wl_series,
        "records": merged_records,
    }

    validate_dataset(payload)
    logger.info(
        "校验通过！共 %d 个交易日，最新日期 %s，当日净流入 %+.2f 亿元。",
        len(merged_records),
        merged_records[-1]["date"],
        merged_records[-1]["total_net_flow"],
    )

    if dry_run:
        logger.info("--dry-run 模式：跳过文件写入。")
        return True

    atomic_write_json(output_path, payload)
    logger.info("已写入静态数据文件 -> %s", output_path)
    return True


def run_self_check(cfg: dict[str, Any], basket_id: str) -> None:
    """校验现有 JSON 数据文件并自检异常值保护公式。"""
    basket = cfg["baskets"][basket_id]
    output_path = ROOT / basket["output_file"]
    if not output_path.exists():
        raise FileNotFoundError(f"未找到数据文件: {output_path}")

    with output_path.open("r", encoding="utf-8") as f:
        payload = json.load(f)
    validate_dataset(payload)
    logger.info(
        "现有文件校验通过：%s（共 %d 个交易日，区间 %s ~ %s）",
        output_path.name,
        len(payload["records"]),
        payload["records"][0]["date"],
        payload["records"][-1]["date"],
    )

    # 自检异常值保护：模拟份额翻倍 (+100%) + 价格腰斩 (-50%) 的 1 拆 2 基金拆分
    res = compute_etf_daily_flow(
        code="510310",
        name="易方达沪深300ETF",
        short_name="易方达",
        cur_close=2.00,
        prev_close=4.00,
        cur_shares=2000000.0,
        prev_shares=1000000.0,
        index_pct_chg=0.0,
        anomaly_cfg=cfg.get("anomaly_protection", {}),
    )
    assert res["anomaly"] is True, "异常保护未能识别 1 拆 2 基金拆分"
    assert abs(res["net_flow"]) < 0.01, f"异常平滑失败，净流入应接近 0，实际为 {res['net_flow']}"
    logger.info("异常值保护自检通过：成功识别基金拆分并平滑剔除假天量柱。")


def main() -> int:
    parser = argparse.ArgumentParser(description="沪深300国家队ETF资金流向自动抓取脚本")
    parser.add_argument(
        "--mode",
        choices=["incremental", "full"],
        default="incremental",
        help="更新模式：incremental（增量，默认）或 full（全量回溯）",
    )
    parser.add_argument(
        "--days",
        type=int,
        default=300,
        help="full 模式下回溯的交易日数量（默认 300，建议 >= 260 以完整展示 MA250）",
    )
    parser.add_argument(
        "--basket",
        type=str,
        default=None,
        help="仅处理指定篮子 ID（如 hs300/kc50/cyb/a500）；不传则自动处理所有 enabled=true 的篮子",
    )
    parser.add_argument(
        "--all",
        action="store_true",
        help="显式处理 config/etf_basket.json 中所有 enabled=true 的篮子（默认行为）",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="试运行模式，抓取并校验但不覆盖写入 JSON 文件",
    )
    parser.add_argument(
        "--validate-only",
        action="store_true",
        help="仅校验当前 JSON 文件与异常值保护逻辑，不发起网络请求",
    )
    args = parser.parse_args()

    cfg = load_config()
    baskets_cfg = cfg.get("baskets", {})
    if args.basket:
        if args.basket not in baskets_cfg:
            logger.error("未在 config/etf_basket.json 中找到篮子：%s", args.basket)
            return 1
        target_ids = [args.basket]
    else:
        target_ids = [bid for bid, b in baskets_cfg.items() if b.get("enabled")]
        if not target_ids:
            target_ids = [cfg.get("default_basket", "hs300")]

    if args.validate_only:
        for bid in target_ids:
            run_self_check(cfg, bid)
        return 0

    any_failed = False
    for bid in target_ids:
        try:
            update_basket(
                cfg=cfg,
                basket_id=bid,
                mode=args.mode,
                days=args.days,
                dry_run=args.dry_run,
            )
        except Exception as exc:  # noqa: BLE001
            any_failed = True
            logger.error("更新篮子 [%s] 失败：%s", bid, exc)

    return 1 if any_failed else 0


if __name__ == "__main__":
    sys.exit(main())
