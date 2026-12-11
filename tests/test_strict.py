"""严格口径测试：验证 9 项审查修正的数值、恒等式与隔离性。

运行：python tests/test_strict.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src import params as P
from src import engine as E
from src import ingest as I
from src import strict_engine as SE
from src import scenarios as S

PASSED = 0
FAILED = 0
FAILS = []


def chk(label: str, actual, expected, tol=1e-6) -> None:
    global PASSED, FAILED
    if isinstance(expected, (int, float)):
        ok = abs(actual - expected) <= tol
    else:
        ok = actual == expected
    mark = "OK  " if ok else "FAIL"
    print(f"  [{mark}] {label:<50} 实测 {actual!r:<26} 期望 {expected!r}")
    if ok:
        PASSED += 1
    else:
        FAILED += 1
        FAILS.append(label)


def base():
    cfg = P.load_params(str(ROOT / "config/baseline_params.json"))
    flat = P.flatten(cfg)
    strict = SE.flatten_strict(SE.load_strict(str(ROOT)))
    return flat, strict


def test_isolation() -> None:
    print("\n[TEST 1] 双轨隔离：report 口径数值不受 strict 参数影响")
    flat, strict = base()
    chk("report version 仍为 1.1.3/1.2.0 数值不变", E.compute_point(flat)["net_contribution"], -90, 2)
    chk("report NFC 仍 = 200", E.compute_point(flat)["net_financial_cost"], 200, 2)
    chk("report OSB 仍 = 8500", E.compute_point(flat)["optimal_subsidized_balance"], 8500, 10)
    chk("strict 与 report 为不同口径标记", SE.compute_strict(flat, strict)["caliber"] != E.compute_point(flat).get("caliber", "report"), True)


def test_nfc_balance_sheet() -> None:
    print("\n[TEST 2] 问题1：NFC 资产负债表拆分")
    flat, strict = base()
    nf = SE.nfc_breakdown(10000, 0.06, flat, strict)
    chk("客户利息支出 = 10000×6%", nf["interest_paid"], 600, 1)
    chk("可投资资金 = 10000×90%", nf["investable_balance"], 9000, 1)
    chk("资产端收益 = 9000×4.5%", nf["asset_return"], 405, 1)
    chk("银行分成 = 405×15%", nf["bank_share"], 60.75, 0.01)
    chk("流动性成本 = 10000×0.1%", nf["liquidity_cost"], 10, 1)
    chk("期限错配 = 10000×0.05%", nf["maturity_mismatch_cost"], 5, 1)
    chk("存款保险 = 10000×0.05%", nf["deposit_insurance_cost"], 5, 1)
    chk("strict NFC = 275.75", nf["nfc_strict"], 275.75, 0.01)
    chk("report NFC = 200", nf["nfc_report"], 200, 1)
    chk("NFC 被低估 75.75", nf["delta"], 75.75, 0.01)


def test_ic_layers() -> None:
    print("\n[TEST 3] 问题2：Interchange 分层 + Durbin 双口径")
    flat, strict = base()
    ic = SE.ic_breakdown(20000, flat, strict)
    chk("默认受限档", ic["durbin_exempt"], False)
    chk("交易笔数 = 400", int(ic["txn_count"]), 400)
    chk("比例费 = 20000×0.5%", ic["used"]["gross_pct"], 100, 1)
    chk("固定费 = 400×$0.15", ic["used"]["gross_fixed"], 60, 1)
    chk("退款 = 160×2%", ic["used"]["refund"], 3.2, 0.01)
    chk("拒付 = 160×0.5%", ic["used"]["chargeback"], 0.8, 0.01)
    chk("合作方分成 = 156×50%", ic["used"]["partner_share_amount"], 78, 0.01)
    chk("strict IC 到账 = 78", ic["ic_strict"], 78, 1)
    chk("report IC = 100", ic["ic_report"], 100, 1)
    chk("豁免档另一口径存在", ic["other_regime"]["net"] > ic["ic_strict"], True)
    # 切换豁免档
    s2 = dict(strict); s2["interchange.durbin_exempt"] = True
    ic2 = SE.ic_breakdown(20000, flat, s2)
    chk("切豁免档后费率 0.8%", ic2["used"]["rate"], 0.008, 1e-9)
    chk("豁免档到账 > 受限档", ic2["ic_strict"] > ic["ic_strict"], True)


def test_cb_layers() -> None:
    print("\n[TEST 4] 问题3：返现成本分项")
    flat, strict = base()
    cb = SE.cb_breakdown(20000, flat, strict)
    chk("合格消费 = 20000×85%", cb["eligible_spend"], 17000, 1)
    chk("理论返现 = 17000×3%", cb["theoretical"], 510, 1)
    chk("领取后 = 510×95%", cb["accrued"], 484.5, 0.01)
    chk("未触顶", cb["capped"], False)
    chk("strict 返现 = 484.5", cb["cashback_strict"], 484.5, 0.01)
    chk("strict 有效费率 ≈ 2.42%", round(cb["effective_rate_strict"], 4), 0.0242, 1e-4)
    chk("report 返现 = 400", cb["cashback_report"], 400, 1)
    # 触顶测试
    s2 = dict(strict); s2["cashback.annual_cap"] = 300
    cb2 = SE.cb_breakdown(20000, flat, s2)
    chk("上限触发", cb2["capped"], True)
    chk("封顶后 = 300", cb2["cashback_strict"], 300, 1)


def test_attribution() -> None:
    print("\n[TEST 5] 问题4 + 5：订阅增量归因 + 三口径价值")
    flat, strict = base()
    sub = SE.subscription_attribution(flat, strict)
    chk("总订阅 = 360", sub["total_subscription"], 360, 1)
    chk("增量订阅 = 360×35%", sub["incremental_subscription"], 126, 1)
    chk("非增量 = 234", sub["non_incremental_subscription"], 234, 1)

    r = SE.compute_strict(flat, strict)
    v = r["value"]
    chk("直接现金口径不含 eco", v["direct_cash_contribution"], r["net_contribution_strict"], 1e-6)
    chk("间接生态 = 100×50%", v["indirect_eco_value"], 50, 1)
    chk("综合战略 = 现金+生态", v["strategic_value"], v["direct_cash_contribution"] + 50, 1e-6)
    chk("cash_only 标记", v["cash_only"], True)


def test_osb_period() -> None:
    print("\n[TEST 6] 代码问题1：Optimal Balance 期间口径")
    flat, strict = base()
    osb = SE.optimal_subsidized_balance_strict(flat, strict, 0.02)
    chk("strict OSB = 850/(5×2%×3)", osb, 2833.33, 1)
    chk("report OSB = 8500（冻结）", E.compute_point(flat)["optimal_subsidized_balance"], 8500, 10)
    chk("strict = report/3", round(osb, 2), round(8500/3, 2), 0.01)
    s2 = dict(strict); s2["period.use_n_year_denominator"] = False
    try:
        SE.optimal_subsidized_balance_strict(flat, s2, 0.02)
        chk("关闭期间对齐应抛错", False, True)
    except ValueError:
        chk("关闭期间对齐应抛错", True, True)


def test_nq_quadrants() -> None:
    print("\n[TEST 7] 代码问题2：资格 × 订阅 四象限")
    flat, _ = base()
    q = {s["key"]: s for s in S.run_qualification_scenarios(flat)}
    chk("四象限齐全", sorted(q.keys()), sorted(["Q", "DD_FREE_6", "NQ", "NQ_LOW_SUB"]))
    chk("Q = 合格 + 订阅 $360", q["Q"]["result"]["subscription"], 360, 1)
    chk("DD_FREE_6 = 合格 + 免订阅", q["DD_FREE_6"]["result"]["subscription"], 0, 1)
    chk("NQ = 非合格 + 订阅 $360（名实相符）", q["NQ"]["result"]["subscription"], 360, 1)
    chk("NQ_LOW_SUB = 非合格 + 免订阅", q["NQ_LOW_SUB"]["result"]["subscription"], 0, 1)
    chk("NQ note 不再误标无订阅", "误标" in q["NQ"]["note"], True)
    chk("非合格有效 APY = 4%", q["NQ"]["result"]["user_apy"], 0.04, 1e-9)


def test_data_validation() -> None:
    print("\n[TEST 8] 代码问题3 + 4：观测校验与来源边界")
    row = {"as_of": "2026-12-01", "source": "x", "confidence": "high",
           "user_apy": "0.06", "avg_balance": "10000"}
    chk("合法行无取值警告", I.validate_values([row]), [])
    chk("APY 越界被拦截", len(I.validate_values([dict(row, user_apy="1.5")])), 1)
    chk("余额负数被拦截", len(I.validate_values([dict(row, avg_balance="-100")])), 1)
    chk("返现率越界被拦截", len(I.validate_values([dict(row, cashback_effective="3")])), 1)
    chk("非法布尔被拦截", len(I.validate_values([dict(row, is_qualified="maybe")])), 1)
    chk("合法布尔通过", I.validate_values([dict(row, is_qualified="true")]), [])
    inc = dict(row, annual_spend="20000", avg_ticket="50", annual_txn_count="400")
    chk("消费-笔数自洽通过", I.validate_values([inc]), [])
    chk("消费-笔数不自洽被拦截", len(I.validate_values([dict(inc, annual_txn_count="50")])), 1)
    chk("严格 coerce 拒绝非法布尔", _raises(lambda: P._coerce_strict("maybe", True)), True)
    chk("严格 coerce 拒绝非数值", _raises(lambda: P._coerce_strict("abc", 0.05)), True)
    chk("宽松 coerce 仍兼容（隔离）", P._coerce("maybe", True), False)
    # provenance 边界
    chk("provenance 不计入未知列", P.unknown_override_columns({"provenance": "illustrative", "funding_yield": "0.04"}), [])
    chk("PROVENANCE.md 存在", (ROOT / "data/PROVENANCE.md").exists(), True)
    rows = I.read_observations(str(ROOT / "data/observations_template.csv"))
    chk("模板含 provenance 列", all("provenance" in r for r in rows), True)
    chk("模板行均标注来源性质", all(r.get("provenance") for r in rows), True)


def _raises(fn) -> bool:
    try:
        fn()
        return False
    except Exception:
        return True


def test_gap_identity() -> None:
    print("\n[TEST 9] 差额归因恒等式（合计 = 五项之和 = strict − report）")
    flat, strict = base()
    r = SE.compute_strict(flat, strict)
    chk("gap_total = strict − report", r["gap_total"], r["net_contribution_strict"] - r["net_contribution_report"], 1e-6)
    chk("gap_total = 五项归因之和", r["gap_total"], sum(r["gap_items"].values()), 1e-6)
    chk("gap_total = -516.25", round(r["gap_total"], 2), -516.25, 0.01)


def main() -> int:
    for t in (test_isolation, test_nfc_balance_sheet, test_ic_layers, test_cb_layers,
              test_attribution, test_osb_period, test_nq_quadrants,
              test_data_validation, test_gap_identity):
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
