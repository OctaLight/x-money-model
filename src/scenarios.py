"""情景与敏感性分析。

预置情景来自报告 v1.2 第 5.2 / 5.7.1 节；敏感性网格用于回答「哪个参数真正决定成败」。
"""

from __future__ import annotations

import copy

from .engine import compute_arbitrage, compute_point
from .params import OBSERVATION_MAP, _coerce, _coerce_strict

# 报告 v1.2 第 5.2 节四情景（保留兼容）。★ = 历史基准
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

# v1.1.0 新增：合格 vs 非合格（2026-12 规则）
# v1.2.0 修正代码问题2：四象限显式化，每个情景的名/描述/overrides 三者一致。
#   资格(qualified) × 订阅(subscription) = 四种用户，缺一不可：
#     Q        合格 + 订阅      (6% 分层, $360 订阅)
#     DD_FREE_6 合格 + 免订阅   (6% 分层, $0, 靠 qualifying DD)
#     NQ       非合格 + 订阅    (4% 基础, $360 订阅)  <- v1.1.3 此处名实不符，已修正
#     NQ_LOW_SUB 非合格 + 免订阅 (4% 基础, $0)
QUALIFICATION_SCENARIOS = {
    "Q": {
        "label": "Q（合格 + 订阅 · 6% 分层）★",
        "overrides": {
            "behavior.is_qualified": True,
            "behavior.is_ny_resident": False,
            "product.premium_annual_fee": 360,
            "product.cashback_effective": 0.02,
        },
        "note": "象限①：付订阅或达标 DD 拿 6%，且付 $360 订阅费；前 $150k @6% 超出 @4%",
    },
    "DD_FREE_6": {
        "label": "DD-免订阅（合格 + 免订阅 · 6%）",
        "overrides": {
            "behavior.is_qualified": True,
            "behavior.is_ny_resident": False,
            "product.premium_annual_fee": 0,
            "product.cashback_effective": 0.02,
        },
        "note": "象限②：靠 $1k+ qualifying DD 拿 6% 但不付订阅 → 最伤路径，平台少 $360 收入、成本照付",
    },
    "NQ": {
        "label": "NQ（非合格 + 订阅 · 4% 基础）",
        "overrides": {
            "behavior.is_qualified": False,
            "behavior.is_ny_resident": False,
            "product.premium_annual_fee": 360,
            "product.cashback_effective": 0.02,
        },
        "note": "象限③：无合格入账 → 整笔余额 4%，但仍付 $360 订阅费（v1.1.3 曾误标为『无订阅』）",
    },
    "NQ_LOW_SUB": {
        "label": "NQ-免订阅（非合格 + 免订阅 · 4%）",
        "overrides": {
            "behavior.is_qualified": False,
            "behavior.is_ny_resident": False,
            "product.premium_annual_fee": 0,
            "product.cashback_effective": 0.015,
        },
        "note": "象限④：既无合格入账也无订阅 → 4% 基础、$0 年费、更低有效返现 1.5%",
    },
}

# v1.1.0 新增：地理 / NY 零利率
GEO_SCENARIOS = {
    "US_QUAL": {
        "label": "US-合格（非 NY）★",
        "overrides": {
            "behavior.is_qualified": True,
            "behavior.is_ny_resident": False,
        },
        "note": "默认基准：合格 + 可享受分层 APY",
    },
    "NY": {
        "label": "NY（零利率）",
        "overrides": {
            "behavior.is_qualified": True,   # 即使合格也强制 0%
            "behavior.is_ny_resident": True,
            "coverage.ny_zero_apy": True,
        },
        "note": "官方条款：NY 居民 Stored Value Account 不产生利息。NFC 变为负利差（公司赚息差）。",
    },
    "NY_NQ": {
        "label": "NY-非合格",
        "overrides": {
            "behavior.is_qualified": False,
            "behavior.is_ny_resident": True,
            "coverage.ny_zero_apy": True,
            "product.premium_annual_fee": 0,
        },
        "note": "NY + 非订阅的极端低成本/零补贴用户",
    },
}

