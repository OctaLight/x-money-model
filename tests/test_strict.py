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
    print("\n[TEST 3] 问题2：Interchange 交易驱动 + Durbin 资产判定（v1.2.1）")
    flat, strict = base()
    ic = SE.ic_breakdown(20000, flat, strict)
    # Durbin 判定由发行机构资产规模驱动，非合作银行名称
    chk("默认受限档", ic["durbin_exempt"], False)
    chk("资产>门槛判为 covered", ic["covered_by_asset_size"], True)
    chk("交易笔数 = 400", int(ic["txn_count"]), 400)
    chk("受限档每笔上限(50交易)=0.245", ic["regulated_per_txn"], 0.245, 1e-9)
    chk("受限档年度 gross = 400×0.245", ic["used"]["gross"], 98, 0.01)
    # 退款按被退交易 interchange 冲回；拒付按每笔固定费用
    chk("退款 = 98×2%", ic["used"]["refund"], 1.96, 0.01)
    chk("拒付笔数 = 400×0.5%", ic["used"]["chargeback_cases"], 2, 1e-9)
    chk("拒付金额 = 2×$25", ic["used"]["chargeback"], 50, 0.01)
    chk("分成后置 = 46.04×50%", ic["used"]["partner_share_amount"], 23.02, 0.01)
    chk("strict IC 到账 = 23.02", ic["ic_strict"], 23.02, 0.01)
    chk("report IC = 100", ic["ic_report"], 100, 1)
    # 反直觉但正确：Reg II 上限使受限档 gross 远低于旧 0.5%+固定费模型
    chk("受限档到账 < report", ic["ic_strict"] < ic["ic_report"], True)
    # 切换到豁免档（发行行费率表 0.8%+$0.15）
    s2 = dict(strict); s2["interchange.regime"] = "exempt"
    ic2 = SE.ic_breakdown(20000, flat, s2)
    chk("切豁免档后 regime", ic2["regime"], "exempt")
    chk("豁免档每笔 = 0.15+0.8%×50", ic2["exempt_per_txn"], 0.55, 1e-9)
    chk("豁免档到账 > 受限档", ic2["ic_strict"] > ic["ic_strict"], True)
    # 资产规模低于门槛 → 自动判为豁免（不由银行名决定）
    s3 = dict(strict); s3["interchange.issuer_assets_billion_usd"] = 5.0
    ic3 = SE.ic_breakdown(20000, flat, s3)
    chk("小资产发行行判为豁免", ic3["covered_by_asset_size"], False)
    chk("小资产自动用豁免档", ic3["regime"], "exempt")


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
    # v1.2.1：真日期校验（拒绝 2026-99-99）
    chk("真日期校验接受合法日", I.is_valid_date("2026-12-01"), True)
    chk("真日期校验拒绝 2026-99-99", I.is_valid_date("2026-99-99"), False)
    chk("真日期校验拒绝 2026-02-30", I.is_valid_date("2026-02-30"), False)
    chk("结构校验捕获无效日期", len(I.validate_observations([dict(row, as_of="2026-99-99")])), 1)
    # v1.2.1：apply_overrides / time_series 的 strict 开关真正生效
    cfg = P.load_params(str(ROOT / "config/baseline_params.json"))
    chk("apply_overrides strict 拒绝非法布尔",
        _raises(lambda: P.apply_overrides(cfg, {"is_qualified": "maybe"}, strict=True)), True)
    chk("apply_overrides 宽松仍转 False（隔离）",
        P.apply_overrides(cfg, {"is_qualified": "maybe"}, strict=False)[0]["behavior"]["is_qualified"]["value"], False)
    chk("time_series strict 拒绝非法布尔",
        _raises(lambda: S.time_series(
            P.flatten(cfg),
            [dict(row, as_of="2026-12-01", is_qualified="maybe")],
            strict=True)), True)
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
    chk("gap_total = -571.23 (v1.2.1 Reg II IC 后)", round(r["gap_total"], 2), -571.23, 0.01)
    chk("IC 归因项 = -76.98", round(r["gap_items"]["ic_overstatement_vs_report"], 2), -76.98, 0.01)


