#!/usr/bin/env python3
"""
国家队核心宽基 ETF 资金流向 & 筹码水位每日自动抓取脚本（零服务器架构数据层）

针对 GitHub Actions 海外节点深度优化：
  1. 强制 IPv4 出口，避免国内交易所域名解析 IPv6 导致 [Errno 101] Network is unreachable。
  2. 日线 OHLCV（指数 & 不复权 ETF）：优先腾讯财经直连 (web.ifzq.gtimg.cn)，降级新浪 (akshare)，
     彻底避开东方财富 push2 对海外 IP 的高频断连限流。
  3. 交易所份额：上交所单日一次全量拉取 + 深交所分页批量拉取 + 多线程并发 + 跨篮子共享缓存 + 熔断保护。
  4. 官网全量自动发现 + 历史上市日兼容 + 基金拆分/合并异常平滑 + 标准化复权筹码水位计算。
"""

from __future__ import annotations

import argparse
import json
import logging
import math
import os
import random
import re
import socket
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, TypeVar

try:
    import requests
    import urllib3.util.connection as urllib3_cn

    # 强制使用 IPv4，解决 GitHub Actions 节点访问国内交易所解析 IPv6 报 Network is unreachable
    urllib3_cn.allowed_gai_family = lambda: socket.AF_INET  # type: ignore[assignment]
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

_THREAD_LOCAL = threading.local()
_CACHE_LOCK = threading.Lock()
_SSE_DAILY_CACHE: dict[str, dict[str, float]] = {}
_SZSE_DAILY_CACHE: dict[str, dict[str, float]] = {}
_SZSE_CONSECUTIVE_FAILS = 0
_SZSE_CIRCUIT_OPEN = False


def get_session() -> Any:
    if requests is None:
        raise RuntimeError("缺少 requests 依赖，请先安装 scripts/requirements.txt")
    sess = getattr(_THREAD_LOCAL, "session", None)
    if sess is None:
        sess = requests.Session()
        sess.headers.update(COMMON_HEADERS)
        _THREAD_LOCAL.session = sess
    return sess


def strip_html(text: str) -> str:
    return re.sub(r"<[^>]+>", "", str(text or "")).strip()


def with_retry(
    fn: Callable[[], T],
    desc: str,
    retries: int = 3,
    base_delay: float = 0.8,
) -> T:
    last_err: Exception | None = None
    for attempt in range(1, retries + 1):
        try:
            return fn()
        except Exception as exc:  # noqa: BLE001
            last_err = exc
            if attempt < retries:
                sleep_s = base_delay * (2 ** (attempt - 1)) + random.uniform(0.1, 0.4)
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
    """从上交所官网公开接口获取全市场在市 ETF 列表。"""
    if requests is None:
        return []
    url = "https://query.sse.com.cn/commonQuery.do"
    headers = {"Referer": "https://www.sse.com.cn/assortment/fund/etf/home/"}
    params = {
        "isPagination": "false",
        "sqlId": "COMMON_SSE_ZQPZ_ETFZL_XXPL_ETFLIST_SEARCH_L",
    }

    def _req() -> dict[str, Any]:
        resp = get_session().get(url, params=params, headers=headers, timeout=12)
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
    """从深交所基金官网（fund.szse.cn）分页获取全市场在市 ETF 列表。"""
    if requests is None:
        return []
    url = "https://fund.szse.cn/api/report/ShowReport/data"
    headers = {"Referer": "https://fund.szse.cn/marketdata/fundslist/index.html"}
    out: list[dict[str, str]] = []
    page = 1
    page_count = 1
    while page <= page_count and page <= 20:
        params = {
            "SHOWTYPE": "JSON",
            "CATALOGID": "1945",
            "TABKEY": "tab1",
            "PAGENO": str(page),
            "PAGESIZE": "100",
            "random": str(random.random()),
        }

        def _req(p: dict[str, str] = params) -> Any:
            resp = get_session().get(url, params=p, headers=headers, timeout=12)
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
    return out


def discover_and_merge_etfs(
    cfg: dict[str, Any],
    basket: dict[str, Any],
    catalog_cache: list[dict[str, str]] | None = None,
) -> tuple[list[dict[str, Any]], int]:
    seed_etfs: list[dict[str, Any]] = [dict(e) for e in basket.get("etfs", [])]
    seen = {e["code"] for e in seed_etfs}

    if not cfg.get("auto_discover_official_etfs", True) or not catalog_cache:
        return seed_etfs, 0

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
    """获取 A 股交易日历（兼容 akshare 新旧接口名）。"""
    if ak is not None:
        cal_fn = getattr(ak, "calendar_trade_date_hist_sina", None) or getattr(
            ak, "tool_trade_date_hist_sina", None
        )
        if cal_fn is not None:
            try:
                df = with_retry(cal_fn, desc="获取A股交易日历(akshare)", retries=2)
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


def secid_to_tencent_symbol(secid: str) -> str:
    prefix, code = secid.split(".", 1)
    return f"{'sh' if prefix == '1' else 'sz'}{code}"


def fetch_tencent_kline(
    secid: str,
    start_date: str,
    end_date: str,
) -> dict[str, dict[str, float]]:
    """直连腾讯财经历史日线接口（不复权）。"""
    symbol = secid_to_tencent_symbol(secid)
    url = "https://web.ifzq.gtimg.cn/appstock/app/kline/kline"
    params = {
        "param": f"{symbol},day,{start_date},{end_date},1500",
    }

    def _req() -> dict[str, Any]:
        resp = get_session().get(url, params=params, timeout=12)
        resp.raise_for_status()
        data = resp.json()
        node = (data.get("data") or {}).get(symbol) or {}
        klines = node.get("day") or node.get("qfqday")
        if not klines:
            raise ValueError(f"腾讯财经未返回 K 线数据: {symbol}")
        return {"klines": klines}

    payload = with_retry(_req, desc=f"腾讯K线({symbol})", retries=2)
    result: dict[str, dict[str, float]] = {}
    prev_close: float | None = None
    for row in payload["klines"]:
        d = str(row[0])[:10]
        open_p = float(row[1])
        close_p = float(row[2])
        high_p = float(row[3])
        low_p = float(row[4])
        vol = float(row[5]) if len(row) > 5 else 0.0
        pct = (
            round(((close_p - prev_close) / prev_close) * 100.0, 2)
            if prev_close and prev_close > 0
            else 0.0
        )
        prev_close = close_p
        result[d] = {
            "open": open_p,
            "close": close_p,
            "high": high_p,
            "low": low_p,
            "volume": vol,
            "pct_chg": pct,
        }
    return result


def _df_to_ohlcv_map(df: Any, start_date: str, end_date: str) -> dict[str, dict[str, float]]:
    out: dict[str, dict[str, float]] = {}
    prev_c: float | None = None
    for _, row in df.iterrows():
        d = str(row["date"])[:10]
        c = float(row["close"])
        if start_date <= d <= end_date:
            pct = round(((c - prev_c) / prev_c) * 100.0, 2) if prev_c and prev_c > 0 else 0.0
            out[d] = {
                "open": float(row["open"]),
                "close": c,
                "high": float(row["high"]),
                "low": float(row["low"]),
                "volume": float(row["volume"]),
                "pct_chg": pct,
            }
        prev_c = c
    return out


