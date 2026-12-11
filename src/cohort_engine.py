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


def cohort_txn_count(spend: float, avg_ticket: float) -> float:
    """由该类用户自身的消费额与客单价推导年交易笔数；零消费→零笔数。"""
    if spend <= 0 or avg_ticket <= 0:
        return 0.0
    return float(spend) / float(avg_ticket)


def _cohort_flat(cohort: dict, flat: dict) -> dict:
    """把某类用户的特征覆盖到 baseline flat 上。

    v1.3.0（P0）：交易笔数/客单价必须由该 cohort 自身消费推导，
    不得继承 baseline 的 400 笔 / $50 客单价，否则 IC 与支付规模脱节。
    """
    q = dict(flat)
    q["behavior.avg_balance"] = cohort["avg_balance"]
    q["behavior.annual_spend"] = cohort["annual_spend"]
    q["product.premium_annual_fee"] = flat["product.premium_annual_fee"] if cohort.get("subscribed") else 0.0
    q["behavior.is_qualified"] = bool(cohort.get("is_qualified"))
    q["behavior.is_ny_resident"] = False
    q["product.cashback_nominal"] = cohort.get("cashback_nominal", flat["product.cashback_nominal"])
    avg_ticket = float(cohort.get("avg_ticket", flat.get("payments.avg_ticket", 0.0) or 0.0))
    q["payments.avg_ticket"] = avg_ticket
    q["payments.annual_txn_count"] = cohort_txn_count(cohort["annual_spend"], avg_ticket)
    return q