def test_standardized_comparison() -> None:
    print("\n[TEST 10] 标准化三口径对照（v1.2.1 可比性问题）")
    flat, strict = base()
    dv = SE.dual_view(flat, strict)
    st = dv["standardized"]
    rows = {r["caliber"]: r for r in st["rows"]}
    cash = rows["现金收入及成本"]
    eco = rows["间接生态价值"]
    strat = rows["综合价值（现金+生态）"]
    # report 现金口径 = 净贡献 − 全量 eco
    chk("report 现金口径 = -190", round(cash["report"], 2), -190.0, 0.01)
    chk("strict 现金口径 = -661.23", round(cash["strict"], 2), -661.23, 0.01)
    chk("report 间接生态 = 100", round(eco["report"], 2), 100.0, 0.01)
    chk("strict 间接生态 = 50", round(eco["strict"], 2), 50.0, 0.01)
    chk("现金对现金 gap = -471.23", round(st["cash_gap"], 2), -471.23, 0.01)
    chk("综合对综合 gap = -521.23", round(st["strategic_gap"], 2), -521.23, 0.01)
    chk("综合价值行 = 现金行 + 生态行", round(strat["report"], 2), round(cash["report"] + eco["report"], 2), 0.01)
    chk("headline delta 标注为混合口径", st["headline_delta_is_mixed"], True)
    chk("headline delta ≠ 同口径现金 gap", abs(dv["headline"]["delta"] - st["cash_gap"]) > 1, True)


def test_ic_network_cap_governance() -> None:
    """P1-1/P1-2：监管上限 vs 实际网络费率 + 法定豁免（v1.2.3）。"""
    print("\n[TEST 11] P1-1/2：IC 上限治理与法定豁免（v1.2.3）")
    flat, strict = base()
    ic = SE.ic_breakdown(20000, flat, strict)
    # 默认网络费率 = 上限，上限未起作用（相等时取等）
    chk("默认每笔 = 上限 0.245", round(ic["regulated_per_txn"], 4), 0.245, 1e-9)
    chk("监管上限字段存在", round(ic["regulated_cap_per_txn"], 4), 0.245, 1e-9)
    chk("网络费率字段存在", round(ic["regulated_network_per_txn"], 4), 0.245, 1e-9)
    chk("默认上限未绑定（相等）", ic["reg_cap_binding"], False)
    # 网络费率低于上限 → 取网络费率（实际收入下降，不再把上限当收入）
    s2 = dict(strict); s2["interchange.network_interchange_per_txn"] = 0.20
    ic2 = SE.ic_breakdown(20000, flat, s2)
    chk("网络费率低于上限时取 0.20", round(ic2["regulated_per_txn"], 4), 0.20, 1e-9)
    chk("网络更低时约束来自网络（上限未绑定）", ic2["reg_cap_binding"], False)
    chk("低网络费率→到账更低", ic2["ic_strict"] < ic["ic_strict"], True)
    # 网络费率高于上限 → 被上限压住（上限绑定）
    s2b = dict(strict); s2b["interchange.network_interchange_per_txn"] = 0.30
    ic2b = SE.ic_breakdown(20000, flat, s2b)
    chk("网络高于上限时取上限 0.245", round(ic2b["regulated_per_txn"], 4), 0.245, 1e-9)
    chk("此时上限绑定", ic2b["reg_cap_binding"], True)
    # 法定豁免：政府项目卡强制豁免，即使资产规模大 + regime=regulated
    s3 = dict(strict); s3["interchange.statutory_exemption"] = "government_program"
    s3["interchange.card_program"] = "government_payroll"  # v1.3.0：项目必须匹配法律依据
    s3["interchange.regime"] = "regulated"
    ic3 = SE.ic_breakdown(20000, flat, s3)
    chk("政府项目卡强制豁免", ic3["durbin_exempt"], True)
    chk("法定豁免优先于 regime=regulated", ic3["statutory_exempt"], True)
    chk("豁免用发行行费率表", round(ic3["exempt_per_txn"], 4), 0.55, 1e-9)
    # 预付礼卡同样豁免
    s4 = dict(strict); s4["interchange.statutory_exemption"] = "prepaid_gift_card"
    s4["interchange.card_program"] = "prepaid_gift"  # v1.3.0：特定预付礼卡，而非所有预付交易
    chk("预付礼卡强制豁免", SE.ic_breakdown(20000, flat, s4)["durbin_exempt"], True)
    # 交易类别被记录
    chk("交易类别字段", ic["txn_category"], "debit_general")


