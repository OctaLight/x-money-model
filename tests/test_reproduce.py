"""复现测试：模型输出与《X Money 支付体系对比分析 v1.2》关键数字逐项校验。

使用真实接口：src.params / src.engine / src.scenarios
运行：python tests/test_reproduce.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src import params as P
from src import engine as E
from src import scenarios as S


PASSED = 0
FAILED = 0
FAILS = []


def chk(label: str, actual: float, expected: float, tol: float = 1.0) -> None:
    global PASSED, FAILED
    ok = abs(actual - expected) <= tol
    mark = "OK  " if ok else "FAIL"
    print(f"  [{mark}] {label:<48} 实测 {actual:>+12,.2f}  期望 {expected:>+12,.2f} ±{tol}")
    if ok:
        PASSED += 1
    else:
        FAILED += 1
        FAILS.append(label)


def test_param_loading() -> None:
    print("\n[TEST 1] 参数加载 + 量纲校验")
    cfg = json.loads((ROOT / "config/baseline_params.json").read_text(encoding="utf-8"))
    flat = P.flatten(cfg)
    issues = P.validate(flat)
    chk("净息差为正 (6% - 4% = 2%)", flat["product.user_apy"] - flat["funding.funding_yield"], 0.02, 1e-6)
    chk("LTV 自洽 (2350-1500 = 850)", flat["value.ltv_money_3y"] - flat["value.ltv_base_3y"], 850, 1e-6)
    if issues:
        print(f"  [PARAM WARN] {len(issues)} 项: {issues}")


def test_four_scenarios() -> None:
    print("\n[TEST 2] 四情景 (v1.1.0 校准，premium=$360)")
    cfg = json.loads((ROOT / "config/baseline_params.json").read_text(encoding="utf-8"))
    flat = P.flatten(cfg)
    scs = {s["key"]: s["result"] for s in S.run_scenarios(flat)}
    # 相对 v1.0 净贡献整体下移约 $35（premium 395→360）
    chk("A: 5%/0.5%/3%  净贡献 -190",  scs["A"]["net_contribution"], -190, 2)
    chk("B: 4%/0.5%/3%  净贡献 -290",  scs["B"]["net_contribution"], -290, 2)
    chk("C: 4%/1.1%/3%  净贡献 -170",  scs["C"]["net_contribution"], -170, 2)
    chk("D: 4%/1.1%/1%  净贡献 +230",  scs["D"]["net_contribution"],  230, 2)
    chk("D 公司级 BE ≈ $21,500",       scs["D"]["break_even_balance"], 21500, 100)


def test_break_even_arithmetic() -> None:
    print("\n[TEST 3] 5.7 算术修正 + v1.1 参数")
    cfg = json.loads((ROOT / "config/baseline_params.json").read_text(encoding="utf-8"))
    flat = P.flatten(cfg)

    # 默认情景（CB 2%, IC 0.5%）→ non_balance_net 为正（$110），BE 可解
    r = E.compute_point(flat)
    chk("默认情景 公司级 BE 存在 (non_balance_net>0)", int(r["break_even_exists"]), 1)
    chk("默认情景 公司级 BE ≈ $5,500", r["break_even_balance"], 5500, 50)

    # 把 CB 压到 1% + 豁免 IC，BE 应更大
    q = dict(flat)
    q["product.cashback_effective"] = 0.01
    q["payments.interchange_rate"] = 0.011
    r2 = E.compute_point(q)
    # (360 + 220 + 100 - 200 - 50) / 0.02 = 430 / 0.02 = 21500
    chk("压 CB 至 1% + 豁免 IC 后公司级 BE ≈ $21,500", r2["break_even_balance"], 21500, 100)


def test_subsidy_roi_dual_caliber() -> None:
    print("\n[TEST 4] Subsidy ROI 双口径 (v1.1.0)")
    cfg = json.loads((ROOT / "config/baseline_params.json").read_text(encoding="utf-8"))
    flat = P.flatten(cfg)
    r = E.compute_point(flat)
    # 基准: NFC = $200; ann_ltv = 850/3 ≈ 283.33
    # narrow = 283.33 / 200 = 1.42
    # full = 283.33 / (200 + 400 + 50) = 283.33 / 650 ≈ 0.436
    chk("ROI 1年窄口径 = 1.42× (基准)", r["subsidy_roi_narrow"], 1.42, 0.05)
    chk("ROI 全口径   ≈ 0.44× (基准, CB=2%)", r["subsidy_roi_full"], 0.44, 0.03)

    # 情景 A 风格: Yield 5% → NFC=$100
    q = dict(flat)
    q["funding.funding_yield"] = 0.05
    rA = E.compute_point(q)
    chk("ROI 1年窄口径 = 2.83× (Yield 5%)", rA["subsidy_roi_narrow"], 2.83, 0.05)


def test_optimal_subsidized_balance() -> None:
    print("\n[TEST 5] Optimal Subsidized Balance (8.4 v1.2)")
    cfg = json.loads((ROOT / "config/baseline_params.json").read_text(encoding="utf-8"))
    flat = P.flatten(cfg)

    # 情景 B: 850 / (5 × 2%) = 850 / 0.10 = 8500 — 不对
    # 报告说"使用总 LTV $2,350 推导出的 $15,700 高估了，修正后是 $5,700"
    # $15,700 = 2350 / (5 × 0.03) → 即 yield 5% spread 3% 下总 LTV 版
    # 修正后 = 850 / (5 × 0.03) = $5,667 ≈ $5,700
    # 所以报告里的 0.03 是息差 3%，对应 yield = 3%（情景 X）
    # 但这与情景 B（spread 2%）不一致 — 我推测报告默认 spread = 3% (yield 3%) 的认知
    # 重新验证：若 spread = 3%, = 850 / (5 × 0.03) = $5,667 ✓
    # 公式：subsidy balance = ltv_incr_3y / (min_roi × spread)
    q = dict(flat)
    q["funding.funding_yield"] = 0.03  # 给出 spread = 3%
    r = E.compute_point(q)
    chk("OSB = ltv / (roi × spread) = 850/(5×0.03) = $5,667", r["optimal_subsidized_balance"], 5667, 100)
    # 情景 B（spread=2%）的 OSB = 850 / (5 × 0.02) = 8,500
    r2 = E.compute_point(flat)
    chk("OSB (情景 B, spread=2%) = $8,500", r2["optimal_subsidized_balance"], 8500, 100)


def test_user_coverage_points() -> None:
    print("\n[TEST 6] 用户覆盖点 (v1.1.0)")
    cfg = json.loads((ROOT / "config/baseline_params.json").read_text(encoding="utf-8"))
    flat = P.flatten(cfg)
    r = E.compute_point(flat)
    chk("Premium 覆盖点  $360 / 6% = $6,000", r["premium_coverage_point"], 6000, 10)
    chk("Premium 档覆盖点 $96 / 6% = $1,600", flat["product.premium_tier_fee"] / flat["product.user_apy"], 1600, 10)


def test_arbitrage_ladder() -> None:
    print("\n[TEST 7] 套利用户阶梯 (eco_value=0, v1.1.0 premium=$360)")
    cfg = json.loads((ROOT / "config/baseline_params.json").read_text(encoding="utf-8"))
    flat = P.flatten(cfg)

    # 基准: 低余额仍按 6% 计算；高余额触发分层 APY（前 150k@6% + 超出@4%）
    # $10k: NFC=200 → net=110
    # $100k: 仍 <150k，NFC=2000 → net=-1690
    # $1M: effective APY = (150k*0.06 + 850k*0.04)/1M = 0.043 → NFC=3000 → net=-2690
    for bal, expected in [
        (10_000, 110),
        (100_000, -1690),
        (1_000_000, -2690),
    ]:
        a = E.compute_arbitrage(flat, bal, spend=0.0)
        chk(f"套利 ${bal:,} 用户年净 {expected:+}", a["net_contribution"], expected, 5)


def test_dd_free_path() -> None:
    print("\n[TEST 8] DD 免订阅最伤路径 (工资直存达标 6% + 零订阅)")
    cfg = json.loads((ROOT / "config/baseline_params.json").read_text(encoding="utf-8"))
    flat = P.flatten(cfg)

    # 专用情景已注册
    keys = {s["key"] for s in S.run_qualification_scenarios(flat)}
    chk("资格情景含 DD_FREE_6", int("DD_FREE_6" in keys), 1, 0)

    dd = S.dd_free_breakdown(flat)
    # 订阅基准 -90，DD 免订阅 -450
    chk("订阅基准净贡献 = -90", dd["baseline"]["net_contribution"], -90, 2)
    chk("DD免订阅净贡献 = -450", dd["dd_free"]["net_contribution"], -450, 2)
    # 缺口精确等于订阅费：−450 − (−90) = −360 = −订阅费
    chk("净贡献缺口 = -360 (= 少收订阅费)", dd["net_gap"], -360, 2)
    chk("订阅损失 = 基准订阅费 $360", dd["net_gap"], -dd["subscription_lost"], 2)
    # 两条路径资格相同 → 有效 APY 一致（6%），成本项不受订阅影响
    chk("两路径有效 APY 一致", dd["dd_free"]["user_apy"], dd["baseline"]["user_apy"], 1e-9)
    chk("利息成本未变", dd["delta"]["net_financial_cost"], 0, 1e-6)
    chk("返现成本未变", dd["delta"]["cashback_cost"], 0, 1e-6)
    chk("订阅项差额 = −$360", dd["delta"]["subscription"], -360, 2)


def test_health_checks() -> None:
    print("\n[TEST 9] 模型健康度自检")
    cfg = json.loads((ROOT / "config/baseline_params.json").read_text(encoding="utf-8"))
    flat = P.flatten(cfg)
    r = E.compute_point(flat)
    codes = {w["code"] for w in r["health"]}
    chk("应有 CASHBACK_UNSUSTAINABLE 警示", int("CASHBACK_UNSUSTAINABLE" in codes), 1, 0)
    chk("应有 SUBSIDY_NOT_RECOVERED 警示", int("SUBSIDY_NOT_RECOVERED" in codes), 1, 0)
    chk("应有 LTV_RESIDUAL 警示", int("LTV_RESIDUAL" in codes), 1, 0)
    chk("应有 ECO_VALUE_IS_NOT_CASH 警示", int("ECO_VALUE_IS_NOT_CASH" in codes), 1, 0)


def main() -> int:
    tests = [
        test_param_loading,
        test_four_scenarios,
        test_break_even_arithmetic,
        test_subsidy_roi_dual_caliber,
        test_optimal_subsidized_balance,
        test_user_coverage_points,
        test_arbitrage_ladder,
        test_dd_free_path,
        test_health_checks,
    ]
    for t in tests:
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
