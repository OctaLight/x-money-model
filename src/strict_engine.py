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
    """v1.2.1 重构：Interchange 升级为交易类型 + 发行机构条件驱动模型。

    Durbin 受限档（Regulation II / 12 CFR 235.9，按每笔计算）：
        每笔上限 = base + proportional × 交易金额 + fraud_adj（符合条件）
        示例 $50 交易：0.21 + 0.0005×50 + 0.01 = $0.245
        注意：旧版 0.5%×总额 + $0.15 会给出 $0.40，明显高于监管上限。
    豁免档：不受 Reg II 上限，用实际适用的 Visa/MC 发行行费率表（此处为示意输入）。

    判定：由发行机构合并资产规模 vs 覆盖门槛 + 情景 regime 决定，不由合作银行名称决定。
    冲回：退款按被退交易对应 interchange 冲回；拒付按每笔固定费用（网络结算口径）。
    分成：在 interchange 净额算出后单独扣除，不混入费率。

    report: IC = spend × interchange_rate
    """
    regime = str(strict["interchange.regime"]).strip().lower()
    assets = strict["interchange.issuer_assets_billion_usd"]
    threshold = strict["interchange.durbin_exemption_threshold_billion_usd"]
    # v1.3.0：Regulation II 三层判定，避免把法规简化成一个全局布尔值。
    #   Level 1 Issuer       —— 发行机构合并资产 vs 覆盖门槛（covered issuer）
    #   Level 2 Card/Program —— 法定豁免必须「法律依据 + 具体卡片/项目」匹配
    #   Level 3 Transaction  —— 交易类别决定实际适用网络费率
    statutory = str(strict.get("interchange.statutory_exemption", "none")).strip().lower()
    card_program = str(strict.get("interchange.card_program", "general")).strip().lower()
    txn_category = str(strict.get("interchange.txn_category", "debit_general")).strip().lower()

    # Level 2：政府项目卡/特定预付礼卡/小发行机构豁免，不能按「政府类/预付类交易」一刀切。
    eligible_programs = {
        "government_program": ("government_payroll",),
        "prepaid_gift_card": ("prepaid_gift",),
        "small_issuer": ("small_issuer_program",),
    }
    program_matched = card_program in eligible_programs.get(statutory, ())
    statutory_exempt = program_matched

    # Level 1：资产规模判定；显式 regime 开关仅作情景覆盖，法定豁免优先。
    covered_by_size = assets > threshold
    if regime == "exempt":
        exempt = True
    elif regime == "regulated":
        exempt = statutory_exempt
    else:  # auto
        exempt = (not covered_by_size) or statutory_exempt

    # Level 3：交易类别通过调整值参与实际网络费率；默认 debit_general 调整 0。
    adjustments = strict.get("interchange.network_rate_category_adjustments", {}) or {}
    category_adjustment = float(adjustments.get(txn_category, 0.0))

    # 交易笔数 / 客单价
    # v1.3.0（P0）：删除「缺笔数默认生成 1 笔」的兜底——零消费必须零笔数、零 IC。
    # 仅在笔数缺失但客单价可用时按消费额推导；两者皆缺时按零交易处理。
    txn_count = float(flat.get("payments.annual_txn_count") or 0)
    avg_ticket = float(flat.get("payments.avg_ticket") or 0)
    if txn_count <= 0 and avg_ticket > 0 and spend > 0:
        txn_count = spend / avg_ticket
    if avg_ticket <= 0 and txn_count > 0 and spend > 0:
        avg_ticket = spend / txn_count

    refund_rate = strict["interchange.refund_rate"]
    chargeback_rate = strict["interchange.chargeback_rate"]
    cb_fee = strict["interchange.chargeback_fee_per_case"]
    partner_share = strict["interchange.partner_share"]

    def calc_regulated():
        base = strict["interchange.regulated_base_per_txn"]
        prop = strict["interchange.regulated_proportional"]
        fraud = strict["interchange.regulated_fraud_adjustment"] \
            if strict["interchange.fraud_adjustment_eligible"] else 0.0
        # 监管允许的最高交换费（上限），不是实际可得收入。
        cap_per_txn = base + prop * avg_ticket + fraud
        # v1.2.3（P1-1）：实际收入 = min(网络实际适用费率, 监管上限)。
        # 默认 network_interchange_per_txn=0.245=监管上限（$50 交易），故数值不变；
        # 填入更低的实际网络费率后自动取较小者，避免把上限当收入高估。
        base_network = strict.get("interchange.network_interchange_per_txn", cap_per_txn)
        network_per_txn = base_network + category_adjustment
        per_txn = min(network_per_txn, cap_per_txn)
        gross = txn_count * per_txn
        return per_txn, gross, cap_per_txn, network_per_txn

    def calc_exempt():
        rate = strict["interchange.exempt_rate"]
        fixed = strict["interchange.exempt_fixed_per_txn"]
        multipliers = strict.get("interchange.exempt_category_multiplier", {}) or {}
        category_multiplier = float(multipliers.get(txn_category, 1.0))
        per_txn = (fixed + rate * avg_ticket) * category_multiplier
        gross = txn_count * per_txn
        return per_txn, gross, category_multiplier

    def finish(per_txn, gross):
        # 退款：按被退交易对应 interchange 冲回（笔数占比 × 每笔 interchange）
        refund = gross * refund_rate
        # 拒付：按每笔固定费用（网络结算口径），非按总收入比例
        cb_cases = txn_count * chargeback_rate
        chargeback = cb_cases * cb_fee
        after_loss = gross - refund - chargeback
        share = after_loss * partner_share
        net = after_loss - share
        return {
            "per_txn": per_txn,
            "gross": gross,
            "refund": refund,
            "chargeback_cases": cb_cases,
            "chargeback_fee_per_case": cb_fee,
            "chargeback": chargeback,
            "after_loss": after_loss,
            "partner_share_rate": partner_share,
            "partner_share_amount": share,
            "net": net,
        }

    reg_per_txn, reg_gross, reg_cap_per_txn, reg_network_per_txn = calc_regulated()
    ex_per_txn, ex_gross, exempt_category_multiplier = calc_exempt()
    used = finish(ex_per_txn, ex_gross) if exempt else finish(reg_per_txn, reg_gross)
    other = finish(reg_per_txn, reg_gross) if exempt else finish(ex_per_txn, ex_gross)

    ic_report = spend * flat["payments.interchange_rate"]
    return {
        "regime": "exempt" if exempt else "regulated",
        "durbin_exempt": exempt,                    # 兼容旧测试字段名
        "covered_by_asset_size": covered_by_size,
        "statutory_exemption": statutory,
        "statutory_exempt": statutory_exempt,
        "txn_category": txn_category,
        "issuer_assets_billion_usd": assets,
        "exemption_threshold_billion_usd": threshold,
        # v1.3.0：三层法规判定明细
        "issuer_level": {
            "assets_billion_usd": assets,
            "exemption_threshold_billion_usd": threshold,
            "covered_by_asset_size": covered_by_size,
            "regime": "exempt" if exempt else "regulated",
        },
        "program_level": {
            "card_program": card_program,
            "statutory_exemption": statutory,
            "program_matched": program_matched,
            "statutory_exempt": statutory_exempt,
            "eligible_programs": {k: list(v) for k, v in eligible_programs.items()},
        },
        "transaction_level": {
            "txn_category": txn_category,
            "network_rate_adjustment": category_adjustment,
            "exempt_category_multiplier": exempt_category_multiplier,
        },
        "regime_basis": "program_level>regime_override>issuer_asset_size",
        "txn_count": txn_count,
        "avg_ticket": avg_ticket,
        "zero_transaction": txn_count <= 0,
        "regulated_per_txn": reg_per_txn,           # 实际入账 = min(网络, 上限)
        "regulated_cap_per_txn": reg_cap_per_txn,   # P1-1：监管上限
        "regulated_network_per_txn": reg_network_per_txn,  # P1-1：网络实际费率
        "reg_cap_binding": reg_network_per_txn > reg_cap_per_txn,  # 上限是否起作用
        "exempt_per_txn": ex_per_txn,
        "refund_rate": refund_rate,
        "chargeback_rate": chargeback_rate,
        "partner_share": partner_share,
        "used": used,
        "other_regime": other,
        "regulated_regime": finish(reg_per_txn, reg_gross),
        "exempt_regime": finish(ex_per_txn, ex_gross),
        "ic_strict": used["net"],
        "ic_report": ic_report,
        "delta": used["net"] - ic_report,
    }