def fetch_index_ohlcv(
    index_code: str,
    index_secid: str,
    start_date: str,
    end_date: str,
) -> dict[str, dict[str, float]]:
    """抓取指数日线 OHLCV（优先新浪 akshare，降级腾讯直连）。"""
    if ak is not None:
        idx_fn = getattr(ak, "index_zh_daily_sina", None) or getattr(
            ak, "stock_zh_index_daily", None
        )
        if idx_fn is not None:
            sym = secid_to_tencent_symbol(index_secid)
            try:
                df = with_retry(
                    lambda: idx_fn(symbol=sym),
                    desc=f"新浪指数日线({sym})",
                    retries=2,
                )
                out = _df_to_ohlcv_map(df, start_date, end_date)
                if out:
                    return out
            except Exception as exc:  # noqa: BLE001
                logger.warning("新浪指数日线(%s)失败，降级腾讯直连：%s", sym, exc)

    return fetch_tencent_kline(index_secid, start_date, end_date)


def fetch_etf_ohlcv(
    code: str,
    secid: str,
    start_date: str,
    end_date: str,
) -> dict[str, dict[str, float]]:
    """抓取单只 ETF 不复权日线收盘价（优先新浪 akshare，降级腾讯直连）。"""
    if ak is not None:
        etf_fn = getattr(ak, "fund_etf_hist_sina", None)
        if etf_fn is not None:
            sym = secid_to_tencent_symbol(secid)
            try:
                df = with_retry(
                    lambda: etf_fn(symbol=sym),
                    desc=f"新浪ETF日线({sym})",
                    retries=2,
                )
                out = _df_to_ohlcv_map(df, start_date, end_date)
                if out:
                    return out
            except Exception as exc:  # noqa: BLE001
                logger.warning("新浪ETF日线(%s)失败，降级腾讯直连：%s", sym, exc)

    return fetch_tencent_kline(secid, start_date, end_date)


def fetch_sse_etf_shares_by_date(trade_date: str, codes: set[str]) -> dict[str, float]:
    """直连上交所公开 ETF 规模接口，单日全量缓存供所有篮子复用，返回总份额（万份）。"""
    if requests is None or not codes:
        return {}

    with _CACHE_LOCK:
        cached = _SSE_DAILY_CACHE.get(trade_date)
    if cached is not None:
        return {c: cached[c] for c in codes if c in cached}

    url = "https://query.sse.com.cn/commonQuery.do"
    headers = {"Referer": "https://www.sse.com.cn/market/funddata/volumn/etfvolumn/"}
    params = {
        "isPagination": "false",
        "sqlId": "COMMON_SSE_ZQPZ_ETFZL_XXPL_ETFGM_SEARCH_L",
        "STAT_DATE": trade_date,
    }

    def _req() -> dict[str, Any]:
        resp = get_session().get(url, params=params, headers=headers, timeout=12)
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

    with _CACHE_LOCK:
        _SSE_DAILY_CACHE[trade_date] = day_all
    return {c: day_all[c] for c in codes if c in day_all}


_SZSE_NET_LOCK = threading.Lock()
_SZSE_DAILY_CACHE: dict[str, dict[str, float]] = {}
_SZSE_FETCHED_CHUNKS: set[tuple[str, str]] = set()


def _fetch_szse_daily_chunk(chunk_start: str, chunk_end: str) -> dict[str, dict[str, float]]:
    """
    直连深交所官方「基金规模-日频」历史接口（https://www.szse.cn/market/fund/volume/etf/index.html）：
    CATALOGID=scsj_fund_jjgm，单次查询区间不超过 6 个月，返回 {YYYY-MM-DD: {code: shares_wan}}。
    """
    import io
    import warnings
    import pandas as pd

    url = "https://www.szse.cn/api/report/ShowReport"
    headers = {
        "Host": "www.szse.cn",
        "Referer": "https://www.szse.cn/market/fund/volume/etf/index.html",
    }
    params = {
        "SHOWTYPE": "xlsx",
        "CATALOGID": "scsj_fund_jjgm",
        "TABKEY": "tab1",
        "txtStart": chunk_start,
        "txtEnd": chunk_end,
        "jjlb": "ETF",
        "random": str(random.random()),
    }

    def _req() -> Any:
        resp = get_session().get(url, params=params, headers=headers, timeout=25)
        resp.raise_for_status()
        if len(resp.content) < 200:
            raise ValueError(f"深交所日频规模 xlsx 响应过小({len(resp.content)}B)")
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            parsed = pd.read_excel(io.BytesIO(resp.content), engine="openpyxl", dtype=str)
        if (parsed is None or parsed.empty) and chunk_end >= "2017-01-03":
            raise ValueError(
                f"深交所日频规模返回空表({len(resp.content)}B, cols={list(parsed.columns) if parsed is not None else []})"
            )
        return parsed

    try:
        df = with_retry(
            _req,
            desc=f"深交所日频ETF规模({chunk_start}~{chunk_end})",
            retries=3,
            base_delay=1.5,
        )
    except Exception as exc:  # noqa: BLE001
        if chunk_end < "2017-01-03":
            return {}
        raise exc

    chunk_map: dict[str, dict[str, float]] = {}
    if df is None or df.empty:
        return chunk_map

    date_col = next((c for c in df.columns if "日期" in str(c)), None)
    code_col = next((c for c in df.columns if "代码" in str(c)), None)
    vol_col = next(
        (c for c in df.columns if "基金规模" in str(c) or "基金份额" in str(c) or "份额" in str(c) or "规模" in str(c)),
        None,
    )
    if not (date_col and code_col and vol_col):
        logger.warning("深交所日频规模(%s~%s)列名异常: %s", chunk_start, chunk_end, list(df.columns))
        return chunk_map

    vol_col_str = str(vol_col)
    for _, row in df.iterrows():
        raw_dt = str(row[date_col]).strip()
        if len(raw_dt) < 10 or not raw_dt[:4].isdigit():
            continue
        dt_str = raw_dt[:10]

        raw_code = str(row[code_col]).strip()
        if "." in raw_code:
            raw_code = raw_code.split(".", 1)[0]
        sc = raw_code.zfill(6)
        if not (len(sc) == 6 and sc.isdigit()):
            continue

        rv = str(row[vol_col]).replace(",", "").strip()
        if not rv or rv in ("-", "nan", "None"):
            continue
        try:
            val = float(rv)
        except ValueError:
            continue
        if val <= 0:
            continue

        if "亿" in vol_col_str:
            shares_wan = round(val * 10000.0, 2)
        elif "万" in vol_col_str:
            shares_wan = round(val, 2)
        else:
            # 深交所 scsj_fund_jjgm 字段「基金规模(份)」单位恒为「份」，统一除以 10000 转为万份
            shares_wan = round(val / 10000.0, 2)

        chunk_map.setdefault(dt_str, {})[sc] = shares_wan

    return chunk_map


