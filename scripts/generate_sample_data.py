#!/usr/bin/env python3
"""
为所有已启用篮子（沪深300、科创50、创业板、中证A500）生成 300 个交易日的仿真测试数据。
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

ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = ROOT / "config" / "etf_basket.json"

CN_HOLIDAYS = {
    "2025-10-01", "2025-10-02", "2025-10-03", "2025-10-06", "2025-10-07",
    "2026-01-01", "2026-01-02",
    "2026-02-16", "2026-02-17", "2026-02-18", "2026-02-19", "2026-02-20",
    "2026-04-06",
    "2026-05-01", "2026-05-04", "2026-05-05",
    "2026-06-19",
    "2026-09-25",
    "2026-10-01", "2026-10-02", "2026-10-05", "2026-10-06", "2026-10-07",
}

BASKET_PROFILES: dict[str, dict[str, Any]] = {
    "hs300": {
        "seed": 20260300,
        "init_index": 3720.0,
        "vol": 0.0108,
        "flow_scale": 1.0,
        "split_day_idx": 185,
        "split_etf_code": "510310",
        "etfs": {
            "510300": {"shares": 8450000.0, "ratio": 1.018 / 1000.0, "weight": 0.42},
            "510310": {"shares": 10200000.0, "ratio": 0.512 / 1000.0, "weight": 0.25},
            "510330": {"shares": 4100000.0, "ratio": 1.035 / 1000.0, "weight": 0.18},
            "159919": {"shares": 3850000.0, "ratio": 1.028 / 1000.0, "weight": 0.15},
        },
    },
    "kc50": {
        "seed": 20260688,
        "init_index": 985.0,
        "vol": 0.0185,
        "flow_scale": 0.48,
        "split_day_idx": None,
        "split_etf_code": None,
        "etfs": {
            "588000": {"shares": 8600000.0, "ratio": 1.025 / 1000.0, "weight": 0.52},
            "588080": {"shares": 5200000.0, "ratio": 1.012 / 1000.0, "weight": 0.28},
            "588050": {"shares": 1450000.0, "ratio": 0.995 / 1000.0, "weight": 0.11},
            "588090": {"shares": 1100000.0, "ratio": 1.008 / 1000.0, "weight": 0.09},
        },
    },
    "cyb": {
        "seed": 20263990,
        "init_index": 2140.0,
        "vol": 0.0165,
        "flow_scale": 0.56,
        "split_day_idx": None,
        "split_etf_code": None,
        "etfs": {
            "159915": {"shares": 4250000.0, "ratio": 0.988 / 1000.0, "weight": 0.50},
            "159949": {"shares": 2850000.0, "ratio": 0.492 / 1000.0, "weight": 0.27},
            "159952": {"shares": 920000.0, "ratio": 0.655 / 1000.0, "weight": 0.13},
            "159977": {"shares": 680000.0, "ratio": 0.845 / 1000.0, "weight": 0.10},
        },
    },
    "a500": {
        "seed": 20260510,
        "init_index": 4560.0,
        "vol": 0.0118,
        "flow_scale": 0.72,
        "split_day_idx": None,
        "split_etf_code": None,
        "etfs": {
            "512050": {"shares": 2450000.0, "ratio": 0.218 / 1000.0, "weight": 0.34},
            "159338": {"shares": 2650000.0, "ratio": 0.215 / 1000.0, "weight": 0.30},
            "560510": {"shares": 1480000.0, "ratio": 0.217 / 1000.0, "weight": 0.19},
            "159339": {"shares": 1320000.0, "ratio": 0.216 / 1000.0, "weight": 0.17},
        },
    },
}


def generate_trading_dates(end_date: date, count: int) -> list[str]:
    dates: list[str] = []
    cur = end_date
    while len(dates) < count:
        ds = cur.isoformat()
        if cur.weekday() < 5 and ds not in CN_HOLIDAYS:
            dates.append(ds)
        cur -= timedelta(days=1)
    dates.reverse()
    return dates


def generate_for_basket(basket: dict[str, Any], dates: list[str]) -> None:
    bid = basket["id"]
    profile = BASKET_PROFILES[bid]
    rng = random.Random(profile["seed"])
    etf_defs = basket["etfs"]
    output_path = ROOT / basket["output_file"]

    index_close = float(profile["init_index"])
    vol = float(profile["vol"])
    flow_scale = float(profile["flow_scale"])
    split_day_idx = profile.get("split_day_idx")
    split_etf_code = profile.get("split_etf_code")

    etf_state = {k: dict(v) for k, v in profile["etfs"].items()}

    records = []
    for i, d in enumerate(dates):
        regime_drift = 0.0006 * math.sin(i / 26.0 + profile["seed"] % 7) + 0.00035
        shock = rng.gauss(0, vol)
        is_dip_rescue = i in (42, 43, 98, 145, 224, 225, 278, 294)
        if is_dip_rescue:
            shock = rng.uniform(-vol * 2.3, -vol * 1.15)

        pct_chg = regime_drift + shock
        prev_close = index_close
        open_p = prev_close * (1.0 + rng.gauss(0, vol * 0.35))
        close_p = prev_close * (1.0 + pct_chg)
        high_p = max(open_p, close_p) * (1.0 + abs(rng.gauss(0, vol * 0.45)))
        low_p = min(open_p, close_p) * (1.0 - abs(rng.gauss(0, vol * 0.45)))
        volume = int(rng.uniform(0.9e8, 2.2e8) * (1.45 if is_dip_rescue else 1.0))
        index_close = close_p

        if is_dip_rescue:
            basket_target_flow = rng.uniform(36.0, 108.0) * flow_scale
        elif pct_chg < -vol * 1.1:
            basket_target_flow = rng.uniform(10.0, 44.0) * flow_scale
        elif pct_chg > vol * 1.3:
            basket_target_flow = rng.uniform(-28.0, 8.0) * flow_scale
        else:
            basket_target_flow = rng.gauss(2.0, 10.5) * flow_scale

        etf_rows = []
        total_net_flow = 0.0
        has_anomaly = False

        for etf in etf_defs:
            code = etf["code"]
            st = etf_state[code]
            prev_shares = st["shares"]

            if split_day_idx is not None and i == split_day_idx and code == split_etf_code:
                st["ratio"] *= 0.5
                etf_close = round(close_p * st["ratio"] * (1.0 + rng.gauss(0, 0.0008)), 3)
                new_shares = round(prev_shares * 2.0012, 2)
                raw_share_change = round(new_shares - prev_shares, 2)
                st["shares"] = new_shares
                smoothed_flow = round(rng.uniform(0.6, 1.8), 4)
                has_anomaly = True
                etf_rows.append({
                    "code": code,
                    "name": etf["name"],
                    "short_name": etf["short_name"],
                    "close": etf_close,
                    "shares": new_shares,
                    "share_change": raw_share_change,
                    "net_flow": smoothed_flow,
                    "anomaly": True,
                    "anomaly_reason": "单日份额+100.1%且价格反向折算-50.0%（基金拆分），已按总规模平滑剔除假天量",
                })
                total_net_flow += smoothed_flow
                continue

            etf_close = round(close_p * st["ratio"] * (1.0 + rng.gauss(0, 0.0008)), 3)
            noise = rng.gauss(0, 2.8 * flow_scale * st["weight"])
            target_etf_flow = basket_target_flow * st["weight"] + noise
            share_change = 0.0 if i == 0 else round(target_etf_flow * 10000.0 / etf_close, 2)

            new_shares = round(max(80000.0, prev_shares + share_change), 2)
            actual_share_change = round(new_shares - prev_shares, 2)
            net_flow = round(actual_share_change * etf_close / 10000.0, 4)
            st["shares"] = new_shares
            total_net_flow += net_flow

            etf_rows.append({
                "code": code,
                "name": etf["name"],
                "short_name": etf["short_name"],
                "close": etf_close,
                "shares": new_shares,
                "share_change": actual_share_change,
                "net_flow": net_flow,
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
        "records": records,
    }

    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, separators=(",", ":"))
    print(f"[{bid}] Generated {len(records)} days -> {output_path.name} ({output_path.stat().st_size / 1024:.1f} KB)")


def main() -> None:
    with CONFIG_PATH.open("r", encoding="utf-8") as f:
        cfg = json.load(f)

    dates = generate_trading_dates(date(2026, 12, 25), 300)
    for bid, basket in cfg["baskets"].items():
        if basket.get("enabled") and bid in BASKET_PROFILES:
            generate_for_basket(basket, dates)


if __name__ == "__main__":
    main()