# 返现与订阅敏感性（可快速切换假设）
SENSITIVITY_SCENARIOS = {
    "CB_HIGH": {
        "label": "CB-高（有效返现 3%）",
        "overrides": {"product.cashback_effective": 0.03},
        "note": "名义上限情景，偏乐观",
    },
    "CB_BASE": {
        "label": "CB-基准（有效返现 2%）★",
        "overrides": {"product.cashback_effective": 0.02},
        "note": "v1.1 默认",
    },
    "CB_LOW": {
        "label": "CB-低（有效返现 1%）",
        "overrides": {"product.cashback_effective": 0.01},
        "note": "强约束 / 高 MCC 排除情景",
    },
    "SUB_395": {
        "label": "Sub-$395（旧 Premium+）",
        "overrides": {"product.premium_annual_fee": 395},
        "note": "v1.0 校准值对照",
    },
    "SUB_360": {
        "label": "Sub-$360（当前基准）★",
        "overrides": {"product.premium_annual_fee": 360},
        "note": "v1.1 默认",
    },
    "SUB_0": {
        "label": "Sub-$0（无订阅收入）",
        "overrides": {"product.premium_annual_fee": 0},
        "note": "纯 Money 用户 / 非订阅路径",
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




def run_qualification_scenarios(flat: dict) -> list:
    """合格 vs 非合格独立情景。"""
    return run_scenarios(flat, QUALIFICATION_SCENARIOS)


def run_geo_scenarios(flat: dict) -> list:
    """地理 / NY 零利率情景。"""
    return run_scenarios(flat, GEO_SCENARIOS)


def run_sensitivity_scenarios(flat: dict) -> list:
    """返现与订阅假设快速切换。"""
    return run_scenarios(flat, SENSITIVITY_SCENARIOS)


def dd_free_breakdown(flat: dict) -> dict:
    """DD 免订阅 vs 订阅基准的差额归因 —— 量化「最伤路径」。

    两条路径唯一差异是订阅费（$360 → $0），资格同为合格（6%）、
    返现同为 2%、成本完全相同。因此净贡献差额应精确等于 −订阅费。
    返回订阅基准、免订阅路径的结果，以及逐项差额，便于定位亏损来源。
    """
    sub = dict(flat)
    sub.update({
        "behavior.is_qualified": True,
        "behavior.is_ny_resident": False,
        "product.cashback_effective": 0.02,
    })
    free = dict(sub)
    free["product.premium_annual_fee"] = 0

    a = compute_point(sub)
    b = compute_point(free)
    keys = (
        "subscription", "net_financial_cost", "interchange_revenue",
        "cashback_cost", "ops_cost", "risk_cost", "eco_value",
        "net_contribution",
    )
    delta = {k: b[k] - a[k] for k in keys}
    return {
        "baseline": a,
        "dd_free": b,
        "delta": delta,
        "subscription_lost": sub["product.premium_annual_fee"],
        "net_gap": delta["net_contribution"],
    }


def run_all_extended(flat: dict) -> dict:
    """一次跑完历史四情景 + 资格 + 地理 + 敏感性。"""
    return {
        "builtin": run_scenarios(flat, BUILTIN_SCENARIOS),
        "qualification": run_qualification_scenarios(flat),
        "geo": run_geo_scenarios(flat),
        "sensitivity": run_sensitivity_scenarios(flat),
    }


def time_series(flat: dict, observations: list, strict: bool = False) -> list:
    """把多个观测点串成时间序列，输出关键指标的演化。

    每个观测点独立覆盖基线 flat（互不累积），observations 为 ingest
    读出的行列表（按 as_of 升序）。返回 [{as_of, source, result}]。

    v1.2.1：strict=True 时用 _coerce_strict，非法布尔/数值直接抛 ValueError，
    不再静默转成 False 或沿用旧值。默认 False 保留历史兼容。
    """
    coerce = _coerce_strict if strict else _coerce
    out = []
    for obs in observations:
        q = dict(flat)
        for col, path in OBSERVATION_MAP.items():
            raw = obs.get(col)
            if raw is None or raw == "":
                continue
            q[path] = coerce(raw, q.get(path))
        res = compute_point(q)
        out.append({"as_of": obs.get("as_of"), "source": obs.get("source", ""), "result": res})
    return out


def override_flat(flat: dict, overrides: dict) -> dict:
    """在扁平参数上直接覆盖（用于情景构造）。"""
    q = copy.deepcopy(flat)
    q.update(overrides)
    return q
