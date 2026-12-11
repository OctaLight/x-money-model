"""订阅权益经济 + 用户群体模型测试（v1.2.3 P2，v1.2.4 补齐遗留分析）。

运行：python tests/test_cohort.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src import params as P
from src import strict_engine as SE
from src import cohort_engine as CE

PASSED = 0
FAILED = 0
FAILS = []


def chk(label: str, actual, expected, tol=1e-6) -> None:
    global PASSED, FAILED
    if isinstance(expected, (int, float)) and not isinstance(expected, bool):
        ok = abs(actual - expected) <= tol
    else:
        ok = actual == expected
    mark = "OK  " if ok else "FAIL"
    print(f"  [{mark}] {label:<48} 实测 {actual!r:<24} 期望 {expected!r}")
    if ok:
        PASSED += 1
    else:
        FAILED += 1
        FAILS.append(label)


def base():
    cfg = P.load_params(str(ROOT / "config/baseline_params.json"))
    flat = P.flatten(cfg)
    strict = SE.flatten_strict(SE.load_strict(str(ROOT)))
    cc = CE.load_cohort(str(ROOT))
    return flat, strict, cc


def test_user_benefit() -> None:
    print("\n[TEST 1] 用户侧 Benefit / NetBenefit")
    flat, strict, cc = base()
    benefit = {k: CE.BENEFIT_DEFAULTS[k] for k in CE.BENEFIT_DEFAULTS}
    benefit.update(CE.flatten_values(cc["subscription_benefit"]))
    a = cc["cohorts"]["A"]
    ub = CE.user_benefit_economics(a, flat, strict, benefit)
    chk("Benefit = Δ利息 + Δ返现", round(ub["benefit"], 2),
        round(ub["delta_interest"] + ub["delta_cashback"], 2), 0.01)
    chk("NetBenefit = Benefit − 订阅费", round(ub["net_benefit"], 2),
        round(ub["benefit"] - ub["subscription_fee"], 2), 0.01)
    chk("付费用户订阅费 = 360", ub["subscription_fee"], 360, 1)
    chk("A 类 6% 有效 APY", round(ub["effective_apy"], 4), 0.06, 1e-4)
    chk("产品口径不再给出 worth_subscribing", ub["worth_subscribing"], None)
    chk("产品口径标记", ub["metric_scope"], "product_vs_market")
    # D 类免订阅：订阅费为 0
    d = cc["cohorts"]["D"]
    ub_d = CE.user_benefit_economics(d, flat, strict, benefit)
    chk("D 类免订阅费 = 0", ub_d["subscription_fee"], 0, 1)
    chk("D 类同样拿 6%（DD 直存）", round(ub_d["effective_apy"], 4), 0.06, 1e-4)
    chk("D 类用户净惠 > A 类（白拿权益）", ub_d["net_benefit"] > ub["net_benefit"], True)
    # E 类非合格：4% 基础
    e = cc["cohorts"]["E"]
    ub_e = CE.user_benefit_economics(e, flat, strict, benefit)
    chk("E 类 4% 基础 APY", round(ub_e["effective_apy"], 4), 0.04, 1e-4)


def test_platform_incremental() -> None:
    print("\n[TEST 2] 平台侧 IncrementalValue 六项分解")
    flat, strict, cc = base()
    benefit = {k: CE.BENEFIT_DEFAULTS[k] for k in CE.BENEFIT_DEFAULTS}
    benefit.update(CE.flatten_values(cc["subscription_benefit"]))
    b = cc["cohorts"]["B"]
    pv = CE.platform_incremental_value(b, flat, strict, benefit)
    chk("六项恒等式成立", pv["identity_ok"], True)
    chk("增量余额 > 0", pv["incremental_balance"] > 0, True)
    chk("增量消费 > 0", pv["incremental_spend"] > 0, True)
    chk("基准余额 = 50000/1.3", round(pv["baseline_balance"], 2), round(50000/1.3, 2), 0.01)
    chk("基准消费 = 30000/1.2", round(pv["baseline_spend"], 2), 25000, 0.01)
    items = pv["items"]
    chk("六项齐全", len(items), 6)
    chk("增量订阅 = 360×35%", round(items["incremental_subscription"], 2), 126, 0.01)
    chk("增量资金收益 > 0", items["incremental_funding_revenue"] > 0, True)
    chk("增量利息成本 > 0", items["incremental_interest_cost"] > 0, True)
    # C 类低余额高消费：增量价值应为正（IC 主导）
    c = cc["cohorts"]["C"]
    pv_c = CE.platform_incremental_value(c, flat, strict, benefit)
    chk("C 类增量价值为正（IC 主导）", pv_c["incremental_value"] > 0, True)


def test_cohort_aggregation() -> None:
    print("\n[TEST 3] 五类加权 + 资金池 + 整体盈亏")
    flat, strict, cc = base()
    r = CE.run_cohorts(flat, strict, cc)
    chk("五类用户齐全", sorted(x["key"] for x in r["rows"]), ["A", "B", "C", "D", "E"])
    s = r["summary"]
    chk("总人数 = 56 万", s["total_users"], 560000)
    # 资金池 = Σ users×balance
    expect_pool = sum(int(v["users"]) * v["avg_balance"] for v in cc["cohorts"].values())
    chk("资金池 = Σ users×balance", s["deposit_pool"], expect_pool, 1)
    # TotalValue = Σ users×full contribution
    expect_full = sum(x["weighted"]["full_contribution"] for x in r["rows"])
    chk("全体加权全量 = Σ 各类", s["full_total_contribution"], expect_full, 1)
    chk("全体增量 = Σ 各类增量", s["incremental_total_value"],
        sum(x["weighted"]["incremental_value"] for x in r["rows"]), 1)
    chk("用户净惠 = Σ 各类", s["user_net_benefit_total"],
        sum(x["weighted"]["user_net_benefit"] for x in r["rows"]), 1)
    chk("人均全量 = 全体/人数", round(s["full_per_user"], 4),
        round(s["full_total_contribution"]/s["total_users"], 4), 0.01)
    chk("示意参数下整体亏损", s["profitable"], False)
    # D 类是最伤路径：用户净惠最高（白拿 6%）、平台增量价值为负
    rows = {x["key"]: x for x in r["rows"]}
    chk("D 类用户净惠最高", rows["D"]["user"]["net_benefit"] ==
        max(x["user"]["net_benefit"] for x in r["rows"]), True)
    chk("D 类平台增量价值为负", rows["D"]["platform"]["incremental_value"] < 0, True)
    # 与 A 类（同为高余额订阅）对比：D 免订阅，平台少一份订阅收入
    chk("D 类订阅费为 0 而 A 为 360",
        (rows["D"]["user"]["subscription_fee"], rows["A"]["user"]["subscription_fee"]), (0, 360))


def test_break_even() -> None:
    print("\n[TEST 4] 用户/平台盈亏平衡点（v1.2.4 P2 补齐）")
    flat, strict, cc = base()
    benefit = CE._benefit_params(cc)
    spec = cc["cohorts"]["A"]
    be = CE.user_break_even(spec, flat, strict, benefit)
    # 解析解代回：把 market_apy 设为临界值，用户净惠应为 0
    b2 = dict(benefit, market_apy=be["break_even_market_apy"])
    chk("市场APY临界代回 NetBenefit=0", round(CE.user_benefit_economics(spec, flat, strict, b2)["net_benefit"], 4), 0, 0.01)
    b3 = dict(benefit, market_cashback=be["break_even_market_cashback"])
    chk("市场返现临界代回 NetBenefit=0", round(CE.user_benefit_economics(spec, flat, strict, b3)["net_benefit"], 4), 0, 0.01)
    chk("订阅费临界 = Benefit", round(be["break_even_subscription_fee"], 2),
        round(CE.user_benefit_economics(spec, flat, strict, benefit)["benefit"], 2), 0.01)
    chk("订阅费临界 > 当前 360", be["break_even_subscription_fee"] > 360, True)
    chk("市场APY有上行空间", be["apy_headroom"] > 0, True)
    chk("市场返现有上行空间", be["cashback_headroom"] > 0, True)
    # 平台可承受 APY：代回后增量价值应约等于 0
    rate = be["platform_break_even_apy"]
    chk("平台可承受 APY 存在", rate is not None and 0 < rate < 0.5, True)
    q = dict(flat)
    q["product.apy_tier1_rate"] = rate
    q["product.apy_tier2_rate"] = rate
    chk("平台临界 APY 代回增量≈0",
        round(CE.platform_incremental_value(spec, q, strict, benefit)["incremental_value"], 2), 0, 1.0)
    # E 类非合格用户：APY 不受顶格利率影响，无根
    be_e = CE.user_break_even(cc["cohorts"]["E"], flat, strict, benefit)
    chk("E 类平台无 APY 临界（非合格）", be_e["platform_break_even_apy"], None)


def test_paid_vs_free() -> None:
    print("\n[TEST 5] 付费 vs 免订阅收益对照（v1.2.4 P2 补齐）")
    flat, strict, cc = base()
    r = CE.run_cohorts(flat, strict, cc)
    pv = r["paid_vs_free"]
    chk("付费人数 = A+B+C", pv["paid"]["users"], 300000)
    chk("免订阅人数 = D+E", pv["free"]["users"], 260000)
    chk("DD 免订阅人数 = D", pv["dd_free"]["users"], 60000)
    chk("群体整体：免费人均亏损更小（被 E 稀释）", pv["free_less_profitable_aggregate"], False)
    chk("同余额 D 比 A 更差", pv["dd_vs_paid_high_balance"]["dd_worse"], True)
    chk("审查结论采用同口径对照", pv["free_less_profitable"], True)
    chk("附口径说明", bool(pv["note"]), True)
    pair = pv["dd_vs_paid_high_balance"]
    chk("D 订阅费 0 / A 订阅费 360", (pair["dd_fee"], pair["paid_fee"]), (0, 360))


def test_incentive_and_scale() -> None:
    print("\n[TEST 6] 激励有效性三问 + 资金池规模效应（v1.2.4 P2 补齐）")
    flat, strict, cc = base()
    r = CE.run_cohorts(flat, strict, cc)
    ie = r["incentive_effectiveness"]
    chk("高 APY 带来资金沉淀", ie["apy_drives_deposits"], True)
    chk("增量余额 = Σ platform.incremental_balance",
        round(ie["incremental_deposit_pool"], 2),
        round(sum(x["platform"]["incremental_balance"] for x in r["rows"]), 2), 0.01)
    chk("返现带来消费提升", ie["cashback_drives_spend"], True)
    chk("订阅增量视角：付费 0/3 覆盖订阅费", (ie["paid_cohorts_covered"], ie["paid_cohorts_total"]), (0, 3))
    chk("订阅增量覆盖结论（默认参数）", ie["benefits_cover_fee"], False)
    chk("产品整体视角：5/5 类划算", (ie["product_worth_cohorts"], ie["total_cohorts"]), (5, 5))
    chk("指标口径区分说明", bool(ie["metric_note"]), True)
    sc = r["scale_effect"]
    chk("规模点 0.5/1/2/5x", [p["scale"] for p in sc["points"]], [0.5, 1.0, 2.0, 5.0])
    chk("默认固定成本 0 保证零回归", sc["fixed_cost"], 0.0, 1e-9)
    chk("固定成本 0 → 人均贡献不随规模变化",
        round(sc["points"][0]["full_per_user"], 4), round(sc["points"][-1]["full_per_user"], 4), 0.01)
    chk("固定成本 0 → 无正向规模效应", sc["positive_scale_effect"], False)
    rows = r["rows"]
    summary = r["summary"]
    scaled = CE.scale_effect_analysis(rows, summary, fixed_cost=1e8)
    chk("固定成本 >0 → 出现正向规模效应", scaled["positive_scale_effect"], True)
    chk("摊薄后人均贡献改善", scaled["full_per_user_change"] > 0, True)


def test_base_apy_tier() -> None:
    print("\n[TEST 8b] P1：基准余额与全量余额各自计算有效 APY（v1.3.0）")
    flat, strict, cc = base()
    benefit = CE._benefit_params(cc)
    high = dict(cc["cohorts"]["A"], avg_balance=180000, annual_spend=5000, avg_ticket=50)
    pv = CE.platform_incremental_value(high, flat, strict, benefit)
    chk("基准余额 < $150k 门槛", pv["baseline_balance"] < 150000, True)
    chk("基准 APY 顶格 6%", round(pv["effective_apy_base"], 4), 0.06, 1e-4)
    chk("全量余额跨门槛→有效 APY < 6%", pv["effective_apy_full"] < 0.06, True)
    chk("full/base APY 不同", pv["effective_apy_full"] != pv["effective_apy_base"], True)
    q = CE._cohort_flat(high, flat)
    nf_full = SE.nfc_breakdown(pv["balance"], pv["effective_apy_full"], q, strict)
    nf_base = SE.nfc_breakdown(pv["baseline_balance"], pv["effective_apy_base"], q, strict)
    chk("增量利息 = 两余额各自利息之差",
        round(pv["items"]["incremental_interest_cost"], 4),
        round(nf_full["interest_paid"] - nf_base["interest_paid"], 4), 0.01)


def test_subscription_split() -> None:
    print("\n[TEST 8] P1：Product Net Benefit 与 Subscription Incremental Benefit 分离（v1.3.0）")
    flat, strict, cc = base()
    benefit = CE._benefit_params(cc)
    a, d = cc["cohorts"]["A"], cc["cohorts"]["D"]
    ub_a = CE.user_benefit_economics(a, flat, strict, benefit)
    sb_a = CE.subscription_incremental_benefit(a, flat, strict, benefit)
    chk("A 产品整体净收益为正", ub_a["net_benefit"] > 0, True)
    chk("A 订阅增量为负（默认返现档差 < $360）", sb_a["incremental_benefit"] < 0, True)
    chk("订阅收益口径标记", sb_a["metric_scope"],
        "subscription_vs_same_eligibility_unsubscribed")
    chk("订阅临界费 = 增量(未扣费)", round(sb_a["break_even_subscription_fee"], 2),
        round(sb_a["incremental_benefit_before_fee"], 2), 0.01)
    chk("订阅临界费 < 当前 $360", sb_a["break_even_subscription_fee"] < 360, True)
    ub_d = CE.user_benefit_economics(d, flat, strict, benefit)
    sb_d = CE.subscription_incremental_benefit(d, flat, strict, benefit)
    chk("D 产品净惠很高（工资直存 6%）", ub_d["net_benefit"] > 1000, True)
    chk("D 订阅增量 = 0（未订阅）", round(sb_d["incremental_benefit"], 6), 0, 1e-6)
    chk("D 不计入订阅价值判断", sb_d["worth_subscribing"], False)
    chk("D 同资格非订阅利率仍为 6%", round(sb_d["apy_unsub"], 4), 0.06, 1e-4)
    # 加入订阅专属利率后，订阅增量应转为正——证明两类指标确实分离
    boosted = dict(benefit, subscription_apy_bonus=0.07)
    sb_boost = CE.subscription_incremental_benefit(a, flat, strict, boosted)
    chk("订阅专属利率 +7% 后值得订阅", sb_boost["worth_subscribing"], True)
    chk("订阅专属利率不进入产品口径", CE.user_benefit_economics(a, flat, strict, boosted)["net_benefit"] ==
        CE.user_benefit_economics(a, flat, strict, benefit)["net_benefit"], True)


def test_cohort_transactions() -> None:
    print("\n[TEST 7] P0：cohort 交易笔数/客单价与消费联动（v1.3.0）")
    flat, strict, cc = base()
    r = CE.run_cohorts(flat, strict, cc)
    for row in r["rows"]:
        spec = cc["cohorts"][row["key"]]
        expected = spec["annual_spend"] / spec["avg_ticket"]
        chk(f"{row['key']} 笔数由自身消费/客单价推导", round(row["platform"]["txn_count"], 6),
            round(expected, 6), 0.01)
        chk(f"{row['key']} 笔数不等于 baseline 400", row["platform"]["txn_count"] == 400, False)
    # 增量 IC 必须用增量笔数，而非全量笔数套在增量消费上
    benefit = CE._benefit_params(cc)
    a = cc["cohorts"]["A"]
    pv = CE.platform_incremental_value(a, flat, strict, benefit)
    q_a = CE._cohort_flat(a, flat)
    q_inc = dict(q_a)
    q_inc["payments.annual_txn_count"] = pv["incremental_txn_count"]
    chk("增量笔数 = 增量消费/客单价", round(pv["incremental_txn_count"], 6),
        round(pv["incremental_spend"] / a["avg_ticket"], 6), 0.01)
    chk("增量 IC = 以增量笔数计算", round(pv["items"]["incremental_interchange"], 4),
        round(SE.ic_breakdown(pv["incremental_spend"], q_inc, strict)["ic_strict"], 4), 0.01)
    chk("增量笔数 ≠ 全量笔数", pv["incremental_txn_count"] == pv["txn_count"], False)
    # 零消费 → 零笔数 → 零 IC（不再默认生成 1 笔）
    zero = dict(a, annual_spend=0)
    q_zero = CE._cohort_flat(zero, flat)
    ic_zero = SE.ic_breakdown(0, q_zero, strict)
    chk("零消费对应零笔数", ic_zero["txn_count"], 0, 1e-9)
    chk("零交易标记", ic_zero["zero_transaction"], True)
    chk("零消费 IC = 0", ic_zero["ic_strict"], 0, 1e-9)
    # 消费翻倍、客单价不变 → 笔数与 IC 同步翻倍
    dbl = dict(a, annual_spend=a["annual_spend"] * 2)
    ic1 = SE.ic_breakdown(a["annual_spend"], q_a, strict)["ic_strict"]
    ic2 = SE.ic_breakdown(dbl["annual_spend"], CE._cohort_flat(dbl, flat), strict)["ic_strict"]
    ratio = CE.cohort_txn_count(dbl["annual_spend"], a["avg_ticket"]) / \
        CE.cohort_txn_count(a["annual_spend"], a["avg_ticket"])
    chk("消费翻倍→笔数翻倍", round(ratio, 6), 2, 1e-9)
    chk("消费翻倍→IC 翻倍", round(ic2 / ic1, 6), 2, 1e-6)


def main() -> int:
    for t in (test_user_benefit, test_platform_incremental, test_cohort_aggregation,
              test_break_even, test_paid_vs_free, test_incentive_and_scale,
              test_base_apy_tier, test_subscription_split, test_cohort_transactions):
        t()
    print()
    print("=" * 70)
    print(f" 通过 {PASSED} / 失败 {FAILED} / 总计 {PASSED + FAILED}")
    print("=" * 70)
    if FAILS:
        print("\n失败列表:")
        for f in FAILS:
            print(f"  - {f}")
    return 0 if FAILED == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
