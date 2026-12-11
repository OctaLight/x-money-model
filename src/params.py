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
import math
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
    # 元字段：source / provenance 是审计标注，不参与参数覆盖，不计入未知列
    meta_cols = {"source", "provenance", "confidence"}
    return sorted(
        col for col in overrides
        if col not in meta_cols and col not in OBSERVATION_MAP
    )


def apply_overrides(params: dict, overrides: dict, strict: bool = False) -> tuple:
    """用观测值覆盖基准参数。

    返回 (新参数副本, 覆盖日志)。空值（None / ""）不覆盖。
    strict=True 时用 _coerce_strict：非法布尔/非数值直接抛 ValueError（v1.2.1 阻断机制）。
    默认 False 保留宽松行为以兼容历史调用与测试。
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
        current = new_params[section][key].get("value")
        try:
            value = _coerce_strict(raw, current) if strict else _coerce(raw, current)
        except ValueError as exc:
            raise ValueError("参数 %s（CSV 列 %s）: %s" % (path, csv_col, exc))
        old = current
        if value == old:
            continue
        new_params[section][key]["value"] = value
        new_params[section][key]["overridden_from"] = old
        log.append(
            {"field": path, "old": old, "new": value, "source": overrides.get("source", "")}
        )
    return new_params, log


def _coerce(raw, current):
    """按当前值类型做安全转换（宽松版，保留兼容）。

    v1.1.3 行为：非法布尔静默转 False、无法解析的数字沿用原值。
    该行为对历史数据兼容，但会掩盖输入错误 —— 严格校验请用 _coerce_strict。
    """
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


# v1.2.0 修正代码问题3：字段合法取值域。用于严格校验，拒绝脏数据进入计算。
OBSERVATION_BOUNDS = {
    # 字段名: (下限, 上限, 说明)；None 表示不限
    "user_apy": (0.0, 1.0, "利率应在 0–100%"),
    "apy_tier1_rate": (0.0, 1.0, "利率应在 0–100%"),
    "apy_tier2_rate": (0.0, 1.0, "利率应在 0–100%"),
    "apy_base_rate": (0.0, 1.0, "利率应在 0–100%"),
    "funding_yield": (0.0, 1.0, "资金收益率应在 0–100%"),
    "cashback_nominal": (0.0, 1.0, "名义返现率应在 0–100%"),
    "cashback_effective": (0.0, 1.0, "生效返现率应在 0–100%"),
    "interchange_rate": (0.0, 1.0, "交换费率应在 0–100%"),
    "avg_balance": (0.0, None, "余额不得为负"),
    "annual_spend": (0.0, None, "年消费不得为负"),
    "avg_ticket": (0.0, None, "均笔消费不得为负"),
    "annual_txn_count": (0.0, None, "交易笔数不得为负"),
    "premium_annual_fee": (0.0, None, "订阅费不得为负"),
    "ops_cost_annual": (0.0, None, "运营成本不得为负"),
    "risk_cost_annual": (0.0, None, "风控成本不得为负"),
    "ltv_base_3y": (0.0, None, "LTV 不得为负"),
    "ltv_money_3y": (0.0, None, "LTV 不得为负"),
    "ltv_incremental_3y": (0.0, None, "增量 LTV 不得为负"),
    "ltv_horizon_years": (0.0, None, "LTV 年数不得为负"),
    "primary_account_ratio": (0.0, 1.0, "占比应在 0–100%"),
    "min_subsidy_roi": (0.0, None, "ROI 门槛不得为负"),
}

BOOL_FIELDS = ("is_qualified", "is_ny_resident")
_TRUE_TOKENS = {"1", "true", "yes", "y", "t"}
_FALSE_TOKENS = {"0", "false", "no", "n", "f"}


def is_valid_bool(raw) -> bool:
    """严格判断布尔输入是否合法（宽松版会把非法值静默转 False）。"""
    if isinstance(raw, bool):
        return True
    token = str(raw).strip().lower()
    return token in _TRUE_TOKENS or token in _FALSE_TOKENS


def _coerce_strict(raw, current):
    """严格版转换：非法输入抛出 ValueError，绝不静默降级。"""
    if isinstance(current, bool):
        if isinstance(raw, bool):
            return raw
        if not is_valid_bool(raw):
            raise ValueError("非法布尔值 %r（合法：true/false/1/0/yes/no）" % raw)
        return str(raw).strip().lower() in _TRUE_TOKENS
    if isinstance(current, (int, float)) and not isinstance(current, bool):
        try:
            num = float(str(raw).replace("%", "").replace("$", "").replace(",", "").strip())
        except (ValueError, TypeError):
            raise ValueError("无法解析的数值 %r" % raw)
        # P0-3：NaN/Infinity 能过 float()，但会污染后续所有比较与计算，必须拒绝。
        if not math.isfinite(num):
            raise ValueError("非有限数值 %r（NaN/Infinity 禁止）" % raw)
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
