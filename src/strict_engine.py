"""严格口径计算引擎（v1.2.0 审查修正）。

与 engine.py 的关系
------------------
- engine.py  = report 口径，完全冻结，用于复现报告 v1.2 及历史断言。
- 本模块      = strict 口径，承载 2026-12-11 审查的 9 项修正，二者互不覆盖。

9 项修正的落点
--------------
问题1 NFC 资产负债表模型  -> nfc_breakdown()：拆分利息支出/可投资比例/资产收益/银行分成/流动性/准备金/期限错配/存款保险
问题2 IC 分层             -> ic_breakdown()：比例费+固定费+退款+拒付+合作方分成，Durbin 双口径
问题3 CB 分项             -> cb_breakdown()：合格消费比例×名义费率×领取率×类别系数，含年度上限
问题4 订阅增量归因        -> subscription_attribution()：总订阅 vs X Money 增量订阅
问题5 eco 三口径          -> value_breakdown()：直接现金 / 间接生态 / 综合战略
代码1 Optimal 期间        -> optimal_subsidized_balance_strict()：分母补 N 年
代码2 NQ 情景             -> 见 scenarios.py（四象限显式化）
代码3 观测校验            -> 见 ingest.py + params._coerce_strict
代码4 数据边界            -> 见 observations_template.csv 的 provenance 列 + data/PROVENANCE.md

所有 strict 参数均为 assumed 示意值；本模块输出是「结构化保守建模的演示」，
不是 X Money 实际经营数据。填入真实数据前只能作敏感性对照。
"""
from __future__ import annotations

import json
import os

from . import engine as E

SIGN_FLIP_EPS = 1e-9
DEFAULT_STRICT_PATH = os.path.join("config", "strict_params.json")


def load_strict(root: str) -> dict:
    """加载严格口径参数集。"""
    with open(os.path.join(root, DEFAULT_STRICT_PATH), "r", encoding="utf-8") as fh:
        return json.load(fh)


def flatten_strict(params: dict) -> dict:
    """把 strict 参数压平成 {section.key: value}。"""
    out = {}
    for section, spec in params.items():
        if section == "meta" or not isinstance(spec, dict):
            continue
        for key, item in spec.items():
            if isinstance(item, dict) and "value" in item:
                out["%s.%s" % (section, key)] = item["value"]
    return out


def _g(flat: dict, strict: dict, path: str, default=None):
    """先查 report flat，再查 strict flat（strict 优先覆盖同名路径）。"""
    if path in strict:
        return strict[path]
    return flat.get(path, default)


def nfc_breakdown(balance: float, apy: float, flat: dict, strict: dict) -> dict:
    """修正问题1：把两利率相减拆成完整资产负债表口径。

    report: NFC = balance × (apy − funding_yield)
    strict: NFC = 客户利息支出 − 可投资资金净收益 + 银行分成 + 流动性/准备金/错配/保险成本
    """
    interest_paid = balance * apy                                  # 1. 客户存款利息支出
    investable_ratio = strict["funding_balance_sheet.investable_ratio"]
    asset_yield = strict["funding_balance_sheet.asset_yield"]
    investable = balance * investable_ratio                        # 2. 可投资资金
    asset_return = investable * asset_yield                        # 3. 资产端实际收益
    bank_share = asset_return * strict["funding_balance_sheet.bank_revenue_share"]  # 4. 银行分成
    liquidity = balance * strict["funding_balance_sheet.liquidity_cost_bps"]        # 5. 流动性/准备金
    mismatch = balance * strict["funding_balance_sheet.maturity_mismatch_bps"]      # 6. 期限错配
    insurance = balance * strict["funding_balance_sheet.deposit_insurance_bps"]     # 7. 存款保险
    net_asset_return = asset_return - bank_share
    nfc = interest_paid - net_asset_return + liquidity + mismatch + insurance
    nfc_report = balance * (apy - flat["funding.funding_yield"])
    return {
        "interest_paid": interest_paid,
        "investable_ratio": investable_ratio,
        "investable_balance": investable,
        "asset_yield": asset_yield,
        "asset_return": asset_return,
        "bank_share": bank_share,
        "net_asset_return": net_asset_return,
        "liquidity_cost": liquidity,
        "maturity_mismatch_cost": mismatch,
        "deposit_insurance_cost": insurance,
        "ancillary_total": liquidity + mismatch + insurance,
        "nfc_strict": nfc,
        "nfc_report": nfc_report,
        "delta": nfc - nfc_report,
    }


