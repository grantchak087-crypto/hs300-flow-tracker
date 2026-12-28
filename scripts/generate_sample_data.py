#!/usr/bin/env python3
"""
为全部 7 个已启用宽基篮子（沪深300、上证50、中证500、中证1000、中证A500、科创50、创业板指）
生成覆盖 2023-10-09 至 2026-12-25（含 2023-10-23 底仓基准日与 2025-04 高位周期）的仿真测试数据，
同时输出标准化复权份额与筹码水位序列（water_level_series & summary）。

运行方式：
    python3 scripts/generate_sample_data.py
"""

from __future__ import annotations

import json
import math
import random
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from fetch_data import build_water_level_payload

ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = ROOT / "config" / "etf_basket.json"

CN_HOLIDAYS = {
    "2024-01-01", "2024-02-12", "2024-02-13", "2024-02-14", "2024-02-15", "2024-02-16",
    "2024-04-04", "2024-04-05", "2024-05-01", "2024-05-02", "2024-05-03",
    "2024-06-10", "2024-09-16", "2024-09-17",
    "2024-10-01", "2024-10-02", "2024-10-03", "2024-10-04", "2024-10-07",
    "2025-01-01", "2025-01-28", "2025-01-29", "2025-01-30", "2025-01-31", "2025-02-03", "2025-02-04",
    "2025-04-04", "2025-05-01", "2025-05-02", "2025-05-05",
    "2025-06-02", "2025-10-01", "2025-10-02", "2025-10-03", "2025-10-06", "2025-10-07",
    "2026-01-01", "2026-01-02",
    "2026-02-16", "2026-02-17", "2026-02-18", "2026-02-19", "2026-02-20",
    "2026-04-06", "2026-05-01", "2026-05-04", "2026-05-05",
    "2026-06-19", "2026-09-25",
    "2026-10-01", "2026-10-02", "2026-10-05", "2026-10-06", "2026-10-07",
}

BASKET_PROFILES: dict[str, dict[str, Any]] = {
    "hs300": {
        "seed": 20260300,
        "start_date": "2023-10-09",
        "init_index": 3660.0,
        "vol": 0.0108,
        "flow_scale": 1.0,
        "peak_mult": 3.45,
        "end_mult": 2.95,
        "split_day_offset": 560,
        "split_etf_code": "510310",
        "etfs": {
            "510300": {"shares": 3100000.0, "ratio": 1.018 / 1000.0, "weight": 0.42},
            "510310": {"shares": 3800000.0, "ratio": 0.512 / 1000.0, "weight": 0.25},
            "510330": {"shares": 1480000.0, "ratio": 1.035 / 1000.0, "weight": 0.18},
            "159919": {"shares": 1350000.0, "ratio": 1.028 / 1000.0, "weight": 0.15},
        },
    },
    "sz50": {
        "seed": 20260016,
        "start_date": "2023-10-09",
        "init_index": 2480.0,
        "vol": 0.0102,
        "flow_scale": 0.55,
        "peak_mult": 2.85,
        "end_mult": 2.38,
        "etfs": {
            "510050": {"shares": 2450000.0, "ratio": 1.015 / 1000.0, "weight": 0.78},
            "510100": {"shares": 680000.0, "ratio": 0.992 / 1000.0, "weight": 0.22},
        },
    },
    "zz500": {
        "seed": 20260905,
        "start_date": "2023-10-09",
        "init_index": 5620.0,
        "vol": 0.0135,
        "flow_scale": 0.46,
        "peak_mult": 2.65,
        "end_mult": 2.15,
        "etfs": {
            "510500": {"shares": 980000.0, "ratio": 1.012 / 1000.0, "weight": 0.72},
            "512500": {"shares": 390000.0, "ratio": 0.548 / 1000.0, "weight": 0.28},
        },
    },
    "zz1000": {
        "seed": 20260852,
        "start_date": "2023-10-09",
        "init_index": 6050.0,
        "vol": 0.0155,
        "flow_scale": 0.42,
        "peak_mult": 3.20,
        "end_mult": 2.52,
        "etfs": {
            "512100": {"shares": 780000.0, "ratio": 0.415 / 1000.0, "weight": 0.48},
            "159845": {"shares": 520000.0, "ratio": 0.412 / 1000.0, "weight": 0.30},
            "560010": {"shares": 380000.0, "ratio": 0.410 / 1000.0, "weight": 0.22},
        },
    },
    "a500": {
        "seed": 20260510,
        "start_date": "2024-10-15",
        "init_index": 4480.0,
        "vol": 0.0118,
        "flow_scale": 0.70,
        "peak_mult": 2.40,
        "end_mult": 2.12,
        "etfs": {
            "512050": {"shares": 1150000.0, "ratio": 0.218 / 1000.0, "weight": 0.34},
            "159338": {"shares": 1220000.0, "ratio": 0.215 / 1000.0, "weight": 0.30},
            "560510": {"shares": 680000.0, "ratio": 0.217 / 1000.0, "weight": 0.19},
            "159339": {"shares": 610000.0, "ratio": 0.216 / 1000.0, "weight": 0.17},
        },
    },
    "kc50": {
        "seed": 20260688,
        "start_date": "2023-10-09",
        "init_index": 890.0,
        "vol": 0.0182,
        "flow_scale": 0.48,
        "peak_mult": 2.35,
        "end_mult": 1.88,
        "etfs": {
            "588000": {"shares": 4900000.0, "ratio": 1.025 / 1000.0, "weight": 0.52},
            "588080": {"shares": 2800000.0, "ratio": 1.012 / 1000.0, "weight": 0.28},
            "588050": {"shares": 850000.0, "ratio": 0.995 / 1000.0, "weight": 0.11},
            "588090": {"shares": 650000.0, "ratio": 1.008 / 1000.0, "weight": 0.09},
        },
    },
    "cyb": {
        "seed": 20263990,
        "start_date": "2023-10-09",
        "init_index": 1980.0,
        "vol": 0.0165,
        "flow_scale": 0.54,
        "peak_mult": 2.55,
        "end_mult": 2.02,
        "etfs": {
            "159915": {"shares": 2250000.0, "ratio": 0.988 / 1000.0, "weight": 0.50},
            "159949": {"shares": 1450000.0, "ratio": 0.492 / 1000.0, "weight": 0.27},
            "159952": {"shares": 520000.0, "ratio": 0.655 / 1000.0, "weight": 0.13},
            "159977": {"shares": 390000.0, "ratio": 0.845 / 1000.0, "weight": 0.10},
        },
    },
}