def prefetch_szse_daily_shares_range(
    start_date: str, end_date: str, chunk_days: int = 169
) -> None:
    """按分段并发拉取深交所 ETF 历史日频份额并写入全局缓存（全流程跨篮子复用）。"""
    global _SZSE_CIRCUIT_OPEN
    if requests is None or _SZSE_CIRCUIT_OPEN:
        return

    s_dt = date.fromisoformat(start_date)
    e_dt = date.fromisoformat(end_date)
    if s_dt > e_dt:
        return

    chunks: list[tuple[str, str]] = []
    cur = s_dt
    while cur <= e_dt:
        nxt = min(e_dt, cur + timedelta(days=chunk_days))
        key = (cur.isoformat(), nxt.isoformat())
        with _SZSE_NET_LOCK:
            if key not in _SZSE_FETCHED_CHUNKS:
                chunks.append(key)
        cur = nxt + timedelta(days=1)

    if not chunks:
        return

    logger.info(
        "正在并发抓取深交所官方日频 ETF 份额历史（%s ~ %s，共 %d 个分段）...",
        start_date,
        end_date,
        len(chunks),
    )
    ok_chunks = 0
    total_days_loaded = 0
    with ThreadPoolExecutor(max_workers=4) as pool:
        futs = {pool.submit(_fetch_szse_daily_chunk, cs, ce): (cs, ce) for cs, ce in chunks}
        for fut in as_completed(futs):
            cs, ce = futs[fut]
            try:
                cmap = fut.result()
                with _SZSE_NET_LOCK:
                    _SZSE_FETCHED_CHUNKS.add((cs, ce))
                    for d_str, d_codes in cmap.items():
                        _SZSE_DAILY_CACHE.setdefault(d_str, {}).update(d_codes)
                ok_chunks += 1
                total_days_loaded += len(cmap)
            except Exception as exc:  # noqa: BLE001
                logger.warning("深交所日频份额分段(%s~%s)拉取失败：%s", cs, ce, exc)

    if ok_chunks == 0:
        logger.error("深交所日频份额接口全部失败，触发熔断保护。")
        _SZSE_CIRCUIT_OPEN = True
    else:
        with _SZSE_NET_LOCK:
            all_d = sorted(_SZSE_DAILY_CACHE.keys())
        logger.info(
            "深交所官方日频 ETF 份额拉取完成（成功 %d/%d 段，新增 %d 个交易日，缓存覆盖 %s ~ %s）。",
            ok_chunks,
            len(chunks),
            total_days_loaded,
            all_d[0] if all_d else "无",
            all_d[-1] if all_d else "无",
        )


def fetch_szse_etf_shares_by_date(trade_date: str, codes: set[str]) -> dict[str, float]:
    """从深交所日频份额全局缓存中读取指定交易日的 ETF 份额（万份）。"""
    if not codes:
        return {}
    with _SZSE_NET_LOCK:
        day_all = _SZSE_DAILY_CACHE.get(trade_date)
    if not day_all:
        return {}
    return {c: day_all[c] for c in codes if c in day_all}


_SZSE_QUARTERLY_CACHE: dict[str, list[tuple[str, float]]] = {}


def fetch_szse_quarterly_shares_history(code: str) -> list[tuple[str, float]]:
    """
    从天天基金 F10 公开页面抓取单只深市 ETF 的历史季报总份额（单位转换为万份）：
    https://fundf10.eastmoney.com/FundArchivesDatas.aspx?type=gmbd&code=159915
    返回按日期升序排列的 [(YYYY-MM-DD, shares_wan), ...]。
    """
    if requests is None:
        return []
    with _CACHE_LOCK:
        if code in _SZSE_QUARTERLY_CACHE:
            return _SZSE_QUARTERLY_CACHE[code]

    url = "https://fundf10.eastmoney.com/FundArchivesDatas.aspx"
    params = {"type": "gmbd", "code": code}
    headers = {"Referer": f"https://fundf10.eastmoney.com/gmbd_{code}.html"}
    points: list[tuple[str, float]] = []
    try:
        def _req() -> str:
            resp = get_session().get(url, params=params, headers=headers, timeout=12)
            resp.raise_for_status()
            return resp.text

        text = with_retry(_req, desc=f"天天基金季报份额({code})", retries=2, base_delay=0.8)
        # 解析 HTML 表格行：<tr><td>2025-12-31</td><td>...</td><td>...</td><td>期末总份额(亿份)</td>...</tr>
        rows = re.findall(r"<tr[^>]*>(.*?)</tr>", text, flags=re.S | re.I)
        for row_html in rows:
            cells = [strip_html(c) for c in re.findall(r"<td[^>]*>(.*?)</td>", row_html, flags=re.S | re.I)]
            if len(cells) < 4:
                continue
            dt_str = cells[0].strip()
            if not re.match(r"^\d{4}-\d{2}-\d{2}$", dt_str):
                continue
            # 第 4 列（索引 3）为“期末总份额（亿份）”，乘以 10000 转为万份
            raw_shares_yi = cells[3].replace(",", "").strip()
            if raw_shares_yi and raw_shares_yi not in ("---", "--", "-"):
                try:
                    val_wan = round(float(raw_shares_yi) * 10000.0, 2)
                    if val_wan > 0:
                        points.append((dt_str, val_wan))
                except ValueError:
                    continue
        points.sort(key=lambda x: x[0])
    except Exception as exc:  # noqa: BLE001
        logger.warning("拉取 %s 季报历史份额失败：%s", code, exc)

    with _CACHE_LOCK:
        _SZSE_QUARTERLY_CACHE[code] = points
    return points


def lookup_quarterly_share_on_date(
    q_points: list[tuple[str, float]],
    target_date: str,
    latest_date: str,
    latest_snapshot_wan: float,
) -> float | None:
    """
    根据季报份额锚点与最新深交所快照，对历史交易日做线性平滑插值（还原历史存量水位走势）。
    若 target_date 早于该 ETF 首个季报期 100 天以上，返回 None（视为尚未上市）。
    """
    if not q_points:
        return latest_snapshot_wan

    anchors = list(q_points)
    if not anchors or anchors[-1][0] < latest_date:
        anchors.append((latest_date, latest_snapshot_wan))

    first_dt = date.fromisoformat(anchors[0][0])
    cur_dt = date.fromisoformat(target_date)
    if (first_dt - cur_dt).days > 100:
        return None
    if cur_dt <= first_dt:
        return anchors[0][1]

    for idx in range(len(anchors) - 1):
        d0, v0 = anchors[idx]
        d1, v1 = anchors[idx + 1]
        if d0 <= target_date <= d1:
            dt0 = date.fromisoformat(d0)
            dt1 = date.fromisoformat(d1)
            span = (dt1 - dt0).days
            if span <= 0:
                return v1
            ratio = (cur_dt - dt0).days / span
            return round(v0 + (v1 - v0) * ratio, 2)

    return anchors[-1][1]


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


