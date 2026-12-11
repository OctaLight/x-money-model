"""订阅权益经济 + 用户群体加权模型（v1.2.3 P2）。

与双轨口径的关系
----------------
- engine.py       = report 口径，冻结。
- strict_engine.py = strict 口径单用户分项（本模块复用其 nfc/ic/cb breakdown）。
- 本模块           = 在 strict 分项之上，回答审查提出的商业闭环问题：
    「平台用金融权益（6% APY + Cashback）换取订阅、余额沉淀与消费，
      最终能否形成可持续盈利？」

三层结构（对应审查 P2 的三部分）
--------------------------------
1. 用户侧：Benefit = ΔInterest + ΔCashback；NetBenefit = Benefit − SubscriptionFee
2. 平台侧：IncrementalValue = 增量订阅 + 增量资金收益 + 增量 IC
                              − 增量利息成本 − 增量返现成本 − 增量运营成本
3. 群体侧：TotalValue = Σ users_i × contribution_i；并汇总资金池规模与整体净贡献。

五类用户 A-E（审查建议）：高/低余额 × 高/低消费 × 付费/免订阅 + DD 直存。

所有参数均为 assumed 示意值；填入真实分层数据前只能作敏感性对照。
"""
from __future__ import annotations

import json
import os

from . import engine as E
from . import params as P
from . import strict_engine as SE

DEFAULT_COHORT_PATH = os.path.join("config", "cohort_params.json")
BENEFIT_DEFAULTS = {
    "market_apy": 0.02,
    "market_cashback": 0.01,
    "balance_uplift_paid": 0.30,
    "balance_uplift_dd_free": 0.30,
    "spend_uplift_paid": 0.20,
    "spend_uplift_dd_free": 0.10,
}


def load_cohort(root: str) -> dict:
    """加载群体经济参数集。"""
    with open(os.path.join(root, DEFAULT_COHORT_PATH), "r", encoding="utf-8") as fh:
        return json.load(fh)


def flatten_values(section: dict) -> dict:
    """把 {key: {value:...}} 段压平成 {key: value}。"""
    out = {}
    for key, spec in section.items():
        if isinstance(spec, dict) and "value" in spec:
            out[key] = spec["value"]
    return out


def _uplifts(cohort: dict, benefit: dict) -> tuple:
    """根据订阅状态返回 (余额 uplift, 消费 uplift)。"""
    if cohort.get("subscribed"):
        return benefit["balance_uplift_paid"], benefit["spend_uplift_paid"]
    if cohort.get("is_qualified"):  # DD 免订阅拿 6%
        return benefit["balance_uplift_dd_free"], benefit["spend_uplift_dd_free"]
    return 0.0, 0.0  # 低资格免费用户：视为无权益激励


def _cohort_flat(cohort: dict, flat: dict) -> dict:
    """把某类用户的特征覆盖到 baseline flat 上。"""
    q = dict(flat)
    q["behavior.avg_balance"] = cohort["avg_balance"]
    q["behavior.annual_spend"] = cohort["annual_spend"]
    q["product.premium_annual_fee"] = flat["product.premium_annual_fee"] if cohort.get("subscribed") else 0.0
    q["behavior.is_qualified"] = bool(cohort.get("is_qualified"))
    q["behavior.is_ny_resident"] = False
    q["product.cashback_nominal"] = cohort.get("cashback_nominal", flat["product.cashback_nominal"])
    return q