def generate_trading_dates(start_str: str, end_str: str) -> list[str]:
    cur = date.fromisoformat(start_str)
    end = date.fromisoformat(end_str)
    dates: list[str] = []
    while cur <= end:
        ds = cur.isoformat()
        if cur.weekday() < 5 and ds not in CN_HOLIDAYS:
            dates.append(ds)
        cur += timedelta(days=1)
    return dates


def target_multiplier(progress: float, peak_mult: float, end_mult: float) -> float:
    """构造贴近 A 股国家队增持节奏的份额倍数曲线（2024 阶梯增持 -> 2025-04 见顶 -> 2026 高位震荡回落）。"""
    peak_p = 0.50  # 约 2025-04 附近触及历史最高水位
    if progress <= peak_p:
        t = progress / peak_p
        # S 型加速上升，模拟两轮集中救市增持
        wave = 0.08 * math.sin(t * math.pi * 4.0)
        return 1.0 + (peak_mult - 1.0) * (t ** 0.85) + wave
    t = (progress - peak_p) / (1.0 - peak_p)
    wave = 0.06 * math.sin(t * math.pi * 3.0)
    return peak_mult - (peak_mult - end_mult) * (t ** 1.1) + wave


def generate_for_basket(
    basket: dict[str, Any],
    base_date_config: str,
) -> None:
    bid = basket["id"]
    profile = BASKET_PROFILES[bid]
    rng = random.Random(profile["seed"])
    etf_defs = basket["etfs"]
    output_path = ROOT / basket["output_file"]

    dates = generate_trading_dates(profile["start_date"], "2026-12-25")
    n_days = len(dates)

    index_close = float(profile["init_index"])
    vol = float(profile["vol"])
    flow_scale = float(profile["flow_scale"])
    peak_mult = float(profile["peak_mult"])
    end_mult = float(profile["end_mult"])
    split_day_offset = profile.get("split_day_offset")
    split_etf_code = profile.get("split_etf_code")

    etf_state = {}
    defined_etfs = profile["etfs"]
    # 为配置中的全部 ETF 分配贴近真实市占率（头部集中 + 中小尾部分布）的初始份额与权重
    raw_weights: dict[str, float] = {}
    for rank, etf in enumerate(etf_defs):
        code = etf["code"]
        if code in defined_etfs:
            raw_weights[code] = float(defined_etfs[code]["weight"])
        else:
            raw_weights[code] = max(0.008, 0.045 / (1.0 + 0.35 * rank))
    total_w = sum(raw_weights.values()) or 1.0

    default_ratio = next(iter(defined_etfs.values()))["ratio"]
    default_base_shares = next(iter(defined_etfs.values()))["shares"]

    for rank, etf in enumerate(etf_defs):
        code = etf["code"]
        norm_w = raw_weights[code] / total_w
        if code in defined_etfs:
            st = defined_etfs[code]
            init_shares = float(st["shares"])
            ratio = float(st["ratio"])
        else:
            init_shares = round(default_base_shares * max(0.02, norm_w * 2.2), 2)
            ratio = default_ratio * rng.uniform(0.85, 1.15)
        etf_state[code] = {
            "init_shares": init_shares,
            "shares": init_shares,
            "ratio": ratio,
            "weight": norm_w,
            "split_factor": 1.0,
        }

    records = []
    for i, d in enumerate(dates):
        progress = i / max(1, n_days - 1)
        regime_drift = 0.00045 * math.sin(i / 35.0 + profile["seed"] % 7) + 0.00025
        shock = rng.gauss(0, vol)
        is_dip_rescue = (i % 95 in (28, 29)) or (i == n_days - 6)
        if is_dip_rescue:
            shock = rng.uniform(-vol * 2.2, -vol * 1.1)

        pct_chg = regime_drift + shock
        prev_close = index_close
        open_p = prev_close * (1.0 + rng.gauss(0, vol * 0.35))
        close_p = prev_close * (1.0 + pct_chg)
        high_p = max(open_p, close_p) * (1.0 + abs(rng.gauss(0, vol * 0.45)))
        low_p = min(open_p, close_p) * (1.0 - abs(rng.gauss(0, vol * 0.45)))
        volume = int(rng.uniform(0.9e8, 2.2e8) * (1.45 if is_dip_rescue else 1.0))
        index_close = close_p

        mult = target_multiplier(progress, peak_mult, end_mult)
        etf_rows = []
        total_net_flow = 0.0
        has_anomaly = False

        for etf in etf_defs:
            code = etf["code"]
            st = etf_state[code]
            prev_shares = st["shares"]

            if split_day_offset is not None and i == split_day_offset and code == split_etf_code:
                st["ratio"] *= 0.5
                st["split_factor"] *= 2.0
                etf_close = round(close_p * st["ratio"] * (1.0 + rng.gauss(0, 0.0006)), 3)
                new_shares = round(prev_shares * 2.0012, 2)
                raw_share_change = round(new_shares - prev_shares, 2)
                st["shares"] = new_shares
                smoothed_flow = round(rng.uniform(0.6, 1.8), 4)
                has_anomaly = True
                std_shares_etf = round(
                    (new_shares * etf_close / 10000.0) / (close_p / 1000.0), 4
                )
                etf_rows.append({
                    "code": code,
                    "name": etf["name"],
                    "short_name": etf["short_name"],
                    "close": etf_close,
                    "shares": new_shares,
                    "share_change": raw_share_change,
                    "net_flow": smoothed_flow,
                    "standardized_shares": std_shares_etf,
                    "anomaly": True,
                    "anomaly_reason": "单日份额+100.1%且价格反向折算-50.0%（基金拆分），已按总规模平滑剔除假天量",
                })
                total_net_flow += smoothed_flow
                continue

            etf_close = round(close_p * st["ratio"] * (1.0 + rng.gauss(0, 0.0006)), 3)
            target_shares = st["init_shares"] * st["split_factor"] * mult
            # 平滑向目标水位靠拢 + 护盘日脉冲
            drift_change = (target_shares - prev_shares) * 0.14
            pulse = (
                rng.uniform(18.0, 55.0) * flow_scale * st["weight"] * 10000.0 / etf_close
                if is_dip_rescue
                else rng.gauss(0, 4.2 * flow_scale * st["weight"] * 10000.0 / etf_close)
            )
            share_change = 0.0 if i == 0 else round(drift_change + pulse, 2)
            new_shares = round(max(50000.0, prev_shares + share_change), 2)
            actual_share_change = round(new_shares - prev_shares, 2)
            net_flow = round(actual_share_change * etf_close / 10000.0, 4)
            st["shares"] = new_shares
            total_net_flow += net_flow
            std_shares_etf = round(
                (new_shares * etf_close / 10000.0) / (close_p / 1000.0), 4
            )

            etf_rows.append({
                "code": code,
                "name": etf["name"],
                "short_name": etf["short_name"],
                "close": etf_close,
                "shares": new_shares,
                "share_change": actual_share_change,
                "net_flow": net_flow,
                "standardized_shares": std_shares_etf,
                "anomaly": False,
                "anomaly_reason": None,
            })

        records.append({
            "date": d,
            "index": {
                "open": round(open_p, 2),
                "high": round(high_p, 2),
                "low": round(low_p, 2),
                "close": round(close_p, 2),
                "pct_chg": round(pct_chg * 100.0, 2),
                "volume": volume,
            },
            "total_net_flow": round(total_net_flow, 4),
            "has_anomaly": has_anomaly,
            "etfs": etf_rows,
        })

    wl_summary, wl_series = build_water_level_payload(
        records=records,
        basket=basket,
        base_date_config=base_date_config,
    )

    payload = {
        "meta": {
            "basket_id": basket["id"],
            "basket_name": basket["name"],
            "index_code": basket["index_code"],
            "index_name": basket["index_name"],
            "updated_at": f"{dates[-1]}T21:05:00+08:00",
            "latest_date": dates[-1],
            "is_sample_data": True,
            "trading_days": len(records),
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
        "records": records,
    }

    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, separators=(",", ":"))
    print(
        f"[{bid}] Generated {len(records)} days ({dates[0]}~{dates[-1]}) -> {output_path.name} "
        f"| 水位 {wl_summary['current_water_level']:.1f}% (最高 {wl_summary['max_shares']:.2f}亿 @ {wl_summary['max_date']})"
    )


def main() -> None:
    with CONFIG_PATH.open("r", encoding="utf-8") as f:
        cfg = json.load(f)

    base_date_config = cfg.get("water_level", {}).get("base_date", "2023-10-23")
    for bid, basket in cfg["baskets"].items():
        if basket.get("enabled") and bid in BASKET_PROFILES:
            generate_for_basket(basket, base_date_config)


if __name__ == "__main__":
    main()