def user_benefit_economics(cohort: dict, flat: dict, strict: dict, benefit: dict) -> dict:
    """用户侧 · Product Net Benefit：X Money 相对外部市场的整体净收益。

    Benefit   = ΔInterest + ΔCashback
    NetBenefit = Benefit − SubscriptionFee
    增量利息 = balance ×(有效APY − 市场利率)；增量返现 = spend ×(生效返现 − 市场返现)。

    v1.3.0（P1）：本函数**不再给出 worth_subscribing**。
    它衡量「用不用 X Money」，而非「要不要为 X Money 付费订阅」——
    D 类通过工资直存即可拿 6%，这部分利息优势不能归因于订阅。
    订阅是否值得请看 subscription_incremental_benefit()。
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
        "product_net_benefit": net_benefit,
        "worth_subscribing": None,  # v1.3.0：故意置空，避免把产品收益误当订阅增量收益
        "metric_scope": "product_vs_market",
    }


def subscription_incremental_benefit(cohort: dict, flat: dict, strict: dict, benefit: dict) -> dict:
    """用户侧 · Subscription Incremental Benefit：同资格下订阅相对非订阅的增量收益。

    对照状态：相同余额/消费/资格，但假定不订阅——
      - 订阅费 = 0
      - 返现档位 = cohort.cashback_nominal_unsubscribed（默认同订阅档，则可回填）
      - 利率 = 同一有效 APY（工资直存即可获得的 6% 不归因于订阅）
      - 仅 benefit.subscription_apy_bonus 是订阅专属额外利率（默认 0）

    WorthSubscribing = (ΔInterest_sub + ΔCashback_sub − fee) > 0
    """
    q_paid = _cohort_flat(cohort, flat)
    subscribed = bool(cohort.get("subscribed"))
    balance = q_paid["behavior.avg_balance"]
    spend = q_paid["behavior.annual_spend"]

    q_unsub = dict(q_paid)
    q_unsub["product.premium_annual_fee"] = 0.0
    q_unsub["product.cashback_nominal"] = float(cohort.get(
        "cashback_nominal_unsubscribed", cohort.get("cashback_nominal", flat["product.cashback_nominal"])))

    apy_unsub = E.effective_apy(balance, q_unsub)
    apy_paid = apy_unsub + (float(benefit.get("subscription_apy_bonus", 0.0)) if subscribed else 0.0)
    cb_unsub = SE.cb_breakdown(spend, q_unsub, strict)["cashback_strict"]
    cb_paid = SE.cb_breakdown(spend, q_paid, strict)["cashback_strict"]

    delta_interest = balance * (apy_paid - apy_unsub)
    delta_cashback = cb_paid - cb_unsub
    before_fee = delta_interest + delta_cashback
    fee = q_paid["product.premium_annual_fee"]
    net = before_fee - fee
    return {
        "cohort": cohort.get("label", ""),
        "subscribed": subscribed,
        "apy_paid": apy_paid,
        "apy_unsub": apy_unsub,
        "cashback_paid": cb_paid,
        "cashback_unsub": cb_unsub,
        "delta_interest": delta_interest,
        "delta_cashback": delta_cashback,
        "incremental_benefit_before_fee": before_fee,
        "subscription_fee": fee,
        "incremental_benefit": net,
        "break_even_subscription_fee": before_fee,
        "worth_subscribing": (net > 0) if subscribed else False,
        "metric_scope": "subscription_vs_same_eligibility_unsubscribed",
        "note": ("同资格非订阅对照：工资直存即可获得的 6% 不计入订阅增量；"
                 "仅订阅专属利率与返现档位变化计入。"),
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

    b_uplift, s_uplift = _uplifts(cohort, benefit)
    base_balance = balance / (1.0 + b_uplift) if b_uplift > 0 else balance
    base_spend = spend / (1.0 + s_uplift) if s_uplift > 0 else spend
    inc_balance = balance - base_balance
    inc_spend = spend - base_spend

    # 增量订阅：仅把 X Money 归因部分计入（复用 strict 的增量订阅比例）
    sub_total = q["product.premium_annual_fee"]
    sub_ratio = strict.get("attribution.incremental_subscription_ratio", 1.0)
    inc_subscription = sub_total * sub_ratio

    # v1.3.0（P1）：full / baseline 必须各自使用对应余额的有效 APY，
    # 否则余额跨越 $150k 分层门槛时会把不同利率状态混在同一基线里。
    apy_full = E.effective_apy(balance, q)
    apy_base = E.effective_apy(base_balance, q)
    nf_full = SE.nfc_breakdown(balance, apy_full, q, strict)
    nf_base = SE.nfc_breakdown(base_balance, apy_base, q, strict)
    inc_funding_revenue = nf_full["net_asset_return"] - nf_base["net_asset_return"]
    inc_interest_cost = nf_full["interest_paid"] - nf_base["interest_paid"]
    # 附属成本（流动性/错配/保险）随余额增量增加，归入增量运营成本的一部分
    inc_ancillary = nf_full["ancillary_total"] - nf_base["ancillary_total"]

    # v1.3.0（P0）：增量消费必须对应增量交易笔数，不能沿用全量消费的笔数。
    avg_ticket = float(q["payments.avg_ticket"])
    inc_txn_count = cohort_txn_count(inc_spend, avg_ticket)
    q_inc = dict(q)
    q_inc["payments.avg_ticket"] = avg_ticket
    q_inc["payments.annual_txn_count"] = inc_txn_count
    ic_inc = SE.ic_breakdown(inc_spend, q_inc, strict)["ic_strict"]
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
        "effective_apy": apy_full,               # 兼容旧字段名（全量余额口径）
        "effective_apy_full": apy_full,
        "effective_apy_base": apy_base,
        "avg_ticket": avg_ticket,
        "txn_count": float(q["payments.annual_txn_count"]),
        "incremental_txn_count": inc_txn_count,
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


def _benefit_params(cohort_cfg: dict) -> dict:
    """合并默认权益参数与配置覆盖。"""
    benefit = {k: BENEFIT_DEFAULTS[k] for k in BENEFIT_DEFAULTS}
    benefit.update(flatten_values(cohort_cfg.get("subscription_benefit", {})))
    return benefit


def user_break_even(cohort: dict, flat: dict, strict: dict, benefit: dict) -> dict:
    """用户侧盈亏平衡点（审查 P2 第3项）。

    由 NetBenefit = balance×(apy − market_apy) + spend×(cb − market_cashback) − fee = 0
    解析出三个旋钮的临界值：
      - 市场 APY 临界值：高于此值用户不再获益
      - 市场返现临界值：高于此值用户不再获益
      - 订阅费临界值：等于 Benefit（再高则用户不订阅）
    另给出数值求解的「平台可承受 APY」：使平台增量价值归零的顶格 APY。
    """
    q = _cohort_flat(cohort, flat)
    ub = user_benefit_economics(cohort, flat, strict, benefit)
    balance = q["behavior.avg_balance"]
    spend = q["behavior.annual_spend"]
    apy, cb = ub["effective_apy"], ub["effective_cashback"]
    fee = ub["subscription_fee"]
    m_apy, m_cb = benefit["market_apy"], benefit["market_cashback"]

    be_market_apy = (apy + (spend * (cb - m_cb) - fee) / balance) if balance > 0 else None
    be_market_cb = (cb + (balance * (apy - m_apy) - fee) / spend) if spend > 0 else None
    be_fee = ub["benefit"]

    def platform_value_at(rate: float) -> float:
        q2 = dict(flat)
        q2["product.apy_tier1_rate"] = rate
        q2["product.apy_tier2_rate"] = rate
        return platform_incremental_value(cohort, q2, strict, benefit)["incremental_value"]

    # 扫描 [0, 50%] 找符号翻转，再二分求根；无根返回 None
    be_platform_apy = None
    steps = 100
    prev_x, prev_v = 0.0, platform_value_at(0.0)
    for i in range(1, steps + 1):
        x = 0.50 * i / steps
        v = platform_value_at(x)
        if (v > 0) != (prev_v > 0):
            lo, hi = prev_x, x
            sign_at_lo = prev_v > 0
            for _ in range(60):
                mid = (lo + hi) / 2.0
                if (platform_value_at(mid) > 0) == sign_at_lo:
                    lo = mid
                else:
                    hi = mid
            be_platform_apy = (lo + hi) / 2.0
            break
        prev_x, prev_v = x, v

    return {
        "cohort": cohort.get("label", ""),
        "effective_apy": apy,
        "effective_cashback": cb,
        "current_market_apy": m_apy,
        "current_market_cashback": m_cb,
        "current_fee": fee,
        "break_even_market_apy": be_market_apy,
        "break_even_market_cashback": be_market_cb,
        "break_even_subscription_fee": be_fee,
        "apy_headroom": (be_market_apy - m_apy) if be_market_apy is not None else None,
        "cashback_headroom": (be_market_cb - m_cb) if be_market_cb is not None else None,
        "fee_headroom": be_fee - fee,
        "platform_break_even_apy": be_platform_apy,
    }


def paid_vs_free_comparison(rows: list) -> dict:
    """付费订阅 vs 免订阅用户收益对照（审查 P2 第2项）。

    D 类（DD 免订阅拿 6%）是 free 的真子集，单独列出以便与 A 类同余额付费用户对照。
    """
    def agg(subset: list) -> dict:
        users = sum(r["users"] for r in subset)
        full = sum(r["weighted"]["full_contribution"] for r in subset)
        inc = sum(r["weighted"]["incremental_value"] for r in subset)
        net_b = sum(r["weighted"]["user_net_benefit"] for r in subset)
        pool = sum(r["weighted"]["deposit_pool"] for r in subset)
        pay = sum(r["weighted"]["payment_volume"] for r in subset)
        return {
            "users": users,
            "full_contribution": full,
            "incremental_value": inc,
            "user_net_benefit": net_b,
            "deposit_pool": pool,
            "payment_volume": pay,
            "full_per_user": (full / users) if users else 0.0,
            "incremental_per_user": (inc / users) if users else 0.0,
            "user_net_benefit_per_user": (net_b / users) if users else 0.0,
        }

    by_key = {r["key"]: r for r in rows}
    paid = [r for r in rows if r["subscribed"]]
    free = [r for r in rows if not r["subscribed"]]
    dd_free = [r for r in free if r["is_qualified"]]
    result = {
        "paid": agg(paid),
        "free": agg(free),
        "dd_free": agg(dd_free),
        "free_vs_paid_full_per_user_gap": agg(free)["full_per_user"] - agg(paid)["full_per_user"],
        "free_less_profitable_aggregate": agg(free)["full_per_user"] < agg(paid)["full_per_user"],
    }
    if "A" in by_key and "D" in by_key:
        a, d = by_key["A"], by_key["D"]
        dd_worse = d["full"]["net_contribution_strict"] < a["full"]["net_contribution_strict"]
        result["dd_vs_paid_high_balance"] = {
            "paid_label": a["label"], "dd_label": d["label"],
            "paid_full_per_user": a["full"]["net_contribution_strict"],
            "dd_full_per_user": d["full"]["net_contribution_strict"],
            "dd_worse": dd_worse,
            "paid_fee": a["user"]["subscription_fee"],
            "dd_fee": d["user"]["subscription_fee"],
            "dd_user_net_benefit": d["user"]["net_benefit"],
        }
        # 审查第四部分的问题：「免费工资直存用户是否反而比付费用户更容易产生亏损？」
        # 必须用同等余额的 A vs D 回答；免费群体整体平均会被 E 类低余额长尾稀释，不能直接比较。
        result["free_less_profitable"] = dd_worse
        result["note"] = ("免费群体整体人均亏损小于付费群体，是因为 E 类低余额长尾稀释；"
                          "同等余额下 D 类（DD 免订阅拿 6%）比 A 类（付费）更差，"
                          "审查所指的『更容易亏损』以此同口径对照为准。")
    else:
        result["free_less_profitable"] = result["free_less_profitable_aggregate"]
        result["note"] = "缺少同余额付费/免订阅配对，退化为群体整体对照。"
    return result


def incentive_effectiveness(rows: list, benefit: dict) -> dict:
    """激励有效性：审查第四部分提出的三个验证问题。"""
    inc_balance = sum(r["platform"]["incremental_balance"] for r in rows)
    inc_spend = sum(r["platform"]["incremental_spend"] for r in rows)
    paid = [r for r in rows if r["subscribed"]]
    paid_benefit_covered = sum(1 for r in paid if r["subscription"]["worth_subscribing"])
    product_worth = sum(1 for r in rows if r["user"]["net_benefit"] > 0)
    return {
        "apy_drives_deposits": inc_balance > 0,
        "incremental_deposit_pool": inc_balance,
        "balance_uplift_paid": benefit["balance_uplift_paid"],
        "balance_uplift_dd_free": benefit["balance_uplift_dd_free"],
        "cashback_drives_spend": inc_spend > 0,
        "incremental_payment_volume": inc_spend,
        "spend_uplift_paid": benefit["spend_uplift_paid"],
        "spend_uplift_dd_free": benefit["spend_uplift_dd_free"],
        # v1.3.0：订阅是否值得必须以订阅增量收益为准，不能用产品整体收益
        "benefits_cover_fee": paid_benefit_covered == len(paid) if paid else None,
        "paid_cohorts_covered": paid_benefit_covered,
        "paid_cohorts_total": len(paid),
        "product_worth_cohorts": product_worth,
        "total_cohorts": len(rows),
        "metric_note": "benefits_cover_fee 基于同资格订阅增量；product_worth_cohorts 基于 X Money vs 市场的整体净收益，两者不可混用。",
    }


def scale_effect_analysis(rows: list, summary: dict, fixed_cost: float = 0.0,
                          multipliers: tuple = (0.5, 1.0, 2.0, 5.0)) -> dict:
    """资金池规模效应（审查第四部分第5问）。

    仅缩放用户数（人均行为不变）；固定成本不随人数缩放，按用户数摊薄。
    增量价值不受固定成本影响（基准与激励后均存在）。
    """
    points = []
    users0 = summary["total_users"]
    for m in multipliers:
        users = users0 * m
        pool = summary["deposit_pool"] * m
        full = summary["full_total_contribution"] * m - fixed_cost
        inc = summary["incremental_total_value"] * m
        points.append({
            "scale": m,
            "users": users,
            "deposit_pool": pool,
            "full_contribution": full,
            "incremental_value": inc,
            "full_per_user": (full / users) if users else 0.0,
            "contribution_per_deposit_dollar": (full / pool) if pool else 0.0,
        })
    by_scale = {p["scale"]: p for p in points}
    base = by_scale.get(1.0, points[0])
    largest = points[-1]
    return {
        "points": points,
        "fixed_cost": fixed_cost,
        "positive_scale_effect": largest["full_per_user"] > base["full_per_user"],
        "full_per_user_change": largest["full_per_user"] - base["full_per_user"],
        "note": ("固定成本为 0 时人均贡献线性不变，无正向规模效应；"
                 "填入 >0 的固定成本后可观察摊薄带来的规模效应。"),
    }


def run_cohorts(flat: dict, strict: dict, cohort_cfg: dict) -> dict:
    """五类用户加权 + 资金池规模 + 平台整体净贡献（审查 P2 第三部分）。

    TotalValue = Σ users_i × contribution_i
    并列给出：
      - full_total：Σ users × 全量 strict 净贡献（平台整体现金盈亏）
      - incremental_total：Σ users × 增量价值（权益激励本身的净效果）
      - user_net_benefit_total：Σ users × 用户侧 NetBenefit（用户实得实惠）
    """
    benefit = _benefit_params(cohort_cfg)
    cohorts = cohort_cfg.get("cohorts", {})

    rows = []
    for key, spec in cohorts.items():
        ub = user_benefit_economics(spec, flat, strict, benefit)
        sub = subscription_incremental_benefit(spec, flat, strict, benefit)
        pv = platform_incremental_value(spec, flat, strict, benefit)
        fc = cohort_full_contribution(spec, flat, strict)
        users = int(spec["users"])
        row = {
            "key": key,
            "label": spec.get("label", key),
            "users": users,
            "subscribed": bool(spec.get("subscribed")),
            "is_qualified": bool(spec.get("is_qualified")),
            "note": spec.get("note", ""),
            "user": ub,               # Product Net Benefit（X Money vs 市场）
            "subscription": sub,      # Subscription Incremental Benefit（订阅 vs 同资格非订阅）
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

    summary = {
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
    }
    # 审查 P2 要求的三项补充分析 + 第四部分三个验证问题（新增键，不改变既有口径）
    break_even = [user_break_even(spec, flat, strict, benefit) for spec in cohorts.values()]
    fixed_cost = float(flatten_values(cohort_cfg.get("global_assumptions", {}))
                       .get("platform_fixed_cost_annual", 0.0))
    return {
        "rows": rows,
        "summary": summary,
        "break_even": break_even,
        "paid_vs_free": paid_vs_free_comparison(rows),
        "incentive_effectiveness": incentive_effectiveness(rows, benefit),
        "scale_effect": scale_effect_analysis(rows, summary, fixed_cost),
        "benefit_params": benefit,
        "disclaimer": "五类用户的数量/余额/消费/uplift 均为 assumed 示意值；整体盈亏结论依赖真实分层数据，当前仅作结构性演示。",
    }
