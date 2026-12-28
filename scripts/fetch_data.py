#!/usr/bin/env python3
"""
国家队核心宽基 ETF 资金流向 & 筹码水位每日自动抓取脚本（零服务器架构数据层）

核心能力：
  1. 官网全量自动发现（auto_discover_official_etfs）：
     - 每次运行自动拉取上交所（query.sse.com.cn）与深交所（www.szse.cn）全市场公开 ETF 目录，
       按标的指数代码与纯净跟踪规则自动合并所有在市跟踪 ETF（含新上市 ETF），杜绝漏统计偏差。
  2. 双源行情与批量份额抓取：
     - 指数 & ETF 日线收盘价（不复权）：优先 akshare，失败自动降级东方财富直连。
     - ETF 每日总份额（万份）：上交所单日一次全量拉取 + 深交所分页批量拉取。
  3. 历史上市日期兼容 & 盘后延迟披露保护：
     - 历史日期自动按“当日已上市 ETF”统计，不会因新基金未上市而丢弃历史交易日；
     - 新上市 ETF 首日 share_change=0、net_flow=0，避免 IPO 初始份额造成假天量流入；
     - 最新交易日若活跃 ETF 披露率低于 90%，视为交易所盘后延迟披露，留待次日 08:30 补齐。
  4. 异常值保护 + 标准化复权筹码水位：
     - 自动识别基金拆分/合并并按总规模平滑；
     - 输出 standardized_shares（亿份）、water_level（绝对水位）与 incremental_water_level（去底仓水位）。
"""

from __future__ import annotations

import argparse
import json
import logging
import math
import os
import random
import re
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
logger = logging.getLogger("etf_flow_fetcher")

T = TypeVar("T")