def ic_breakdown(spend: float, flat: dict, strict: dict) -> dict:
    """修正问题2：Interchange 从单一费率拆成受限/豁免双口径到账收入。

    report: IC = spend × interchange_rate
    strict: IC = spend × 比例费率 + 笔数 × 固定费 − 退款 − 拒付 − 合作方分成
    """
    regulated_rate = strict["interchange.regulated_rate"]
    exempt_rate = strict["interchange.exempt_rate"]
    fixed_fee = strict["interchange.fixed_fee_per_txn"]
    refund_rate = strict["interchange.refund_rate"]
    chargeback_rate = strict["interchange.chargeback_rate"]
    partner_share = strict["interchange.partner_share"]
    exempt = bool(strict["interchange.durbin_exempt"])

    rate_used = exempt_rate if exempt else regulated_rate
    rate_other = regulated_rate if exempt else exempt_rate
    txn_count = flat.get("payments.annual_txn_count") or 0
    if not txn_count:
        avg_ticket = flat.get("payments.avg_ticket") or 1
        txn_count = spend / avg_ticket

    def calc(rate):
        gross_pct = spend * rate
        gross_fixed = txn_count * fixed_fee
        gross = gross_pct + gross_fixed
        refund = gross * refund_rate
        chargeback = gross * chargeback_rate
        after_loss = gross - refund - chargeback
        share = after_loss * partner_share
        net = after_loss - share
        return {
            "rate": rate,
            "gross_pct": gross_pct,
            "gross_fixed": gross_fixed,
            "gross": gross,
            "refund": refund,
            "chargeback": chargeback,
            "after_loss": after_loss,
            "partner_share_amount": share,
            "net": net,
        }

    used = calc(rate_used)
    other = calc(rate_other)
    ic_report = spend * flat["payments.interchange_rate"]
    return {
        "durbin_exempt": exempt,
        "txn_count": txn_count,
        "fixed_fee_per_txn": fixed_fee,
        "refund_rate": refund_rate,
        "chargeback_rate": chargeback_rate,
        "partner_share": partner_share,
        "used": used,
        "other_regime": other,
        "ic_strict": used["net"],
        "ic_report": ic_report,
        "delta": used["net"] - ic_report,
    }


def cb_breakdown(spend: float, flat: dict, strict: dict) -> dict:
    """修正问题3：返现成本从黑箱 effective 率拆成可审计分项。

    report: CB = spend × cashback_effective
    strict: CB = min(spend × eligible × nominal × claim × category_cap, annual_cap)
    """
    eligible = strict["cashback.eligible_ratio"]
    nominal = flat["product.cashback_nominal"]
    claim = strict["cashback.claim_rate"]
    cat_mult = strict["cashback.category_multiplier"]
    cap = strict["cashback.annual_cap"]

    eligible_spend = spend * eligible
    theoretical = eligible_spend * nominal * cat_mult
    accrued = theoretical * claim
    cb = min(accrued, cap)
    effective = (cb / spend) if spend > 0 else 0.0
    cb_report = spend * flat["product.cashback_effective"]
    return {
        "eligible_ratio": eligible,
        "eligible_spend": eligible_spend,
        "nominal_rate": nominal,
        "category_multiplier": cat_mult,
        "theoretical": theoretical,
        "claim_rate": claim,
        "accrued": accrued,
        "annual_cap": cap,
        "capped": accrued > cap,
        "cashback_strict": cb,
        "effective_rate_strict": effective,
        "cashback_report": cb_report,
        "effective_rate_report": flat["product.cashback_effective"],
        "delta": cb - cb_report,
    }


def subscription_attribution(flat: dict, strict: dict) -> dict:
    """修正问题4：总订阅收入 vs X Money 带来的增量订阅收入。"""
    total = flat["product.premium_annual_fee"]
    ratio = strict["attribution.incremental_subscription_ratio"]
    incremental = total * ratio
    return {
        "total_subscription": total,
        "incremental_ratio": ratio,
        "incremental_subscription": incremental,
        "non_incremental_subscription": total - incremental,
        "note": "总订阅中仅增量部分可归因于 X Money；其余来自社交平台本身需求",
    }