def user_benefit_economics(cohort: dict, flat: dict, strict: dict, benefit: dict) -> dict:
    """用户侧：订阅权益带来的额外价值（审查 P2 第一部分）。

    Benefit   = ΔInterest + ΔCashback
    NetBenefit = Benefit − SubscriptionFee
    增量利息 = balance × (有效APY − 市场利率)；增量返现 = spend × (生效返现 − 市场返现)。
    """
    q = _cohort_flat(cohort, flat)
    balance = q["behavior.avg_balance"]
    spend = q["behavior.annual_spend"]
    apy = E.effective_apy(balance, q)
    cb = SE.cb_breakdown(spend, q, strict)
    eff_cb = cb["effective_rate_strict"]

    delta_interest = balance * (apy - benefit["market_apy"])
    delta_cashback = spend * (eff_cb - benefit["market_cashback"])
    benefit_total = delta_interest + delta_cashback
    fee = q["product.premium_annual_fee"]
    net_benefit = benefit_total - fee
    return {
        "cohort": cohort.get("label", ""),
        "effective_apy": apy,
        "effective_cashback": eff_cb,
        "delta_interest": delta_interest,
        "delta_cashback": delta_cashback,
        "benefit": benefit_total,
        "subscription_fee": fee,
        "net_benefit": net_benefit,
        "worth_subscribing": net_benefit > 0,
    }


def platform_incremental_value(cohort: dict, flat: dict, strict: dict, benefit: dict) -> dict:
    """平台侧：权益激励带来的增量价值六项分解（审查 P2 第二部分）。

    IncrementalValue = 增量订阅 + 增量资金收益 + 增量 IC
                       − 增量利息成本 − 增量返现成本 − 增量运营成本
    增量定义为「权益激励带来的行为变化部分」：
        baseline_balance = balance/(1+balance_uplift)
        incremental_balance = balance − baseline_balance
        baseline_spend / incremental_spend 同理。
    """
    q = _cohort_flat(cohort, flat)
    balance = q["behavior.avg_balance"]
    spend = q["behavior.annual_spend"]
    apy = E.effective_apy(balance, q)

    b_uplift, s_uplift = _uplifts(cohort, benefit)
    base_balance = balance / (1.0 + b_uplift) if b_uplift > 0 else balance
    base_spend = spend / (1.0 + s_uplift) if s_uplift > 0 else spend
    inc_balance = balance - base_balance
    inc_spend = spend - base_spend

    # 增量订阅：仅把 X Money 归因部分计入（复用 strict 的增量订阅比例）
    sub_total = q["product.premium_annual_fee"]
    sub_ratio = strict.get("attribution.incremental_subscription_ratio", 1.0)
    inc_subscription = sub_total * sub_ratio

    # 增量资金收益与利息成本：用 strict NFC 分项在 full / baseline 余额上的差额
    nf_full = SE.nfc_breakdown(balance, apy, q, strict)
    nf_base = SE.nfc_breakdown(base_balance, apy, q, strict)
    inc_funding_revenue = nf_full["net_asset_return"] - nf_base["net_asset_return"]
    inc_interest_cost = nf_full["interest_paid"] - nf_base["interest_paid"]
    # 附属成本（流动性/错配/保险）随余额增量增加，归入增量运营成本的一部分
    inc_ancillary = nf_full["ancillary_total"] - nf_base["ancillary_total"]

    # 增量 IC / 返现：在增量消费上跑 strict 分项
    ic_inc = SE.ic_breakdown(inc_spend, q, strict)["ic_strict"]
    cb_inc = SE.cb_breakdown(inc_spend, q, strict)["cashback_strict"]

    # 增量运营成本：按消费增量占基准消费比例分摊 ops（示意）；叠加余额相关附属成本
    ops_full = q["costs.ops_cost_annual"]
    ops_per_spend = (ops_full / spend) if spend > 0 else 0.0
    inc_ops_spend = ops_per_spend * inc_spend
    inc_ops = inc_ops_spend + inc_ancillary

    items = {
        "incremental_subscription": inc_subscription,
        "incremental_funding_revenue": inc_funding_revenue,
        "incremental_interchange": ic_inc,
        "incremental_interest_cost": inc_interest_cost,
        "incremental_cashback_cost": cb_inc,
        "incremental_operating_cost": inc_ops,
    }
    value = (inc_subscription + inc_funding_revenue + ic_inc
             - inc_interest_cost - cb_inc - inc_ops)
    return {
        "cohort": cohort.get("label", ""),
        "balance": balance,
        "spend": spend,
        "baseline_balance": base_balance,
        "baseline_spend": base_spend,
        "incremental_balance": inc_balance,
        "incremental_spend": inc_spend,
        "effective_apy": apy,
        "items": items,
        "incremental_value": value,
        "identity_ok": abs(value - (
            inc_subscription + inc_funding_revenue + ic_inc
            - inc_interest_cost - cb_inc - inc_ops)) < 1e-9,
    }