COMMON_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json, text/plain, */*",
}


def strip_html(text: str) -> str:
    return re.sub(r"<[^>]+>", "", str(text or "")).strip()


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


def match_etf_to_basket(
    *,
    code: str,
    name: str,
    tracked_index_text: str,
    basket: dict[str, Any],
) -> bool:
    """判断交易所官网公布的一只 ETF 是否纯净跟踪目标宽基指数。"""
    rules = basket.get("tracking_rules") or {}
    if not rules:
        return False

    exclude_kws = rules.get("exclude_keywords") or []
    combined_name = f"{name} {tracked_index_text}"
    for bad in exclude_kws:
        if bad and bad in combined_name:
            return False

    index_codes = rules.get("index_codes") or []
    if tracked_index_text:
        for ic in index_codes:
            if ic in tracked_index_text:
                return True

    include_kws = rules.get("include_keywords") or []
    for kw in include_kws:
        if kw and (kw in name or kw in tracked_index_text):
            return True

    return False


def fetch_official_sse_etf_catalog() -> list[dict[str, str]]:
    """从上交所官网公开接口获取全市场在市 ETF 列表（代码、简称、跟踪指数）。"""
    if requests is None:
        return []
    url = "https://query.sse.com.cn/commonQuery.do"
    headers = {
        **COMMON_HEADERS,
        "Referer": "https://www.sse.com.cn/assortment/fund/etf/home/",
    }
    params = {
        "isPagination": "false",
        "sqlId": "COMMON_SSE_ZQPZ_ETFZL_XXPL_ETFLIST_SEARCH_L",
    }

    def _req() -> dict[str, Any]:
        resp = requests.get(url, params=params, headers=headers, timeout=15)
        resp.raise_for_status()
        return resp.json()

    data = with_retry(_req, desc="上交所全量ETF目录", retries=2)
    rows = data.get("result") or []
    out: list[dict[str, str]] = []
    for item in rows:
        code = str(item.get("FUND_ID") or item.get("SEC_CODE") or "").strip()
        if not (len(code) == 6 and code.isdigit()):
            continue
        name = str(
            item.get("FUND_ABBR") or item.get("SEC_NAME") or item.get("FUND_NAME") or code
        ).strip()
        tracked = str(
            item.get("INDEX_CODE") or item.get("TARGET_INDEX") or item.get("BENCHMARK") or ""
        ).strip()
        out.append({
            "code": code,
            "name": name,
            "short_name": name[:8],
            "exchange": "SH",
            "secid": f"1.{code}",
            "tracked_index": tracked,
        })
    return out


def fetch_official_szse_etf_catalog() -> list[dict[str, str]]:
    """从深交所官网公开接口分页获取全市场在市 ETF 列表（代码、简称、跟踪指数）。"""
    if requests is None:
        return []
    url = "https://www.szse.cn/api/report/ShowReport/data"
    headers = {
        **COMMON_HEADERS,
        "Referer": "https://www.szse.cn/market/product/list/etfList/index.html",
    }
    out: list[dict[str, str]] = []
    page = 1
    page_count = 1
    while page <= page_count and page <= 30:
        params = {
            "SHOWTYPE": "JSON",
            "CATALOGID": "1945",
            "TABKEY": "tab1",
            "PAGENO": str(page),
            "PAGESIZE": "100",
            "random": str(random.random()),
        }

        def _req(p: dict[str, str] = params) -> Any:
            resp = requests.get(url, params=p, headers=headers, timeout=15)
            resp.raise_for_status()
            return resp.json()

        payload = with_retry(_req, desc=f"深交所全量ETF目录(第{page}页)", retries=2)
        if not isinstance(payload, list) or not payload:
            break
        meta = payload[0].get("metadata") or {}
        page_count = int(meta.get("pagecount") or 1)
        rows = payload[0].get("data") or []
        for item in rows:
            code = strip_html(item.get("jjdm", ""))
            if not (len(code) == 6 and code.isdigit()):
                continue
            name = strip_html(item.get("jjjc") or item.get("jjmc") or code)
            tracked = strip_html(item.get("nhzs") or item.get("gzbd") or "")
            out.append({
                "code": code,
                "name": name,
                "short_name": name[:8],
                "exchange": "SZ",
                "secid": f"0.{code}",
                "tracked_index": tracked,
            })
        page += 1
        time.sleep(0.1)
    return out


def discover_and_merge_etfs(
    cfg: dict[str, Any],
    basket: dict[str, Any],
    catalog_cache: list[dict[str, str]] | None = None,
) -> tuple[list[dict[str, Any]], int]:
    """
    将配置文件中的种子 ETF 池与上交所/深交所官网自动发现的全量 ETF 合并去重。
    返回 (合并后的 ETF 列表, 自动新发现的数量)。
    """
    seed_etfs: list[dict[str, Any]] = [dict(e) for e in basket.get("etfs", [])]
    seen = {e["code"] for e in seed_etfs}

    if not cfg.get("auto_discover_official_etfs", True):
        return seed_etfs, 0

    if catalog_cache is None:
        catalog_cache = []
        try:
            catalog_cache.extend(fetch_official_sse_etf_catalog())
        except Exception as exc:  # noqa: BLE001
            logger.warning("上交所官网 ETF 目录拉取失败，将使用内置全量池：%s", exc)
        try:
            catalog_cache.extend(fetch_official_szse_etf_catalog())
        except Exception as exc:  # noqa: BLE001
            logger.warning("深交所官网 ETF 目录拉取失败，将使用内置全量池：%s", exc)

    added = 0
    for item in catalog_cache:
        code = item["code"]
        if code in seen:
            continue
        if match_etf_to_basket(
            code=code,
            name=item["name"],
            tracked_index_text=item.get("tracked_index", ""),
            basket=basket,
        ):
            seed_etfs.append({
                "code": code,
                "name": item["name"],
                "short_name": item["short_name"],
                "exchange": item["exchange"],
                "secid": item["secid"],
            })
            seen.add(code)
            added += 1

    if added > 0:
        logger.info(
            "[%s] 从交易所官网自动新发现 %d 只跟踪 ETF（当前篮子合计 %d 只）",
            basket["id"],
            added,
            len(seed_etfs),
        )
    return seed_etfs, added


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
        "klt": "101",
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


_SSE_DAILY_CACHE: dict[str, dict[str, float]] = {}
_SZSE_DAILY_CACHE: dict[str, dict[str, float]] = {}


def fetch_sse_etf_shares_by_date(trade_date: str, codes: set[str]) -> dict[str, float]:
    """直连上交所公开 ETF 规模接口，单日全量缓存供所有篮子复用，返回总份额（万份）。"""
    if requests is None or not codes:
        return {}

    if trade_date not in _SSE_DAILY_CACHE:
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
        day_all: dict[str, float] = {}
        for item in rows:
            sec_code = str(item.get("SEC_CODE", "")).strip()
            raw_vol = item.get("TOT_VOL")
            if sec_code and raw_vol is not None and str(raw_vol).strip() not in ("", "-"):
                day_all[sec_code] = float(str(raw_vol).replace(",", ""))
        _SSE_DAILY_CACHE[trade_date] = day_all

    day_map = _SSE_DAILY_CACHE[trade_date]
    return {c: day_map[c] for c in codes if c in day_map}


def fetch_szse_etf_shares_by_date(trade_date: str, codes: set[str]) -> dict[str, float]:
    """
    直连深交所公开 ETF 份额接口（分页全量拉取并按日缓存供所有篮子复用），返回总份额（万份）。
    """
    if requests is None or not codes:
        return {}

    if trade_date not in _SZSE_DAILY_CACHE:
        url = "https://www.szse.cn/api/report/ShowReport/data"
        headers = {
            **COMMON_HEADERS,
            "Referer": "https://www.szse.cn/market/product/list/etfList/index.html",
        }
        day_all: dict[str, float] = {}
        page = 1
        page_count = 1
        while page <= page_count and page <= 30:
            params = {
                "SHOWTYPE": "JSON",
                "CATALOGID": "1945",
                "TABKEY": "tab1",
                "txtQueryDate": trade_date,
                "PAGENO": str(page),
                "PAGESIZE": "100",
                "random": str(random.random()),
            }

            def _req(p: dict[str, str] = params) -> Any:
                resp = requests.get(url, params=p, headers=headers, timeout=15)
                resp.raise_for_status()
                return resp.json()

            payload = with_retry(_req, desc=f"深交所ETF份额({trade_date}#p{page})", retries=3)
            if not isinstance(payload, list) or not payload:
                break
            meta = payload[0].get("metadata") or {}
            page_count = int(meta.get("pagecount") or 1)
            rows = payload[0].get("data") or []
            for item in rows:
                item_code = strip_html(item.get("jjdm", ""))
                if not item_code:
                    continue
                raw_val = item.get("dqgm") or item.get("fe")
                if raw_val is not None and str(raw_val).strip() not in ("", "-"):
                    val = float(str(raw_val).replace(",", ""))
                    day_all[item_code] = val / 10000.0 if val > 1e8 else val
            page += 1
            time.sleep(0.06)
        _SZSE_DAILY_CACHE[trade_date] = day_all

    day_map = _SZSE_DAILY_CACHE[trade_date]
    return {c: day_map[c] for c in codes if c in day_map}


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
      - 新上市首日（prev_shares is None）：share_change=0, net_flow=0，避免 IPO 假天量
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
    member_count_override: int | None = None,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """
    计算标准化复权份额（亿份）与国家队筹码水位序列：
      standardized_shares(亿份) = sum(etf_shares_i(万份) * etf_nav_i / 10000) / (index_close / 1000)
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
    member_count = (
        member_count_override
        if member_count_override is not None
        else len(records[-1].get("etfs") or basket["etfs"])
    )
    summary = {
        "basket_id": basket["id"],
        "label": basket.get("short_name", basket["index_name"]),
        "member_count": member_count,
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
    catalog_cache: list[dict[str, str]] | None = None,
) -> bool:
    basket = cfg["baskets"][basket_id]
    anomaly_cfg = cfg.get("anomaly_protection", {})
    output_path = ROOT / basket["output_file"]

    etf_defs, auto_added = discover_and_merge_etfs(cfg, basket, catalog_cache=catalog_cache)
    sh_codes = {e["code"] for e in etf_defs if e["exchange"] == "SH"}
    sz_codes = {e["code"] for e in etf_defs if e["exchange"] == "SZ"}
    anchor_codes = set(basket.get("anchor_codes") or [etf_defs[0]["code"]])

    existing_records: dict[str, dict[str, Any]] = {}
    if mode == "incremental" and output_path.exists():
        with output_path.open("r", encoding="utf-8") as f:
            old_payload = json.load(f)
        is_existing_sample = bool(old_payload.get("meta", {}).get("is_sample_data"))
        if not is_existing_sample:
            for rec in old_payload.get("records", []):
                existing_records[rec["date"]] = rec
            logger.info(
                "[%s] 已加载现有历史数据 %d 条（最新日期：%s）",
                basket_id,
                len(existing_records),
                max(existing_records.keys()) if existing_records else "无",
            )
        else:
            logger.info("[%s] 检测到现有文件为仿真数据，自动切换为全量拉取真实历史数据。", basket_id)
            mode = "full"

    today_bjt = datetime.now(BJT).date()
    end_str = today_bjt.isoformat()
    if mode == "full" or not existing_records:
        start_str = (today_bjt - timedelta(days=int(days * 1.6) + 25)).isoformat()
    else:
        latest_existing = max(existing_records.keys())
        start_str = (date.fromisoformat(latest_existing) - timedelta(days=5)).isoformat()

    trade_dates = get_trading_calendar(start_str, end_str)
    if mode == "full" and len(trade_dates) > days:
        trade_dates = trade_dates[-days:]

    if not trade_dates:
        logger.info("[%s] 区间 %s ~ %s 内无交易日，跳过。", basket_id, start_str, end_str)
        return False

    fetch_start = trade_dates[0]
    fetch_end = trade_dates[-1]
    logger.info(
        "[%s] 开始抓取行情：%s ~ %s（%d 个交易日，全市场 %d 只 ETF）",
        basket_id,
        fetch_start,
        fetch_end,
        len(trade_dates),
        len(etf_defs),
    )

    index_map = fetch_index_ohlcv(
        basket["index_code"], basket["index_secid"], fetch_start, fetch_end
    )
    etf_price_maps: dict[str, dict[str, dict[str, float]]] = {}
    for etf in etf_defs:
        try:
            etf_price_maps[etf["code"]] = fetch_etf_ohlcv(
                etf["code"], etf["secid"], fetch_start, fetch_end
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("[%s] ETF %s 行情拉取失败（可能已退市或尚未上市）：%s", basket_id, etf["code"], exc)
            etf_price_maps[etf["code"]] = {}

    valid_dates = [d for d in trade_dates if d in index_map]
    if not valid_dates:
        logger.info("[%s] 尚无新交易日收盘行情，退出。", basket_id)
        return False

    dates_to_fetch_shares = [
        d for d in valid_dates if d not in existing_records or d == valid_dates[-1]
    ]
    if not dates_to_fetch_shares:
        logger.info("[%s] 数据已是最新（%s），无需更新。", basket_id, valid_dates[-1])
        return False

    logger.info("[%s] 正在从交易所批量抓取 %d 个交易日的全量 ETF 份额...", basket_id, len(dates_to_fetch_shares))
    shares_by_date: dict[str, dict[str, float]] = {}
    latest_valid_date = valid_dates[-1]
    prev_active_count = (
        len(existing_records[max(existing_records.keys())]["etfs"])
        if existing_records
        else 0
    )

    for idx_i, d in enumerate(dates_to_fetch_shares, start=1):
        day_shares: dict[str, float] = {}
        try:
            if sh_codes:
                day_shares.update(fetch_sse_etf_shares_by_date(d, sh_codes))
            if sz_codes:
                day_shares.update(fetch_szse_etf_shares_by_date(d, sz_codes))
        except Exception as exc:  # noqa: BLE001
            logger.warning("[%s] 日期 %s 抓取交易所份额失败，跳过该日：%s", basket_id, d, exc)
            continue

        # 校验核心锚点 ETF（保证上交所/深交所当日份额已披露，而不因尚未上市的新基金丢弃历史日）
        anchor_hit = [c for c in anchor_codes if c in day_shares]
        if not anchor_hit:
            logger.warning("[%s] 日期 %s 锚点 ETF 份额未披露，跳过该日。", basket_id, d)
            continue

        # 最新交易日盘后延迟披露保护：若覆盖率低于前一日活跃数的 90%，暂不写入等次日 08:30 补齐
        if d == latest_valid_date and prev_active_count > 0:
            if len(day_shares) < int(prev_active_count * 0.9):
                logger.warning(
                    "[%s] 最新日期 %s 仅披露 %d/%d 只活跃 ETF（盘后延迟），留待次日 08:30 补齐。",
                    basket_id,
                    d,
                    len(day_shares),
                    prev_active_count,
                )
                continue

        shares_by_date[d] = day_shares
        if idx_i % 25 == 0 or idx_i == len(dates_to_fetch_shares):
            logger.info("[%s] 份额抓取进度：%d / %d（最新 %s，活跃 %d 只）", basket_id, idx_i, len(dates_to_fetch_shares), d, len(day_shares))
        time.sleep(0.12)

    if not shares_by_date:
        logger.info("[%s] 未获取到新的完整盘后份额数据，保留现有文件不变。", basket_id)
        return False

    all_dates = sorted(set(existing_records.keys()) | set(shares_by_date.keys()))
    merged_records: list[dict[str, Any]] = []
    prev_etf_state: dict[str, tuple[float, float]] = {}

    for d in all_dates:
        if d in shares_by_date and d in index_map:
            idx_bar = index_map[d]
            day_shares = shares_by_date[d]
            etf_rows = []
            total_net_flow = 0.0
            has_anomaly = False

            for etf in etf_defs:
                code = etf["code"]
                # 历史日期若该 ETF 尚未上市（当日无份额数据），自然跳过，避免统计偏差
                if code not in day_shares:
                    continue

                price_bar = etf_price_maps.get(code, {}).get(d)
                if not price_bar:
                    prev_close_fallback = prev_etf_state.get(code, (0.0, 0.0))[1]
                    if prev_close_fallback <= 0:
                        continue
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

            if not etf_rows:
                continue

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

    if not merged_records:
        logger.warning("[%s] 合并后无有效记录，放弃写入。", basket_id)
        return False

    base_date_config = cfg.get("water_level", {}).get("base_date", "2023-10-23")
    wl_summary, wl_series = build_water_level_payload(
        records=merged_records,
        basket=basket,
        base_date_config=base_date_config,
        member_count_override=len(merged_records[-1]["etfs"]),
    )

    now_bjt = datetime.now(BJT).isoformat(timespec="seconds")
    active_latest_codes = {e["code"] for e in merged_records[-1]["etfs"]}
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
            "auto_discovered_count": auto_added,
            "etfs": [
                {
                    "code": e["code"],
                    "name": e["name"],
                    "short_name": e["short_name"],
                    "exchange": e["exchange"],
                }
                for e in etf_defs
                if e["code"] in active_latest_codes
            ],
        },
        "summary": wl_summary,
        "water_level_series": wl_series,
        "records": merged_records,
    }

    validate_dataset(payload)
    logger.info(
        "[%s] 校验通过！共 %d 个交易日，最新 %s，活跃 %d 只 ETF，净流入 %+.2f 亿，水位 %.1f%%。",
        basket_id,
        len(merged_records),
        merged_records[-1]["date"],
        len(merged_records[-1]["etfs"]),
        merged_records[-1]["total_net_flow"],
        wl_summary["current_water_level"],
    )

    if dry_run:
        logger.info("[%s] --dry-run 模式：跳过文件写入。", basket_id)
        return True

    atomic_write_json(output_path, payload)
    logger.info("[%s] 已写入静态数据文件 -> %s", basket_id, output_path)
    return True


def run_self_check(cfg: dict[str, Any], basket_id: str) -> None:
    """校验现有 JSON 数据文件并自检异常值保护与自动发现规则。"""
    basket = cfg["baskets"][basket_id]
    output_path = ROOT / basket["output_file"]
    if not output_path.exists():
        raise FileNotFoundError(f"未找到数据文件: {output_path}")

    with output_path.open("r", encoding="utf-8") as f:
        payload = json.load(f)
    validate_dataset(payload)
    logger.info(
        "现有文件校验通过：%s（共 %d 日，%d 只成分ETF，区间 %s ~ %s）",
        output_path.name,
        len(payload["records"]),
        len(payload["meta"]["etfs"]),
        payload["records"][0]["date"],
        payload["records"][-1]["date"],
    )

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
    assert abs(res["net_flow"]) < 0.01, f"异常平滑失败: {res['net_flow']}"

    # 校验自动发现纯净度规则（沪深300增强/创业板50 必须被排除）
    assert not match_etf_to_basket(
        code="561300",
        name="国泰沪深300增强策略ETF",
        tracked_index_text="000300",
        basket=cfg["baskets"]["hs300"],
    ), "增强策略ETF应被排除"
    assert not match_etf_to_basket(
        code="159949",
        name="华安创业板50ETF",
        tracked_index_text="399673",
        basket=cfg["baskets"]["cyb"],
    ), "创业板50ETF应被排除出创业板指"


def main() -> int:
    parser = argparse.ArgumentParser(description="全市场宽基ETF资金流向与筹码水位自动抓取脚本")
    parser.add_argument("--mode", choices=["incremental", "full"], default="incremental")
    parser.add_argument("--days", type=int, default=800)
    parser.add_argument("--basket", type=str, default=None)
    parser.add_argument("--all", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--validate-only", action="store_true")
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

    if args.validate_only:
        for bid in target_ids:
            run_self_check(cfg, bid)
        logger.info("全部 %d 个篮子校验与规则自检通过！", len(target_ids))
        return 0

    # 一次拉取上交所+深交所全量在市 ETF 目录，供所有篮子复用
    catalog_cache: list[dict[str, str]] | None = None
    if cfg.get("auto_discover_official_etfs", True):
        catalog_cache = []
        try:
            catalog_cache.extend(fetch_official_sse_etf_catalog())
        except Exception as exc:  # noqa: BLE001
            logger.warning("上交所官网目录拉取失败：%s", exc)
        try:
            catalog_cache.extend(fetch_official_szse_etf_catalog())
        except Exception as exc:  # noqa: BLE001
            logger.warning("深交所官网目录拉取失败：%s", exc)
        logger.info("已获取沪深两市官网 ETF 目录共 %d 只。", len(catalog_cache))

    any_failed = False
    for bid in target_ids:
        try:
            update_basket(
                cfg=cfg,
                basket_id=bid,
                mode=args.mode,
                days=args.days,
                dry_run=args.dry_run,
                catalog_cache=catalog_cache,
            )
        except Exception as exc:  # noqa: BLE001
            any_failed = True
            logger.error("更新篮子 [%s] 失败：%s", bid, exc)

    return 1 if any_failed else 0


if __name__ == "__main__":
    sys.exit(main())
