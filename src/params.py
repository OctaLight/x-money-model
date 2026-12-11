"""参数层：加载、扁平化、覆盖与校验。

设计要点
--------
1. 参数以「值 + 元信息」存储（source / status / confidence），保证任何输出都能追溯到来源与可信度。
2. 观测值（observations）优先于基准假设；覆盖时记录 override 日志，便于审计。
3. 校验只做「量纲与合理性」检查，不做业务判断 —— 业务判断交给 engine 的健康度自检。
"""

from __future__ import annotations

import copy
import json
import os

SECTIONS = (
    "product",
    "funding",
    "payments",
    "costs",
    "value",
    "behavior",
    "policy",
    "coverage",
)

# 覆盖率：观测 CSV 中的列名 -> 参数路径 "section.key"
OBSERVATION_MAP = {
    "user_apy": "product.user_apy",
    "apy_tier1_rate": "product.apy_tier1_rate",
    "apy_tier1_cap": "product.apy_tier1_cap",
    "apy_tier2_rate": "product.apy_tier2_rate",
    "apy_base_rate": "product.apy_base_rate",
    "premium_annual_fee": "product.premium_annual_fee",
    "cashback_nominal": "product.cashback_nominal",
    "cashback_effective": "product.cashback_effective",
    "ltv_horizon_years": "product.ltv_horizon_years",
    "funding_yield": "funding.funding_yield",
    "interchange_rate": "payments.interchange_rate",
    "avg_ticket": "payments.avg_ticket",
    "annual_txn_count": "payments.annual_txn_count",
    "ops_cost_annual": "costs.ops_cost_annual",
    "risk_cost_annual": "costs.risk_cost_annual",
    "eco_value_annual": "value.eco_value_annual",
    "ltv_base_3y": "value.ltv_base_3y",
    "ltv_money_3y": "value.ltv_money_3y",
    "ltv_incremental_3y": "value.ltv_incremental_3y",
    "avg_balance": "behavior.avg_balance",
    "annual_spend": "behavior.annual_spend",
    "primary_account_ratio": "behavior.primary_account_ratio",
    "is_qualified": "behavior.is_qualified",
    "is_ny_resident": "behavior.is_ny_resident",
    "min_subsidy_roi": "policy.min_subsidy_roi",
}

def load_params(path: str) -> dict:
    """读取基准参数配置。"""
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def flatten(params: dict) -> dict:
    """把分节参数压平成 {section.key: value}。"""
    flat = {}
    for section in SECTIONS:
        for key, spec in params.get(section, {}).items():
            flat["%s.%s" % (section, key)] = spec.get("value")
    return flat


def meta(params: dict) -> dict:
    """抽取每个参数的元信息（source / status / confidence / note）。"""
    out = {}
    for section in SECTIONS:
        for key, spec in params.get(section, {}).items():
            out["%s.%s" % (section, key)] = {
                "section": section,
                "key": key,
                "source": spec.get("source", ""),
                "status": spec.get("status", ""),
                "confidence": spec.get("confidence", ""),
                "note": spec.get("note", ""),
                "unit": spec.get("unit", ""),
            }
    return out


def unknown_override_columns(overrides: dict) -> list:
    """返回 overrides 中不在 OBSERVATION_MAP 的列名（按序）。

    用于告警：CSV 里出现文档承诺但代码无映射的列时，应明确提示而不是静默忽略。
    "source" 仅为审计字段（记录覆盖来源），不计入未知列。
    """
    return sorted(
        col for col in overrides
        if col != "source" and col not in OBSERVATION_MAP
    )


def apply_overrides(params: dict, overrides: dict) -> tuple:
    """用观测值覆盖基准参数。

    返回 (新参数副本, 覆盖日志)。空值（None / ""）不覆盖。
    """
    new_params = copy.deepcopy(params)
    log = []
    for csv_col, path in OBSERVATION_MAP.items():
        if csv_col not in overrides:
            continue
        raw = overrides[csv_col]
        if raw is None or (isinstance(raw, str) and raw.strip() == ""):
            continue
        section, key = path.split(".", 1)
        if section not in new_params or key not in new_params[section]:
            log.append({"field": path, "skipped": True, "reason": "未知参数"})
            continue
        value = _coerce(raw, new_params[section][key].get("value"))
        old = new_params[section][key].get("value")
        if value == old:
            continue
        new_params[section][key]["value"] = value
        new_params[section][key]["overridden_from"] = old
        log.append(
            {"field": path, "old": old, "new": value, "source": overrides.get("source", "")}
        )
    return new_params, log


def _coerce(raw, current):
    """按当前值类型做安全转换。"""
    if isinstance(current, bool):
        if isinstance(raw, bool):
            return raw
        return str(raw).strip().lower() in {"1", "true", "yes", "y"}
    if isinstance(current, (int, float)) and not isinstance(current, bool):
        try:
            num = float(str(raw).replace("%", "").replace("$", "").replace(",", "").strip())
        except ValueError:
            return current
        if "%" in str(raw):
            num = num / 100.0
        return int(num) if isinstance(current, int) else num
    return raw


def validate(flat: dict) -> list:
    """量纲与合理性校验。返回问题列表（空列表表示通过）。"""
    issues = []

    def need_positive_rate(name, allow_zero=False):
        v = flat.get(name)
        if v is None:
            issues.append("缺少参数 %s" % name)
            return
        if allow_zero:
            if v < 0:
                issues.append("%s 不能为负（当前 %s）" % (name, v))
        elif v <= 0:
            issues.append("%s 必须为正（当前 %s）" % (name, v))

    need_positive_rate("product.user_apy")
    need_positive_rate("funding.funding_yield", allow_zero=True)
    need_positive_rate("behavior.annual_spend", allow_zero=True)
    need_positive_rate("behavior.avg_balance", allow_zero=True)
    need_positive_rate("product.ltv_horizon_years")
    need_positive_rate("policy.min_subsidy_roi")

    apy = flat.get("product.user_apy")
    yld = flat.get("funding.funding_yield")
    if apy is not None and yld is not None and apy <= yld:
        issues.append(
            "净息差非正（APY %.4f <= Funding Yield %.4f）：金融补贴模型退化为负成本，"
            "Break-even Balance 与 Optimal Subsidized Balance 均无意义" % (apy, yld)
        )

    horizon = flat.get("product.ltv_horizon_years")
    if horizon is not None and horizon <= 0:
        issues.append("ltv_horizon_years 必须为正")

    base = flat.get("value.ltv_base_3y")
    money = flat.get("value.ltv_money_3y")
    incr = flat.get("value.ltv_incremental_3y")
    if None not in (base, money, incr) and abs((money - base) - incr) > 1e-6:
        issues.append(
            "LTV 不自洽：ltv_money_3y - ltv_base_3y = %.2f，但 ltv_incremental_3y = %.2f"
            % (money - base, incr)
        )
    return issues


def default_config_path(root: str) -> str:
    return os.path.join(root, "config", "baseline_params.json")
