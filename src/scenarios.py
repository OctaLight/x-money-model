"""情景与敏感性分析。

预置情景来自报告 v1.2 第 5.2 / 5.7.1 节；敏感性网格用于回答「哪个参数真正决定成败」。

WorkBuddy generated.
"""

from __future__ import annotations

import copy

from .engine import compute_arbitrage, compute_point

# 报告 v1.2 第 5.2 节四情景。★ = v1.2 基准
BUILTIN_SCENARIOS = {
    "A": {
        "label": "A（v1.1 原假设）",
        "overrides": {
            "funding.funding_yield": 0.05,
            "payments.interchange_rate": 0.005,
            "product.cashback_effective": 0.03,
        },
        "note": "Yield 5% 偏乐观，v1.2 已下修",
    },
    "B": {
        "label": "B（v1.2 基准）★",
        "overrides": {
            "funding.funding_yield": 0.04,
            "payments.interchange_rate": 0.005,
            "product.cashback_effective": 0.03,
        },
        "note": "Yield 锚定联邦基金利率上沿",
    },
    "C": {
        "label": "C（Durbin 豁免档）",
        "overrides": {
            "funding.funding_yield": 0.04,
            "payments.interchange_rate": 0.011,
            "product.cashback_effective": 0.03,
        },
        "note": "发行行资产 <$10B，Visa 0.80%+$0.15，均笔 $50",
    },
    "D": {
        "label": "D（返现压到 1%）",
        "overrides": {
            "funding.funding_yield": 0.04,
            "payments.interchange_rate": 0.011,
            "product.cashback_effective": 0.01,
        },
        "note": "3% 受 MCC 排除与上限约束后的生效费率",
    },
}


def run_scenarios(flat: dict, scenarios: dict = None) -> list:
    """跑预置情景，返回 [{key, label, note, result}]。"""
    scenarios = scenarios or BUILTIN_SCENARIOS
    out = []
    for key, spec in scenarios.items():
        q = dict(flat)
        q.update(spec["overrides"])
        out.append(
            {
                "key": key,
                "label": spec["label"],
                "note": spec.get("note", ""),
                "overrides": spec["overrides"],
                "result": compute_point(q),
            }
        )
    return out


def sensitivity_grid(
    flat: dict,
    yield_values=(0.035, 0.04, 0.045, 0.05),
    cashback_values=(0.03, 0.02, 0.01, 0.005),
    metric="break_even_balance",
) -> dict:
    """Yield × 返现率 的二维敏感性网格。

    metric 可选：break_even_balance / net_contribution / affordable_cashback_rate / subsidy_roi_full
    """
    rows = []
    for yld in yield_values:
        row = {"funding_yield": yld, "cells": []}
        for cb in cashback_values:
            q = dict(flat)
            q["funding.funding_yield"] = yld
            q["product.cashback_effective"] = cb
            res = compute_point(q)
            row["cells"].append({"cashback": cb, "result": res, "value": res[metric]})
        rows.append(row)
    return {"metric": metric, "yield_values": list(yield_values), "rows": rows}


def roi_by_yield(flat: dict, yield_values=(0.05, 0.045, 0.04, 0.035)) -> list:
    """Subsidy ROI 双口径随 Yield 的变化。"""
    out = []
    for yld in yield_values:
        q = dict(flat)
        q["funding.funding_yield"] = yld
        res = compute_point(q)
        out.append(
            {
                "funding_yield": yld,
                "net_spread": res["net_spread"],
                "roi_narrow": res["subsidy_roi_narrow"],
                "roi_full": res["subsidy_roi_full"],
                "optimal_subsidized_balance": res["optimal_subsidized_balance"],
                "net_contribution": res["net_contribution"],
            }
        )
    return out


def arbitrage_ladder(flat: dict, balances=(10000, 100000, 1000000), spend=0.0) -> list:
    """纯存款（套利）用户的余额阶梯。

    这类用户只吃 6% 利息、不做任何消费，因此没有 interchange 与返现，
    只剩订阅收入与净金融成本的对抗。
    """
    return [compute_arbitrage(flat, b, spend) for b in balances]


def time_series(flat: dict, observations: list) -> list:
    """把多个观测点串成时间序列，输出关键指标的演化。

    observations 为 ingest 读出的行列表（按 as_of 升序）。
    """
    from .params import apply_overrides

    out = []
    for obs in observations:
        _, _ = None, None
        q = dict(flat)
        for col, path in _OBS_MAP_ITEMS():
            raw = obs.get(col)
            if raw is None or raw == "":
                continue
            from .params import _coerce

            q[path] = _coerce(raw, q.get(path))
        res = compute_point(q)
        out.append({"as_of": obs.get("as_of"), "source": obs.get("source", ""), "result": res})
    return out


def _OBS_MAP_ITEMS():
    from .params import OBSERVATION_MAP

    return OBSERVATION_MAP.items()


def override_flat(flat: dict, overrides: dict) -> dict:
    """在扁平参数上直接覆盖（用于情景构造）。"""
    q = copy.deepcopy(flat)
    q.update(overrides)
    return q