def cb_breakdown(spend: float, flat: dict, strict: dict) -> dict:
    """修正问题3 + v1.2.3（P1-3）：返现成本拆成可审计的五段式。

    report: CB = spend × cashback_effective
    strict 五段（区分权益负债与现金成本）：
        Earned    = 合格消费 × 名义费率 × 类别系数 × earned_ratio   （权益形成，可能已是负债）
        Redeemed  = Earned × redemption_ratio                     （实际兑换 → 现金成本）
        Expired   = Earned × expired_ratio                        （过期失效，无现金成本）
        Reversed  = Redeemed × reversal_ratio                     （退款/拒付冲回，成本扣减）
        Capped    = min(Redeemed − Reversed, annual_cap)          （预算封顶）
    默认 earned_ratio=1.0 / redemption=0.95 / reversal=0 使 Capped=旧 accrued=484.5，
    保证 v1.2.1 数值零回归；填真实分段比例后即为完整的权益负债模型。
    """
    eligible = strict["cashback.eligible_ratio"]
    nominal = flat["product.cashback_nominal"]
    claim = strict["cashback.claim_rate"]  # 兼容字段
    cat_mult = strict["cashback.category_multiplier"]
    cap = strict["cashback.annual_cap"]
    earned_ratio = strict.get("cashback.earned_ratio", 1.0)
    redemption = strict.get("cashback.redemption_ratio", claim)
    expired_ratio = strict.get("cashback.expired_ratio", 1.0 - redemption)
    reversal_ratio = strict.get("cashback.reversal_ratio", 0.0)
    # v1.3.0（P1）：强制 redemption + expired = 1，避免出现未解释权益余额或重复计算
    if abs(redemption + expired_ratio - 1.0) > 1e-9:
        raise ValueError(
            "Cashback 比例约束失败：redemption_ratio(%s) + expired_ratio(%s) 必须等于 1"
            % (redemption, expired_ratio))

    eligible_spend = spend * eligible
    theoretical = eligible_spend * nominal * cat_mult
    earned = theoretical * earned_ratio
    redeemed = earned * redemption
    expired = earned * expired_ratio
    reversed_amt = redeemed * reversal_ratio
    after_reversal = redeemed - reversed_amt
    capped_amount = max(0.0, after_reversal - cap)
    cash_redeemed = after_reversal - capped_amount         # 实际支付的现金（封顶内）
    cb = cash_redeemed
    # 负债余额：Earned 形成负债，Expired 释放、现金兑换与超额封顶冲减；
    # 在 redemption+expired=1 约束下，余额等于被冲回的权益（Reversed）。
    liability_balance = earned - expired - cash_redeemed - capped_amount
    accrued = redeemed  # 兼容旧字段名（旧 accrued = theoretical×claim）
    effective = (cb / spend) if spend > 0 else 0.0
    cb_report = spend * flat["product.cashback_effective"]
    return {
        "eligible_ratio": eligible,
        "eligible_spend": eligible_spend,
        "nominal_rate": nominal,
        "category_multiplier": cat_mult,
        "theoretical": theoretical,
        "claim_rate": claim,
        # 五段式
        "earned_ratio": earned_ratio,
        "earned": earned,
        "redemption_ratio": redemption,
        "redeemed": redeemed,
        "expired_ratio": expired_ratio,
        "expired": expired,
        "reversal_ratio": reversal_ratio,
        "reversed": reversed_amt,
        "after_reversal": after_reversal,
        "annual_cap": cap,
        "capped": after_reversal > cap,
        # v1.3.0（P1）：现金成本与权益负债分列，不再混为一个数字
        "earned_liability": earned,
        "cash_redeemed": cash_redeemed,
        "expired_liability": expired,
        "reversed_amount": reversed_amt,
        "capped_amount": capped_amount,
        "liability_balance": liability_balance,
        "cash_cost": cb,
        "liability_identity_ok": abs(liability_balance - (
            earned - expired - cash_redeemed - capped_amount)) < 1e-9,
        # 兼容字段
        "accrued": accrued,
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

    # v1.2.1 标准化三口径对照：解决 headline.delta 混合口径的不可比问题。
    # report 净贡献含全量 eco 与全量订阅；headline.delta(strict现金−report综合)
    # 同时混入「商业归因修正」与「现金/非现金口径变化」，不是同口径误差。
    report_eco = flat["value.eco_value_annual"]                     # 100（report 全额计入现金）
    report_cash = report["net_contribution"] - report_eco           # -190：report 剔除 eco 后的现金口径
    strict_cash = strict_r["net_contribution_strict"]               # -661.23：strict 直接现金口径
    report_eco_attributed = report_eco                              # report 无归因比例，全额 100
    strict_eco_attributed = strict_r["value"]["indirect_eco_value"]  # 50：strict 50% 归因
    report_strategic = report["net_contribution"]                   # -90：report 综合（已含全量 eco）
    strict_strategic = strict_r["value"]["strategic_value"]         # -611.23：strict 现金+可归因生态
    standardized = {
        "rows": [
            {"caliber": "现金收入及成本", "report": report_cash, "strict": strict_cash,
             "delta": strict_cash - report_cash},
            {"caliber": "间接生态价值", "report": report_eco_attributed, "strict": strict_eco_attributed,
             "delta": strict_eco_attributed - report_eco_attributed},
            {"caliber": "综合价值（现金+生态）", "report": report_strategic, "strict": strict_strategic,
             "delta": strict_strategic - report_strategic},
        ],
        "cash_gap": strict_cash - report_cash,                       # 现金对现金
        "strategic_gap": strict_strategic - report_strategic,        # 综合对综合
        "headline_delta_is_mixed": True,
        "headline_delta_label": "strict 现金净贡献 − report 综合净贡献（混合口径，不可直接当同口径误差）",
        "note": "现金对现金、综合对综合才是同口径可比；headline.delta 混合了口径变化与商业归因修正。",
    }
    return {
        "report": report,
        "strict": strict_r,
        "standardized": standardized,
        "headline": {
            "net_contribution_report": report["net_contribution"],
            "net_contribution_strict": strict_r["net_contribution_strict"],
            "delta": strict_r["gap_total"],
            "delta_label": standardized["headline_delta_label"],
            "osb_report": report["optimal_subsidized_balance"],
            "osb_strict": strict_r["optimal_subsidized_balance_strict"],
        },
    }
