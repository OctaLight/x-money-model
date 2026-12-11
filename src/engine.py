"""核心计算引擎。

公式对齐《X Money 支付体系对比分析 v1.2》，并在 v1.1.0 中扩展支持
2026-12 公开的分层 APY 规则（前 $150k 6% / 超出 4%）。

期间约定（v1.1 的教训已编码进代码）
---------------------------------
v1.1 犯过的最严重错误是「$850（3 年 LTV）÷ $100（1 年补贴）= 8.5×」，
分子 3 年、分母 1 年。本引擎强制所有 LTV 口径先除以 ltv_horizon_years 折算为年化值，
任何跨期指标都必须经 annualized_incremental_ltv() 取得，禁止直接使用 3 年原值。
"""

from __future__ import annotations

import math

SIGN_FLIP_EPS = 1e-9


def annualized_incremental_ltv(ltv_incremental_3y: float, horizon_years: float) -> float:
    """把 N 年累计增量 LTV 折算为年化值。

    这是全引擎唯一的 LTV 取值入口，用于杜绝期间错配。
    """
    if horizon_years is None or horizon_years <= 0:
        raise ValueError("ltv_horizon_years 必须为正，当前：%r" % horizon_years)
    return ltv_incremental_3y / horizon_years


def effective_apy(balance: float, p: dict) -> float:
    """计算给定余额下的有效用户 APY（支持分层 + 资格 + 地理例外）。

    规则（2026-12-01 起公开条款）：
    - NY 居民：APY = 0（覆盖一切）
    - 非合格用户：使用 apy_base_rate（默认 4%），可整体提升到 6% 若标记为合格
    - 合格用户：前 apy_tier1_cap（默认 $150k）按 apy_tier1_rate（6%），超出部分按 apy_tier2_rate（4%）
    - 兼容旧参数：无分层字段时回退到 product.user_apy

    控制开关（扁平参数）：
    - coverage.ny_zero_apy / behavior.is_ny_resident = True → 强制 0%
    - behavior.is_qualified = False → 使用 base rate（无分层加成）
    - behavior.is_qualified = True（默认）→ 应用分层 6%/4%
    """
    if balance is None or balance <= 0:
        return 0.0

    # 地理例外：仅当当前用户被标记为 NY 居民时强制 0%
    # coverage.ny_zero_apy 只是「规则存在」的元信息，不应用于所有用户
    if p.get("behavior.is_ny_resident"):
        return 0.0

    tier1 = p.get("product.apy_tier1_rate")
    cap = p.get("product.apy_tier1_cap")
    tier2 = p.get("product.apy_tier2_rate")
    base = p.get("product.apy_base_rate", 0.04)

    # 是否合格（默认 True，保持与旧基准兼容）
    is_qualified = p.get("behavior.is_qualified", True)
    if is_qualified is None:
        is_qualified = True

    if not is_qualified:
        # 非合格：整笔余额按 base rate
        return base if base is not None else p.get("product.user_apy", 0.04)

    # 合格用户：分层
    if tier1 is None or cap is None or tier2 is None:
        return p.get("product.user_apy", 0.06)

    if balance <= cap:
        return tier1
    interest = cap * tier1 + (balance - cap) * tier2
    return interest / balance


def net_financial_cost(avg_balance: float, user_apy: float, funding_yield: float) -> float:
    """净金融成本 = 余额 x (用户 APY - 资金收益率)。

    这是 X 为吸收这笔存款付出的真实年度代价。
    """
    return avg_balance * (user_apy - funding_yield)