def test_cashback_five_stages() -> None:
    """P1-3：返现五段式 Earned/Redeemed/Expired/Reversed/Capped（v1.2.3）。"""
    print("\n[TEST 12] P1-3：返现五段式（v1.2.3）")
    flat, strict = base()
    cb = SE.cb_breakdown(20000, flat, strict)
    chk("Earned = 510", round(cb["earned"], 2), 510, 0.01)
    chk("Redeemed = 484.5", round(cb["redeemed"], 2), 484.5, 0.01)
    chk("Expired = 25.5", round(cb["expired"], 2), 25.5, 0.01)
    chk("Reversed = 0", round(cb["reversed"], 2), 0, 0.01)
    chk("Earned = Redeemed + Expired", round(cb["earned"], 2),
        round(cb["redeemed"] + cb["expired"], 2), 0.01)
    chk("五段式默认 = 旧 accrued", round(cb["cashback_strict"], 2), 484.5, 0.01)
    # 退款冲回率 20% → 现金成本下降
    s2 = dict(strict); s2["cashback.reversal_ratio"] = 0.20
    cb2 = SE.cb_breakdown(20000, flat, s2)
    chk("Reversed = 484.5×20%", round(cb2["reversed"], 2), 96.9, 0.01)
    chk("冲回后成本 = 387.6", round(cb2["cashback_strict"], 2), 387.6, 0.01)
    # 封顶仍然生效
    s3 = dict(strict); s3["cashback.annual_cap"] = 300
    chk("封顶生效", SE.cb_breakdown(20000, flat, s3)["capped"], True)


def test_ic_three_levels() -> None:
    """v1.3.0：Issuer / Card-Program / Transaction 三层法规判断。"""
    print("\n[TEST 14] P1：Interchange 三层法规模型（v1.3.0）")
    flat, strict = base()
    ic = SE.ic_breakdown(20000, flat, strict)
    chk("三层字段齐全", all(k in ic for k in ("issuer_level", "program_level", "transaction_level")), True)
    chk("Issuer Level：资产大于门槛", ic["issuer_level"]["covered_by_asset_size"], True)
    chk("Program Level：默认无豁免", ic["program_level"]["statutory_exempt"], False)
    chk("Transaction Level：默认 debit_general", ic["transaction_level"]["txn_category"], "debit_general")
    # 第 3 层：交易类别真正参与网络费率计算
    s2 = dict(strict); s2["interchange.txn_category"] = "debit_grocery"
    ic2 = SE.ic_breakdown(20000, flat, s2)
    chk("类别调整 = -0.045", ic2["transaction_level"]["network_rate_adjustment"], -0.045, 1e-9)
    chk("实际网络费率 = 0.245-0.045", round(ic2["regulated_network_per_txn"], 4), 0.20, 1e-9)
    chk("类别费率变化影响 IC", ic2["ic_strict"] < ic["ic_strict"], True)
    # 第 2 层：交易类别本身不得触发豁免
    s3 = dict(strict); s3["interchange.txn_category"] = "government"
    chk("government 交易类别不触发豁免", SE.ic_breakdown(20000, flat, s3)["durbin_exempt"], False)
    s4 = dict(strict); s4["interchange.statutory_exemption"] = "government_program"
    chk("有法律依据但项目不匹配 → 不豁免",
        SE.ic_breakdown(20000, flat, s4)["durbin_exempt"], False)
    s5 = dict(s4); s5["interchange.card_program"] = "government_payroll"
    chk("法律依据+项目匹配 → 豁免", SE.ic_breakdown(20000, flat, s5)["durbin_exempt"], True)
    chk("程序匹配标记", SE.ic_breakdown(20000, flat, s5)["program_level"]["program_matched"], True)
    # 第 3 层豁免档类别系数
    s6 = dict(s5)
    s6["interchange.exempt_category_multiplier"] = {"debit_general": 1.0, "debit_grocery": 0.5}
    s6["interchange.txn_category"] = "debit_grocery"
    ic6 = SE.ic_breakdown(20000, flat, s6)
    chk("豁免档类别系数 = 0.5", ic6["transaction_level"]["exempt_category_multiplier"], 0.5, 1e-9)
    chk("豁免档每笔减半", round(ic6["exempt_per_txn"], 4), round(0.55 * 0.5, 4), 1e-9)