def value_breakdown(direct_cash: float, flat: dict, strict: dict) -> dict:
    """修正问题5：直接现金 / 间接生态 / 综合战略三口径分列。"""
    eco = flat["value.eco_value_annual"]
    ratio = strict["attribution.eco_attributable_ratio"]
    attributed = eco * ratio
    return {
        "direct_cash_contribution": direct_cash,
        "eco_total": eco,
        "eco_attributable_ratio": ratio,
        "indirect_eco_value": attributed,
        "strategic_value": direct_cash + attributed,
        "cash_only": True,
        "note": "直接现金口径不含 eco；ecosystem 价值不可当现金收入",
    }


def optimal_subsidized_balance_strict(flat: dict, strict: dict, spread: float) -> float | None:
    """修正代码问题1：N 年累计 LTV 必须对齐 N 年累计补贴成本。

    report: OSB = LTV_3y / (min_roi × spread)        <- 分子3年、分母1年
    strict: OSB = LTV_3y / (min_roi × spread × N)    <- 分子分母同为N年
    """
    if not strict["period.use_n_year_denominator"]:
        raise ValueError("strict 口径要求 use_n_year_denominator=true")
    ltv = flat["value.ltv_incremental_3y"]
    roi = flat["policy.min_subsidy_roi"]
    years = flat["product.ltv_horizon_years"]
    if spread <= SIGN_FLIP_EPS or roi <= 0 or years <= 0:
        return None
    return ltv / (roi * spread * years)


def compute_strict(flat: dict, strict: dict) -> dict:
    """严格口径完整计算：9 项修正一次输出。"""
    balance = flat["behavior.avg_balance"]
    spend = flat["behavior.annual_spend"]
    apy = E.effective_apy(balance, flat)
    yld = flat["funding.funding_yield"]
    spread = apy - yld

    nfc = nfc_breakdown(balance, apy, flat, strict)
    ic = ic_breakdown(spend, flat, strict)
    cb = cb_breakdown(spend, flat, strict)
    sub = subscription_attribution(flat, strict)

    ops = flat["costs.ops_cost_annual"]
    risk = flat["costs.risk_cost_annual"]

    # 修正问题5：净贡献以直接现金口径呈现（eco 不进现金）
    direct_cash = (
        sub["incremental_subscription"] + ic["ic_strict"]
        - cb["cashback_strict"] - ops - risk - nfc["nfc_strict"]
    )
    value = value_breakdown(direct_cash, flat, strict)

    # report 口径对照 net_contribution（含 eco、全量订阅、单费率）
    report_net = E.compute_point(flat)["net_contribution"]
    gap_items = {
        "nfc_understatement": -nfc["delta"],
        "ic_overstatement_vs_report": ic["delta"],
        "cb_understatement": -cb["delta"],
        "subscription_attribution": -sub["non_incremental_subscription"],
        "eco_excluded": -flat["value.eco_value_annual"],
    }

    osb_strict = optimal_subsidized_balance_strict(flat, strict, spread)

    return {
        "caliber": "strict",
        "user_apy": apy,
        "funding_yield": yld,
        "net_spread": spread,
        "balance": balance,
        "spend": spend,
        "nfc": nfc,
        "ic": ic,
        "cb": cb,
        "subscription": sub,
        "value": value,
        "ops_cost": ops,
        "risk_cost": risk,
        "direct_cash_contribution": direct_cash,
        "net_contribution_strict": direct_cash,
        "net_contribution_report": report_net,
        "gap_total": direct_cash - report_net,
        "gap_items": gap_items,
        "optimal_subsidized_balance_strict": osb_strict,
        "optimal_subsidized_balance_report": flat["value.ltv_incremental_3y"] / (flat["policy.min_subsidy_roi"] * spread)
        if spread > SIGN_FLIP_EPS else None,
        "disclaimer": "strict 参数均为 assumed 示意值；输出为结构化保守建模演示，非实际经营数据",
    }


def dual_view(flat: dict, strict: dict) -> dict:
    """双轨对照：同一组 report 参数，分别给出 report / strict 结果。"""
    report = E.compute_point(flat)
    strict_r = compute_strict(flat, strict)
    return {
        "report": report,
        "strict": strict_r,
        "headline": {
            "net_contribution_report": report["net_contribution"],
            "net_contribution_strict": strict_r["net_contribution_strict"],
            "delta": strict_r["gap_total"],
            "osb_report": report["optimal_subsidized_balance"],
            "osb_strict": strict_r["optimal_subsidized_balance_strict"],
        },
    }
