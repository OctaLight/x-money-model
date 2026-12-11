"""订阅权益经济 + 用户群体模型测试（v1.2.3 P2）。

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
    chk("A 类值得订阅", ub["worth_subscribing"], True)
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


def main() -> int:
    for t in (test_user_benefit, test_platform_incremental, test_cohort_aggregation):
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