def sanitize_cross_day_splits(
    records: list[dict[str, Any]],
    anomaly_cfg: dict[str, Any],
) -> int:
    """
    A 股 ETF 基金拆分/合并折算常见于 T 日登记份额变动、T+1 日调整交易收盘价。
    本函数扫描相邻交易日（T 与 T+1），识别跨日反向折算并同时修正：
      1. 当日单只 ETF 净流入（按 T+1 折算后价格计算真实总规模差，剔除假天量柱）
      2. 当日篮子 total_net_flow 与 has_anomaly
      3. 记录 effective_close 供水位计算消除 1 日假水位坑
    返回修复的异常事件数。
    """
    share_thresh = float(anomaly_cfg.get("share_change_pct_threshold", 0.35))
    price_thresh = float(anomaly_cfg.get("price_inverse_pct_threshold", 0.20))
    fixed_count = 0

    prev_map: dict[str, tuple[float, float]] = {}
    for i, rec in enumerate(records):
        nxt_map = (
            {e["code"]: e for e in records[i + 1].get("etfs", [])}
            if i + 1 < len(records)
            else {}
        )
        idx_pct = float(rec["index"].get("pct_chg", 0.0))
        rec_total = 0.0
        rec_anomaly = False

        for etf in rec.get("etfs", []):
            code = etf["code"]
            cur_shares = float(etf["shares"])
            cur_close = float(etf["close"])
            etf.pop("_effective_close", None)

            if code in prev_map and prev_map[code][0] > 0:
                prev_shares, prev_close = prev_map[code]
                share_chg_pct = (cur_shares - prev_shares) / prev_shares
                price_chg_t = (cur_close - prev_close) / prev_close if prev_close > 0 else 0.0
                nxt_close = (
                    float(nxt_map[code]["close"])
                    if code in nxt_map and nxt_map[code].get("close", 0) > 0
                    else cur_close
                )
                price_chg_t1 = (nxt_close - cur_close) / cur_close if cur_close > 0 else 0.0

                is_same_day_split = (
                    abs(share_chg_pct) > share_thresh
                    and abs(price_chg_t) > price_thresh
                    and (share_chg_pct * price_chg_t < 0)
                )
                is_next_day_split = (
                    abs(share_chg_pct) > share_thresh
                    and abs(price_chg_t1) > price_thresh
                    and (share_chg_pct * price_chg_t1 < 0)
                )

                if is_same_day_split or is_next_day_split:
                    eff_close = nxt_close if is_next_day_split else cur_close
                    prev_aum_yi = (prev_shares * prev_close) / 10000.0
                    cur_aum_yi = (cur_shares * eff_close) / 10000.0
                    expected_aum_yi = prev_aum_yi * (1.0 + idx_pct / 100.0)
                    etf["net_flow"] = round(cur_aum_yi - expected_aum_yi, 4)
                    etf["anomaly"] = True
                    etf["_effective_close"] = eff_close
                    if is_next_day_split:
                        etf["anomaly_reason"] = (
                            f"T日份额变动{share_chg_pct:+.1%}且T+1日价格反向折算{price_chg_t1:+.1%}"
                            "（基金拆分/合并），已按折算后总规模平滑"
                        )
                    else:
                        etf["anomaly_reason"] = (
                            f"单日份额变动{share_chg_pct:+.1%}且价格反向折算{price_chg_t:+.1%}"
                            "（基金拆分/合并），已按总规模平滑"
                        )
                    fixed_count += 1

            rec_total += float(etf["net_flow"])
            if etf.get("anomaly"):
                rec_anomaly = True
            prev_map[code] = (cur_shares, cur_close)

        rec["total_net_flow"] = round(rec_total, 4)
        rec["has_anomaly"] = rec_anomaly

    return fixed_count