def cohort_full_contribution(cohort: dict, flat: dict, strict: dict) -> dict:
    """该用户全部行为的 strict 净现金贡献（不是增量，是全量）。"""
    q = _cohort_flat(cohort, flat)
    r = SE.compute_strict(q, strict)
    return {
        "net_contribution_strict": r["net_contribution_strict"],
        "net_contribution_report": r["net_contribution_report"],
        "nfc": r["nfc"]["nfc_strict"],
        "ic": r["ic"]["ic_strict"],
        "cb": r["cb"]["cashback_strict"],
    }


def run_cohorts(flat: dict, strict: dict, cohort_cfg: dict) -> dict:
    """五类用户加权 + 资金池规模 + 平台整体净贡献（审查 P2 第三部分）。

    TotalValue = Σ users_i × contribution_i
    并列给出：
      - full_total：Σ users × 全量 strict 净贡献（平台整体现金盈亏）
      - incremental_total：Σ users × 增量价值（权益激励本身的净效果）
      - user_net_benefit_total：Σ users × 用户侧 NetBenefit（用户实得实惠）
    """
    benefit = {k: BENEFIT_DEFAULTS[k] for k in BENEFIT_DEFAULTS}
    benefit.update(flatten_values(cohort_cfg.get("subscription_benefit", {})))
    cohorts = cohort_cfg.get("cohorts", {})

    rows = []
    for key, spec in cohorts.items():
        ub = user_benefit_economics(spec, flat, strict, benefit)
        pv = platform_incremental_value(spec, flat, strict, benefit)
        fc = cohort_full_contribution(spec, flat, strict)
        users = int(spec["users"])
        row = {
            "key": key,
            "label": spec.get("label", key),
            "users": users,
            "note": spec.get("note", ""),
            "user": ub,
            "platform": pv,
            "full": fc,
            "weighted": {
                "full_contribution": users * fc["net_contribution_strict"],
                "incremental_value": users * pv["incremental_value"],
                "user_net_benefit": users * ub["net_benefit"],
                "deposit_pool": users * spec["avg_balance"],
                "payment_volume": users * spec["annual_spend"],
            },
        }
        rows.append(row)

    total_users = sum(r["users"] for r in rows)
    deposit_pool = sum(r["weighted"]["deposit_pool"] for r in rows)
    payment_volume = sum(r["weighted"]["payment_volume"] for r in rows)
    full_total = sum(r["weighted"]["full_contribution"] for r in rows)
    incremental_total = sum(r["weighted"]["incremental_value"] for r in rows)
    user_benefit_total = sum(r["weighted"]["user_net_benefit"] for r in rows)
    avg_balance = (deposit_pool / total_users) if total_users else 0.0

    return {
        "rows": rows,
        "summary": {
            "total_users": total_users,
            "deposit_pool": deposit_pool,
            "payment_volume": payment_volume,
            "avg_balance_per_user": avg_balance,
            "full_total_contribution": full_total,
            "incremental_total_value": incremental_total,
            "user_net_benefit_total": user_benefit_total,
            "full_per_user": (full_total / total_users) if total_users else 0.0,
            "incremental_per_user": (incremental_total / total_users) if total_users else 0.0,
            "profitable": full_total > 0,
        },
        "benefit_params": benefit,
        "disclaimer": "五类用户的数量/余额/消费/uplift 均为 assumed 示意值；整体盈亏结论依赖真实分层数据，当前仅作结构性演示。",
    }