def test_cashback_ratio_liability() -> None:
    """v1.3.0（P1）：比例约束 + 现金成本/权益负债分列。"""
    print("\n[TEST 13] P1：Cashback 比例约束与负债核算分离（v1.3.0）")
    flat, strict = base()
    cb = SE.cb_breakdown(20000, flat, strict)
    chk("Earned Liability = Earned", round(cb["earned_liability"], 2), 510, 0.01)
    chk("Cash Redeemed = 现金成本", round(cb["cash_redeemed"], 2), 484.5, 0.01)
    chk("Cash Cost = cashback_strict", cb["cash_cost"], cb["cashback_strict"], 1e-9)
    chk("Expired Liability = Expired", round(cb["expired_liability"], 2), 25.5, 0.01)
    chk("Reversed Amount = 0", round(cb["reversed_amount"], 2), 0, 0.01)
    chk("Capped Amount = 0", round(cb["capped_amount"], 2), 0, 0.01)
    chk("默认负债余额 = 0", round(cb["liability_balance"], 2), 0, 0.01)
    chk("负债恒等式成立", cb["liability_identity_ok"], True)
    # 冲回场景：负债余额应等于被冲回权益，现金成本下降
    s2 = dict(strict); s2["cashback.reversal_ratio"] = 0.20
    cb2 = SE.cb_breakdown(20000, flat, s2)
    chk("Reversed Amount = 96.9", round(cb2["reversed_amount"], 2), 96.9, 0.01)
    chk("冲回后负债余额 = 96.9", round(cb2["liability_balance"], 2), 96.9, 0.01)
    chk("冲回后现金成本 = 387.6", round(cb2["cash_cost"], 2), 387.6, 0.01)
    # 封顶场景：超额部分单列为 Capped Amount，不混入现金成本
    s3 = dict(strict); s3["cashback.annual_cap"] = 300
    cb3 = SE.cb_breakdown(20000, flat, s3)
    chk("Capped Amount = 184.5", round(cb3["capped_amount"], 2), 184.5, 0.01)
    chk("封顶现金成本 = 300", round(cb3["cash_cost"], 2), 300, 0.01)
    chk("封顶后负债恒等式成立", cb3["liability_identity_ok"], True)
    # 比例约束：>1 与 <1 都必须拒绝
    s4 = dict(strict); s4["cashback.redemption_ratio"] = 0.90
    chk("redemption+expired<1 被拒绝", _raises(lambda: SE.cb_breakdown(20000, flat, s4)), True)
    s5 = dict(strict); s5["cashback.expired_ratio"] = 0.20
    chk("redemption+expired>1 被拒绝", _raises(lambda: SE.cb_breakdown(20000, flat, s5)), True)


def main() -> int:
    for t in (test_isolation, test_nfc_balance_sheet, test_ic_layers, test_cb_layers,
              test_attribution, test_osb_period, test_nq_quadrants,
              test_data_validation, test_gap_identity, test_standardized_comparison,
              test_ic_network_cap_governance, test_cashback_five_stages,
              test_cashback_ratio_liability, test_ic_three_levels):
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