def compute_point(p: dict) -> dict:
    """计算单个参数组合下的全部单位经济指标。

    p 为扁平参数字典（见 params.flatten）。
    """
    balance = p["behavior.avg_balance"]
    # 使用有效 APY（自动处理分层）
    apy = effective_apy(balance, p)
    yld = p["funding.funding_yield"]
    spread = apy - yld

    spend = p["behavior.annual_spend"]

    subscription = p["product.premium_annual_fee"]
    ic_rate = p["payments.interchange_rate"]
    cb_effective = p["product.cashback_effective"]
    ops = p["costs.ops_cost_annual"]
    risk = p["costs.risk_cost_annual"]
    eco = p["value.eco_value_annual"]

    horizon = p["product.ltv_horizon_years"]
    ltv_incr_3y = p["value.ltv_incremental_3y"]
    min_roi = p["policy.min_subsidy_roi"]

    # ---- 成本与收入项 ----
    nfc = net_financial_cost(balance, apy, yld)
    interchange_revenue = spend * ic_rate
    cashback_cost = spend * cb_effective

    # 不随余额变动的净收益 —— Break-even 公式的分子
    non_balance_net = subscription + interchange_revenue + eco - cashback_cost - ops - risk
    net_contribution = non_balance_net - nfc

    # ---- 盈亏平衡余额 ----
    # 分子 <= 0 时不存在正解：余额越高亏得越多。此处绝不返回正数。
    if non_balance_net > SIGN_FLIP_EPS and spread > SIGN_FLIP_EPS:
        break_even_balance = non_balance_net / spread
        break_even_exists = True
    else:
        break_even_balance = None
        break_even_exists = False

    # ---- 可承受返现率上限 ----
    # 在给定余额下，把除返现外的全部收支摊到消费额上，剩下的就是能承受的返现率
    if spend > 0:
        affordable_cashback_rate = (
            subscription + interchange_revenue + eco - nfc - ops - risk
        ) / spend
    else:
        affordable_cashback_rate = None
    cashback_headroom = (
        None if affordable_cashback_rate is None else affordable_cashback_rate - cb_effective
    )

    # ---- Subsidy ROI 双口径 ----
    ann_ltv = annualized_incremental_ltv(ltv_incr_3y, horizon)
    narrow_denom = nfc
    full_denom = nfc + cashback_cost + ops
    roi_narrow = (ann_ltv / narrow_denom) if narrow_denom > SIGN_FLIP_EPS else None
    roi_full = (ann_ltv / full_denom) if full_denom > SIGN_FLIP_EPS else None

    # ---- 补贴回收期 ----
    payback_years = (full_denom / ann_ltv) if ann_ltv > SIGN_FLIP_EPS else None

    # ---- 可补贴余额上限（效率约束，非盈亏线）----
    # 公式：= Incremental LTV (3年累计) / (min_roi × net_spread)
    # 不能年化 LTV，否则会与 min_roi 的口径错配。报告口径即此公式。
    if spread > SIGN_FLIP_EPS and min_roi > 0:
        optimal_subsidized_balance = ltv_incr_3y / (min_roi * spread)
    else:
        optimal_subsidized_balance = None

    # ---- 用户侧覆盖点（心理账户，与 X 成本无关）----
    premium_coverage_point = (subscription / apy) if apy > SIGN_FLIP_EPS else None

    # ---- 残差：LTV 口径与现金口径的缺口 ----
    residual_3y = ltv_incr_3y - net_contribution * horizon
    residual_annual = residual_3y / horizon

    result = {
        # 输入
        "user_apy": apy,                    # 有效 APY（已处理分层）
        "user_apy_nominal": p.get("product.user_apy", apy),
        "funding_yield": yld,
        "net_spread": spread,
        "avg_balance": balance,
        "annual_spend": spend,
        "cashback_effective": cb_effective,
        "interchange_rate": ic_rate,
        # 分项
        "subscription": subscription,
        "net_financial_cost": nfc,
        "interchange_revenue": interchange_revenue,
        "cashback_cost": cashback_cost,
        "ops_cost": ops,
        "risk_cost": risk,
        "eco_value": eco,
        # 结果
        "non_balance_net": non_balance_net,
        "net_contribution": net_contribution,
        "break_even_balance": break_even_balance,
        "break_even_exists": break_even_exists,
        "affordable_cashback_rate": affordable_cashback_rate,
        "cashback_headroom": cashback_headroom,
        "annualized_incremental_ltv": ann_ltv,
        "subsidy_roi_narrow": roi_narrow,
        "subsidy_roi_full": roi_full,
        "payback_years": payback_years,
        "optimal_subsidized_balance": optimal_subsidized_balance,
        "premium_coverage_point": premium_coverage_point,
        "residual_3y": residual_3y,
        "residual_annual": residual_annual,
        "period_aligned": True,
    }
    result["health"] = health_check(result, p)
    return result