def build_water_level_payload(
    *,
    records: list[dict[str, Any]],
    basket: dict[str, Any],
    base_date_config: str = "2023-10-23",
    member_count_override: int | None = None,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    raw_points: list[tuple[str, float]] = []
    for rec in records:
        idx_close = float(rec["index"]["close"])
        divisor = idx_close / 1000.0 if idx_close > 0 else 1.0
        total_aum_yi = 0.0
        for etf in rec["etfs"]:
            eff_close = float(etf.pop("_effective_close", etf["close"]))
            etf_aum_yi = (float(etf["shares"]) * eff_close) / 10000.0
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


def _strip_updated_at(payload: dict[str, Any]) -> dict[str, Any]:
    """返回去除 meta.updated_at 后的浅拷贝，用于语义比较避免无新数据时重复提交。"""
    cloned = dict(payload)
    meta = cloned.get("meta")
    if isinstance(meta, dict) and "updated_at" in meta:
        meta_copy = dict(meta)
        meta_copy.pop("updated_at", None)
        cloned["meta"] = meta_copy
    return cloned


def atomic_write_json(path: Path, payload: dict[str, Any]) -> bool:
    """原子写入 JSON；若文件内容除 meta.updated_at 外完全一致，则跳过写入返回 False。"""
    if path.exists():
        try:
            with path.open("r", encoding="utf-8") as f:
                existing = json.load(f)
            if _strip_updated_at(existing) == _strip_updated_at(payload):
                return False
        except Exception:  # noqa: BLE001
            pass

    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(".json.tmp")
    with tmp_path.open("w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp_path, path)
    return True


def update_basket(
    cfg: dict[str, Any],
    basket_id: str,
    mode: str,
    days: int,
    dry_run: bool,
    catalog_cache: list[dict[str, str]] | None = None,
    start_date_override: str | None = None,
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
        if start_date_override:
            start_str = start_date_override
        else:
            start_str = (today_bjt - timedelta(days=int(days * 1.6) + 25)).isoformat()
    else:
        latest_existing = max(existing_records.keys())
        start_str = (date.fromisoformat(latest_existing) - timedelta(days=5)).isoformat()

    trade_dates = get_trading_calendar(start_str, end_str)
    if mode == "full" and not start_date_override and len(trade_dates) > days:
        trade_dates = trade_dates[-days:]

    if not trade_dates:
        logger.info("[%s] 区间 %s ~ %s 内无交易日，跳过。", basket_id, start_str, end_str)
        return False

    fetch_start = trade_dates[0]
    fetch_end = trade_dates[-1]
    logger.info(
        "[%s] 开始并发抓取行情：%s ~ %s（%d 个交易日，全市场 %d 只 ETF）",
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
    with ThreadPoolExecutor(max_workers=6) as pool:
        future_map = {
            pool.submit(fetch_etf_ohlcv, e["code"], e["secid"], fetch_start, fetch_end): e["code"]
            for e in etf_defs
        }
        for fut in as_completed(future_map):
            code = future_map[fut]
            try:
                etf_price_maps[code] = fut.result()
            except Exception as exc:  # noqa: BLE001
                logger.warning("[%s] ETF %s 行情拉取失败：%s", basket_id, code, exc)
                etf_price_maps[code] = {}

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

    if sz_codes and dates_to_fetch_shares:
        prefetch_szse_daily_shares_range(dates_to_fetch_shares[0], dates_to_fetch_shares[-1])

    logger.info(
        "[%s] 正在并发抓取 %d 个交易日的全量 ETF 份额（SH=%d, SZ=%d）...",
        basket_id,
        len(dates_to_fetch_shares),
        len(sh_codes),
        len(sz_codes),
    )

    def _fetch_day(d: str) -> tuple[str, dict[str, float]]:
        day_shares: dict[str, float] = {}
        if sh_codes:
            try:
                day_shares.update(fetch_sse_etf_shares_by_date(d, sh_codes))
            except Exception as exc:  # noqa: BLE001
                logger.warning("[%s] %s 上交所份额抓取失败：%s", basket_id, d, exc)
        if sz_codes:
            try:
                day_shares.update(fetch_szse_etf_shares_by_date(d, sz_codes))
            except Exception as exc:  # noqa: BLE001
                logger.warning("[%s] %s 深交所份额抓取失败：%s", basket_id, d, exc)
        return d, day_shares

    shares_by_date: dict[str, dict[str, float]] = {}
    latest_valid_date = valid_dates[-1]
    prev_active_count = (
        len(existing_records[max(existing_records.keys())]["etfs"])
        if existing_records
        else 0
    )

    with ThreadPoolExecutor(max_workers=12) as pool:
        futs = [pool.submit(_fetch_day, d) for d in dates_to_fetch_shares]
        done_cnt = 0
        for fut in as_completed(futs):
            done_cnt += 1
            d, day_shares = fut.result()
            if not day_shares:
                continue
            # 若篮子包含上交所 ETF，必须确保上交所当日份额已披露，避免写入只有深市的半截日期
            if sh_codes and not any(c in day_shares for c in sh_codes):
                continue
            anchor_hit = [c for c in anchor_codes if c in day_shares]
            if not anchor_hit and len(day_shares) < max(1, len(etf_defs) // 4):
                continue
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
            if done_cnt % 250 == 0 or done_cnt == len(dates_to_fetch_shares):
                logger.info("[%s] 份额抓取进度：%d / %d", basket_id, done_cnt, len(dates_to_fetch_shares))

    if not shares_by_date:
        logger.info("[%s] 未获取到新的完整盘后份额数据，保留现有文件不变。", basket_id)
        return False

    # 统计深交所官方日频份额最早覆盖日期；若全量回溯起点早于深交所日频归档起点，仅对更早区间用季报补齐存量
    earliest_szse_daily: str | None = None
    first_sz_daily_by_code: dict[str, tuple[str, float]] = {}
    if sz_codes:
        for d in sorted(shares_by_date.keys()):
            ds = shares_by_date[d]
            for c in sz_codes:
                if c in ds:
                    if earliest_szse_daily is None or d < earliest_szse_daily:
                        earliest_szse_daily = d
                    if c not in first_sz_daily_by_code:
                        first_sz_daily_by_code[c] = (d, ds[c])

    sz_quarterly_maps: dict[str, list[tuple[str, float]]] = {}
    if mode == "full" and sz_codes and (earliest_szse_daily is None or valid_dates[0] < earliest_szse_daily):
        with ThreadPoolExecutor(max_workers=6) as pool:
            q_futs = {pool.submit(fetch_szse_quarterly_shares_history, c): c for c in sz_codes}
            for fut in as_completed(q_futs):
                c = q_futs[fut]
                sz_quarterly_maps[c] = fut.result()
        loaded_q = sum(1 for v in sz_quarterly_maps.values() if v)
        logger.info(
            "[%s] 深交所日频份额起始日为 %s；已为更早区间拉取 %d/%d 只深市 ETF 季报存量兜底。",
            basket_id,
            earliest_szse_daily or "无",
            loaded_q,
            len(sz_codes),
        )

    pre_daily_dates: set[str] = set()
    if mode == "full" and sz_codes and sz_quarterly_maps and earliest_szse_daily:
        pre_daily_dates = {d for d in valid_dates if d < earliest_szse_daily and d in index_map}

    all_dates = sorted(set(existing_records.keys()) | set(shares_by_date.keys()) | pre_daily_dates)
    merged_records: list[dict[str, Any]] = []
    prev_etf_state: dict[str, tuple[float, float]] = {}
    had_sz_quarterly_before: set[str] = set()
    used_sz_quarterly = False

    for d in all_dates:
        if (d in shares_by_date or d in pre_daily_dates) and d in index_map:
            idx_bar = index_map[d]
            day_shares = shares_by_date.get(d, {})
            etf_rows = []
            total_net_flow = 0.0
            has_anomaly = False

            for etf in etf_defs:
                code = etf["code"]
                has_real_daily = code in day_shares
                is_sz_pre_daily = (
                    not has_real_daily
                    and mode == "full"
                    and etf["exchange"] == "SZ"
                    and bool(sz_quarterly_maps.get(code))
                    and (earliest_szse_daily is None or d < earliest_szse_daily)
                )
                if not has_real_daily and not is_sz_pre_daily:
                    continue

                price_bar = etf_price_maps.get(code, {}).get(d)
                if not price_bar:
                    prev_close_fallback = prev_etf_state.get(code, (0.0, 0.0))[1]
                    if prev_close_fallback <= 0:
                        continue
                    cur_close = prev_close_fallback
                else:
                    cur_close = price_bar["close"]

                if is_sz_pre_daily:
                    anchor_date, anchor_val = first_sz_daily_by_code.get(
                        code, (all_dates[-1], sz_quarterly_maps[code][-1][1])
                    )
                    interp_shares = lookup_quarterly_share_on_date(
                        q_points=sz_quarterly_maps[code],
                        target_date=d,
                        latest_date=anchor_date,
                        latest_snapshot_wan=anchor_val,
                    )
                    if interp_shares is None:
                        continue
                    cur_shares = interp_shares
                    had_sz_quarterly_before.add(code)
                    used_sz_quarterly = True
                    # 季报插值日仅还原历史存量水位，不伪造每日净流入柱
                    row = {
                        "code": code,
                        "name": etf["name"],
                        "short_name": etf["short_name"],
                        "close": round(cur_close, 4),
                        "shares": round(cur_shares, 2),
                        "share_change": 0.0,
                        "net_flow": 0.0,
                        "anomaly": False,
                        "anomaly_reason": None,
                    }
                else:
                    cur_shares = day_shares[code]
                    prev_shares, prev_close = prev_etf_state.get(code, (None, None))  # type: ignore[assignment]
                    # 若前一日为季报插值、当日切入深交所真实日频首日，过渡日不产生假单日跳变
                    if code in had_sz_quarterly_before:
                        had_sz_quarterly_before.discard(code)
                        row = {
                            "code": code,
                            "name": etf["name"],
                            "short_name": etf["short_name"],
                            "close": round(cur_close, 4),
                            "shares": round(cur_shares, 2),
                            "share_change": 0.0,
                            "net_flow": 0.0,
                            "anomaly": False,
                            "anomaly_reason": None,
                        }
                    else:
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

    fixed_splits = sanitize_cross_day_splits(merged_records, anomaly_cfg)
    if fixed_splits > 0:
        logger.info("[%s] 跨日折算保护已自动平滑 %d 起基金拆分/合并事件。", basket_id, fixed_splits)

    base_date_config = cfg.get("water_level", {}).get("base_date", "2023-10-23")
    wl_summary, wl_series = build_water_level_payload(
        records=merged_records,
        basket=basket,
        base_date_config=base_date_config,
        member_count_override=len(merged_records[-1]["etfs"]),
    )

    now_bjt = datetime.now(BJT).isoformat(timespec="seconds")
    active_latest_codes = {e["code"] for e in merged_records[-1]["etfs"]}
    prev_meta: dict[str, Any] = {}
    if mode == "incremental" and output_path.exists():
        try:
            prev_meta = json.load(output_path.open("r", encoding="utf-8")).get("meta", {})
        except Exception:  # noqa: BLE001
            prev_meta = {}

    if not sz_codes:
        szse_source: str | None = None
        szse_daily_start: str | None = None
    elif mode == "incremental" and prev_meta.get("szse_history_source"):
        szse_source = prev_meta.get("szse_history_source")
        szse_daily_start = prev_meta.get("szse_daily_start_date")
    elif used_sz_quarterly:
        szse_source = "quarterly_f10"
        szse_daily_start = earliest_szse_daily
    else:
        szse_source = "szse_daily"
        szse_daily_start = earliest_szse_daily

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
            "szse_history_source": szse_source,
            "szse_daily_start_date": szse_daily_start,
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
        "[%s] 校验通过！共 %d 日，最新 %s，活跃 %d 只 ETF，净流入 %+.2f 亿，水位 %.1f%%。",
        basket_id,
        len(merged_records),
        merged_records[-1]["date"],
        len(merged_records[-1]["etfs"]),
        merged_records[-1]["total_net_flow"],
        wl_summary["current_water_level"],
    )

    if dry_run:
        return True

    written = atomic_write_json(output_path, payload)
    if written:
        logger.info("[%s] 已写入静态数据文件 -> %s", basket_id, output_path)
    else:
        logger.info("[%s] 数据与现有文件一致，跳过写入 -> %s", basket_id, output_path)
    return True


def run_self_check(cfg: dict[str, Any], basket_id: str) -> None:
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
    assert res["anomaly"] is True
    assert abs(res["net_flow"]) < 0.01


def classify_etf_category(code: str, name: str) -> str:
    """按基金名称与代码将全市场 ETF 归类为宽基 / 行业主题 / 跨境 / 商品 / 债券货币。"""
    n = name or ""
    if any(k in n for k in ("国债", "国开", "政金", "城投", "可转债", "转债", "短融", "信用债", "公司债", "科创债", "地债", "债券", "债基", "债ETF", "货币", "添益", "日利", "快线", "现金", "存单")):
        return "bond_money"
    if any(k in n for k in ("黄金", "上海金", "白银", "豆粕", "能源化工", "有色期货", "商品", "金ETF")):
        return "commodity"
    if any(k in n for k in ("恒生", "港股", "沪港深", "恒港", "港科", "港红利", "港信息", "港消费", "港创新药", "港医疗", "港生物", "港医", "港低波", "港汽车", "港车", "港金融", "港互联网", "创新药港", "H股", "HK", "中概", "纳斯达克", "纳指", "纳100", "标普", "道琼斯", "日经", "德国", "法国", "沙特", "印度", "亚太", "东南亚", "美国", "日本", "香港", "海外", "跨境", "QDII", "华安日", "易方达港")):
        return "cross_border"
    if any(k in n for k in ("沪深300", "300ETF", "上证50", "50ETF", "中证500", "500ETF", "中证1000", "1000ETF", "中证A500", "A500", "中证A50", "中证A100", "中证2000", "2000ETF", "中证800", "科创50", "科创100", "科创200", "科创综指", "创业板", "深证100", "深100", "深证成指", "上证180", "180ETF", "上证指数", "上证综指", "MSCI", "双创", "科创创业", "北证50", "深证50")):
        return "broad"
    return "sector"


def fetch_sina_etf_spot_quotes(codes_with_exchange: list[tuple[str, str]]) -> dict[str, dict[str, Any]]:
    """
    批量调用新浪行情接口（hq.sinajs.cn）拉取两市全部 ETF 最新收盘价、涨跌幅与简称。
    每批 80 只，1200 只仅需约 15 次轻量 HTTP 请求（2 秒内完成）。
    """
    if requests is None or not codes_with_exchange:
        return {}

    quotes: dict[str, dict[str, Any]] = {}
    batch_size = 80
    headers = {"Referer": "https://finance.sina.com.cn/"}

    def _fetch_batch(batch: list[tuple[str, str]]) -> dict[str, dict[str, Any]]:
        symbols = [f"{'sh' if ex == 'SH' else 'sz'}{c}" for c, ex in batch]
        url = f"https://hq.sinajs.cn/list={','.join(symbols)}"

        def _req() -> str:
            resp = get_session().get(url, headers=headers, timeout=12)
            resp.raise_for_status()
            resp.encoding = "gbk"
            return resp.text

        text = with_retry(_req, desc=f"新浪ETF批量行情({len(batch)}只)", retries=2, base_delay=0.6)
        out: dict[str, dict[str, Any]] = {}
        for line in text.splitlines():
            m = re.match(r'^var\s+hq_str_(sh|sz)(\d{6})="(.*)";?$', line.strip())
            if not m:
                continue
            code = m.group(2)
            body = m.group(3)
            if not body:
                continue
            parts = body.split(",")
            if len(parts) < 4:
                continue
            name = parts[0].strip()
            try:
                prev_close = float(parts[2]) if parts[2] else 0.0
                cur_price = float(parts[3]) if parts[3] else 0.0
            except ValueError:
                continue
            close_p = cur_price if cur_price > 0 else prev_close
            if close_p <= 0:
                continue
            pct = round(((close_p - prev_close) / prev_close) * 100.0, 2) if prev_close > 0 else 0.0
            out[code] = {"name": name, "close": round(close_p, 4), "pct_chg": pct}
        return out

    batches = [codes_with_exchange[i : i + batch_size] for i in range(0, len(codes_with_exchange), batch_size)]
    with ThreadPoolExecutor(max_workers=6) as pool:
        for res in pool.map(_fetch_batch, batches):
            quotes.update(res)
    return quotes


def update_market_etf_rank(
    cfg: dict[str, Any],
    catalog_cache: list[dict[str, str]] | None,
    dry_run: bool,
) -> bool:
    """
    聚合沪深两市全市场全部 ETF（1,100+ 只）近 20 个交易日的真实逐日申赎与净流入榜单，
    输出轻量静态文件 public/data/market_etf_rank.json。
    """
    today_bjt = datetime.now(BJT).date()
    start_str = (today_bjt - timedelta(days=50)).isoformat()
    end_str = today_bjt.isoformat()
    trade_dates = get_trading_calendar(start_str, end_str)
    if len(trade_dates) > 25:
        trade_dates = trade_dates[-25:]
    if len(trade_dates) < 2:
        return False

    # 先预热上交所近 25 个交易日全市场份额缓存（复用 _SSE_DAILY_CACHE），确定最新已披露交易日
    def _warm_sse(d: str) -> None:
        try:
            fetch_sse_etf_shares_by_date(d, {"510300"})
        except Exception:  # noqa: BLE001
            pass

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(_warm_sse, trade_dates))

    with _CACHE_LOCK:
        sse_snap = {d: dict(v) for d, v in _SSE_DAILY_CACHE.items() if d in trade_dates and v}

    if len(sse_snap) < 2:
        logger.warning("[market_rank] 上交所近 25 日有效份额不足 2 天，跳过全市场榜单生成。")
        return False

    sse_dates = sorted(sse_snap.keys())
    # 用上交所最新已披露日期作为深交所查询终点，按 10 天小分段拉取避免近期单表行数超限
    prefetch_szse_daily_shares_range(sse_dates[0], sse_dates[-1], chunk_days=10)

    with _SZSE_NET_LOCK:
        szse_snap = {d: dict(v) for d, v in _SZSE_DAILY_CACHE.items() if d in sse_snap and v}

    valid_days: list[str] = [d for d in sse_dates if sse_snap.get(d) and szse_snap.get(d)]

    if len(valid_days) < 2:
        logger.warning("[market_rank] 沪深两市共同有效交易日不足 2 天，跳过全市场榜单生成。")
        return False

    latest_date = valid_days[-1]
    name_map: dict[str, str] = {}
    exchange_map: dict[str, str] = {}
    for item in catalog_cache or []:
        c = item.get("code", "")
        if c:
            name_map[c] = item.get("name", c)
            exchange_map[c] = item.get("exchange", "SH" if c.startswith("5") else "SZ")

    # 汇总最新交易日两市全部活跃 ETF 代码
    latest_sse = sse_snap.get(latest_date, {})
    latest_szse = szse_snap.get(latest_date, {})
    all_codes: list[tuple[str, str]] = []
    for c in sorted(latest_sse.keys()):
        if len(c) == 6 and c.isdigit():
            exchange_map[c] = "SH"
            all_codes.append((c, "SH"))
    for c in sorted(latest_szse.keys()):
        if len(c) == 6 and c.isdigit() and c not in latest_sse:
            exchange_map[c] = "SZ"
            all_codes.append((c, "SZ"))

    logger.info("[market_rank] 正在拉取全市场 %d 只 ETF 最新行情并计算每日申赎榜单（最新 %s）...", len(all_codes), latest_date)
    quotes = fetch_sina_etf_spot_quotes(all_codes)

    cat_labels = {
        "broad": "宽基",
        "sector": "行业主题",
        "cross_border": "跨境",
        "commodity": "商品",
        "bond_money": "债券货币",
    }
    by_cat: dict[str, dict[str, Any]] = {
        k: {"label": v, "count": 0, "flow_1d": 0.0, "flow_5d": 0.0, "flow_20d": 0.0, "aum": 0.0}
        for k, v in cat_labels.items()
    }

    etf_rows: list[dict[str, Any]] = []
    total_f1 = 0.0
    total_f5 = 0.0
    total_f20 = 0.0
    inflow_cnt = 0
    outflow_cnt = 0

    # 预筛出近 20 日出现过单日份额变动 > 40% 的极少数候选 ETF，按需拉取历史收盘价以精确区分“真拆股/合并”与“真实大额申购”
    split_candidates: list[tuple[str, str]] = []
    for code, ex in all_codes:
        if code not in quotes or quotes[code]["close"] <= 0:
            continue
        src = sse_snap if ex == "SH" else szse_snap
        day_sh = [src.get(d, {}).get(code) for d in valid_days]
        for idx in range(1, len(valid_days)):
            ps, cs = day_sh[idx - 1], day_sh[idx]
            if ps and cs and ps > 0 and abs((cs - ps) / ps) > 0.40:
                split_candidates.append((code, ex))
                break

    candidate_ohlcv: dict[str, dict[str, dict[str, float]]] = {}
    if split_candidates:
        logger.info("[market_rank] 检测到 %d 只 ETF 近 20 日存在单日份额变动 >40%%，按需核验历史收盘价以区分拆股与真实大额申赎...", len(split_candidates))

        def _load_cand_hist(item: tuple[str, str]) -> tuple[str, dict[str, dict[str, float]]]:
            c, ex = item
            secid = f"{'1' if ex == 'SH' else '0'}.{c}"
            try:
                return c, fetch_etf_ohlcv(c, secid, valid_days[0], valid_days[-1])
            except Exception:  # noqa: BLE001
                return c, {}

        with ThreadPoolExecutor(max_workers=8) as pool:
            for c, hist in pool.map(_load_cand_hist, split_candidates):
                if hist:
                    candidate_ohlcv[c] = hist

    def _is_true_split_day(code: str, idx: int, share_ratio: float) -> bool:
        """
        只有当份额变动 >40% 且（当日或次日）收盘价反向变动 >20% 时才判定为基金拆分/合并；
        若价格未发生反向剧变，则属于真实机构大额申赎，不予清零。
        """
        hist = candidate_ohlcv.get(code)
        if hist:
            d_prev = valid_days[idx - 1]
            d_cur = valid_days[idx]
            c_prev = (hist.get(d_prev) or {}).get("close")
            c_cur = (hist.get(d_cur) or {}).get("close")
            if c_prev and c_cur and c_prev > 0:
                p_ratio = (c_cur - c_prev) / c_prev
                if share_ratio * p_ratio < 0 and abs(p_ratio) > 0.20:
                    return True
            # 兼容跨日拆股（T 日份额变、T+1 日价格变）
            if idx + 1 < len(valid_days):
                d_next = valid_days[idx + 1]
                c_next = (hist.get(d_next) or {}).get("close")
                if c_cur and c_next and c_cur > 0:
                    p_ratio_next = (c_next - c_cur) / c_cur
                    if share_ratio * p_ratio_next < 0 and abs(p_ratio_next) > 0.20:
                        return True
            return False
        # 若历史日线拉取失败，仅对接近整数倍折算的极端情形（如 1拆2/2合1）兜底过滤
        mult = 1.0 + share_ratio
        return any(abs(mult - k) < 0.06 for k in (0.2, 0.25, 0.333, 0.5, 2.0, 3.0, 4.0, 5.0))

    for code, ex in all_codes:
        q = quotes.get(code)
        if not q or q["close"] <= 0:
            continue
        close_p = q["close"]
        pct_chg = q["pct_chg"]
        etf_name = name_map.get(code) or q.get("name") or code
        cat = classify_etf_category(code, etf_name)

        src = sse_snap if ex == "SH" else szse_snap
        day_shares_list: list[float | None] = [src.get(d, {}).get(code) for d in valid_days]
        cur_shares = day_shares_list[-1]
        if not cur_shares or cur_shares <= 0:
            continue

        # 计算逐日净流入（精准区分拆股/合并与真实大额申购）
        hist_map = candidate_ohlcv.get(code)
        daily_flows: list[float] = []
        for idx in range(1, len(valid_days)):
            prev_s = day_shares_list[idx - 1]
            cur_s = day_shares_list[idx]
            if prev_s is None or cur_s is None or prev_s <= 0:
                daily_flows.append(0.0)
                continue
            ratio = (cur_s - prev_s) / prev_s
            if abs(ratio) > 0.40 and _is_true_split_day(code, idx, ratio):
                daily_flows.append(0.0)
            else:
                day_p = (hist_map.get(valid_days[idx]) or {}).get("close") if hist_map else None
                use_p = day_p if (day_p and day_p > 0) else close_p
                flow_yi = ((cur_s - prev_s) * use_p) / 10000.0
                daily_flows.append(round(flow_yi, 3))

        f1 = round(daily_flows[-1], 2) if daily_flows else 0.0
        f5 = round(sum(daily_flows[-5:]), 2) if daily_flows else 0.0
        f20 = round(sum(daily_flows[-20:]), 2) if daily_flows else 0.0
        aum = round((cur_shares * close_p) / 10000.0, 2)

        # 计算连续净流入/流出天数
        streak = 0
        for fv in reversed(daily_flows):
            if fv > 0.005:
                if streak < 0:
                    break
                streak += 1
            elif fv < -0.005:
                if streak > 0:
                    break
                streak -= 1
            else:
                break

        recent_10 = [round(v, 2) for v in daily_flows[-10:]]
        etf_rows.append({
            "c": code,
            "n": etf_name,
            "x": ex,
            "cat": cat,
            "p": round(close_p, 3),
            "chg": pct_chg,
            "sh": round(cur_shares, 1),
            "aum": aum,
            "f1": f1,
            "f5": f5,
            "f20": f20,
            "st": streak,
            "rf": recent_10,
        })

        total_f1 += f1
        total_f5 += f5
        total_f20 += f20
        if f1 > 0.005:
            inflow_cnt += 1
        elif f1 < -0.005:
            outflow_cnt += 1

        bucket = by_cat[cat]
        bucket["count"] += 1
        bucket["flow_1d"] += f1
        bucket["flow_5d"] += f5
        bucket["flow_20d"] += f20
        bucket["aum"] += aum

    if not etf_rows:
        logger.warning("[market_rank] 未能生成有效全市场 ETF 数据。")
        return False

    for b in by_cat.values():
        b["flow_1d"] = round(b["flow_1d"], 2)
        b["flow_5d"] = round(b["flow_5d"], 2)
        b["flow_20d"] = round(b["flow_20d"], 2)
        b["aum"] = round(b["aum"], 2)

    etf_rows.sort(key=lambda r: r["f1"], reverse=True)
    payload = {
        "meta": {
            "updated_at": datetime.now(BJT).isoformat(timespec="seconds"),
            "latest_date": latest_date,
            "total_etfs": len(etf_rows),
            "dates": valid_days[-10:],
        },
        "summary": {
            "total_flow_1d": round(total_f1, 2),
            "total_flow_5d": round(total_f5, 2),
            "total_flow_20d": round(total_f20, 2),
            "inflow_count": inflow_cnt,
            "outflow_count": outflow_cnt,
            "by_category": by_cat,
        },
        "etfs": etf_rows,
    }

    out_path = ROOT / "public/data/market_etf_rank.json"
    written = True
    if not dry_run:
        written = atomic_write_json(out_path, payload)
    logger.info(
        "[market_rank] 全市场 ETF 榜单%s！共 %d 只 ETF（最新 %s），当日合计 %+.2f 亿（流入 %d / 流出 %d）-> %s",
        "生成完成" if written else "数据无变化，跳过写入",
        len(etf_rows),
        latest_date,
        total_f1,
        inflow_cnt,
        outflow_cnt,
        out_path,
    )
    return True


def main() -> int:
    parser = argparse.ArgumentParser(description="全市场宽基ETF资金流向与筹码水位自动抓取脚本")
    parser.add_argument("--mode", choices=["incremental", "full"], default="incremental")
    parser.add_argument("--days", type=int, default=300)
    parser.add_argument("--start-date", type=str, default=None, help="full 模式下精确起始日期（YYYY-MM-DD，如 2012-01-01）")
    parser.add_argument("--basket", type=str, default=None)
    parser.add_argument("--all", action="store_true")
    parser.add_argument("--market-rank-only", action="store_true", help="仅生成全市场 1,100+ 只 ETF 每日申赎榜单 JSON")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--validate-only", action="store_true")
    parser.add_argument("--reprocess-local", action="store_true", help="对本地已有 JSON 执行跨日折算清洗并重算水位")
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

    if args.reprocess_local:
        anomaly_cfg = cfg.get("anomaly_protection", {})
        base_date_config = cfg.get("water_level", {}).get("base_date", "2023-10-23")
        for bid in target_ids:
            basket = baskets_cfg[bid]
            out_path = ROOT / basket["output_file"]
            payload = json.load(out_path.open("r", encoding="utf-8"))
            fixed = sanitize_cross_day_splits(payload["records"], anomaly_cfg)
            wl_summary, wl_series = build_water_level_payload(
                records=payload["records"],
                basket=basket,
                base_date_config=base_date_config,
                member_count_override=len(payload["records"][-1]["etfs"]),
            )
            payload["summary"] = wl_summary
            payload["water_level_series"] = wl_series
            validate_dataset(payload)
            atomic_write_json(out_path, payload)
            logger.info("[%s] 本地重算完成：平滑 %d 起跨日折算，水位 %.1f%%。", bid, fixed, wl_summary["current_water_level"])
        return 0

    if args.validate_only:
        for bid in target_ids:
            run_self_check(cfg, bid)
        logger.info("全部 %d 个篮子校验通过！", len(target_ids))
        return 0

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

    if args.market_rank_only:
        ok = update_market_etf_rank(cfg, catalog_cache, dry_run=args.dry_run)
        return 0 if ok else 1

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
                start_date_override=args.start_date or None,
            )
        except Exception as exc:  # noqa: BLE001
            any_failed = True
            logger.error("更新篮子 [%s] 失败：%s", bid, exc)

    # 当更新全部篮子时，顺带生成全市场 1,100+ 只 ETF 每日申赎榜单（复用已抓取的沪深全市场缓存）
    if not args.basket:
        try:
            update_market_etf_rank(cfg, catalog_cache, dry_run=args.dry_run)
        except Exception as exc:  # noqa: BLE001
            logger.warning("生成全市场 ETF 榜单失败（不影响 7 大宽基更新）：%s", exc)

    return 1 if any_failed else 0


if __name__ == "__main__":
    sys.exit(main())