def compute_arbitrage(p: dict, balance: float, spend: float = 0.0) -> dict:
    """纯存款 / 套利用户情景：只吃利息不消费。

    套利 = 套取 APY 与 Funding Yield 的息差，无任何消费与内容互动，
    因此 ecosystem 价值按 0 处理，否则会高估其经济贡献。
    """
    q = dict(p)
    q["behavior.avg_balance"] = balance
    q["behavior.annual_spend"] = spend
    q["value.eco_value_annual"] = 0
    out = compute_point(q)
    out["scenario_balance"] = balance
    out["scenario_spend"] = spend
    return out


def health_check(r: dict, p: dict) -> list:
    """模型健康度自检。返回警示列表，按严重程度排序。

    每一条都对应 v1.1 -> v1.2 之间实际踩过的坑。
    """
    warnings = []

    if not r["break_even_exists"]:
        warnings.append(
            {
                "level": "critical",
                "code": "NO_BREAK_EVEN",
                "message": "非余额类净收益为 %.2f，不存在正的盈亏平衡余额；"
                "余额越高亏损越大（每多存 $1 多亏 %.4f）"
                % (r["non_balance_net"], r["net_spread"]),
            }
        )

    if r["cashback_headroom"] is not None and r["cashback_headroom"] < 0:
        warnings.append(
            {
                "level": "critical",
                "code": "CASHBACK_UNSUSTAINABLE",
                "message": "返现生效费率 %.2f%% 超出可承受上限 %.2f%%，缺口 %.2f 个百分点"
                % (
                    r["cashback_effective"] * 100,
                    r["affordable_cashback_rate"] * 100,
                    -r["cashback_headroom"] * 100,
                ),
            }
        )

    if r["residual_3y"] > 0:
        warnings.append(
            {
                "level": "high",
                "code": "LTV_RESIDUAL",
                "message": "增量 LTV（%.0f/%.0f 年）与现金口径相差 %.0f，折合 %.0f/年/用户；"
                "而全部订阅收入仅 %.0f/年。该缺口必须由留存/交叉销售/广告填补，目前无公开数据支撑"
                % (
                    p["value.ltv_incremental_3y"],
                    p["product.ltv_horizon_years"],
                    r["residual_3y"],
                    r["residual_annual"],
                    r["subscription"],
                ),
            }
        )

    if r["subsidy_roi_full"] is not None and r["subsidy_roi_full"] < 1:
        warnings.append(
            {
                "level": "high",
                "code": "SUBSIDY_NOT_RECOVERED",
                "message": "全口径 Subsidy ROI 为 %.2f×，即每 $1 用户激励只换回 $%.2f 增量价值，"
                "补贴本身无法收回" % (r["subsidy_roi_full"], r["subsidy_roi_full"]),
            }
        )

    if r["subsidy_roi_narrow"] and r["subsidy_roi_full"]:
        gap = r["subsidy_roi_narrow"] / r["subsidy_roi_full"] if r["subsidy_roi_full"] else 0
        if gap > 2:
            warnings.append(
                {
                    "level": "medium",
                    "code": "DUAL_CALIBER_GAP",
                    "message": "窄口径 %.2f× 与全口径 %.2f× 相差 %.1f 倍；"
                    "单独引用任一口径都会误导，必须并列披露"
                    % (r["subsidy_roi_narrow"], r["subsidy_roi_full"], gap),
                }
            )

    if p["costs.risk_cost_annual"] == 0:
        warnings.append(
            {
                "level": "low",
                "code": "NO_RISK_COST",
                "message": "risk_cost_annual 为 0，当前结果为 Gross 口径而非 Risk-Adjusted；"
                "填入实际风控/欺诈/争议成本后可升级",
            }
        )

    if p["value.eco_value_annual"] > 0:
        warnings.append(
            {
                "level": "low",
                "code": "ECO_VALUE_IS_NOT_CASH",
                "message": "eco_value_annual = %.0f 属间接经济价值，已计入净贡献但不可当现金收入；"
                "评估现金盈亏时应剔除" % p["value.eco_value_annual"],
            }
        )

    return warnings


def fmt_money(v, digits=0):
    if v is None:
        return "无解"
    if isinstance(v, float) and not math.isfinite(v):
        return "无解"
    return "$%s" % format(round(v, digits), ",.%df" % digits)


def fmt_pct(v, digits=2):
    if v is None:
        return "无解"
    return "%.{}f%%".format(digits) % (v * 100)


def fmt_ratio(v, digits=2):
    if v is None:
        return "无解"
    return "%.{}f×".format(digits) % v
