#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""X Money 模型运行入口 — 复现 v1.2 关键结论 + 接入观测数据回测。

用法：
    python main.py
    python main.py --csv data/your_observations.csv
    python main.py --no-assert
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from src import params as P
from src import engine as E
from src import scenarios as S
from src import ingest as I
from src import strict_engine as SE
from src import cohort_engine as CE


def hr(t: str) -> None:
    print()
    print("=" * 70)
    print(f" {t}")
    print("=" * 70)


def fmt_m(v):
    return E.fmt_money(v) if hasattr(E, "fmt_money") else ("$%s" % format(round(v, 0), ",.0f") if v is not None else "无解")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--baseline", default="config/baseline_params.json")
    ap.add_argument("--csv", default=None, help="观测数据 CSV（相对项目根）")
    ap.add_argument("--no-assert", action="store_true")
    ap.add_argument("--force-observations", action="store_true",
                    help="v1.2.1：强制接入未通过校验的观测数据（默认阻断；仅在确认数据异常仍要喂入时使用）")
    args = ap.parse_args()

    cfg = json.loads((ROOT / args.baseline).read_text(encoding="utf-8"))
    raw = cfg["meta"]
    print(f"模型: {raw.get('model_name')}  v{raw.get('version')}")
    print(f"校准对象: {raw.get('calibrated_against')}")

    flat = P.flatten(cfg)
    issues = P.validate(flat)
    if issues:
        print("\n[PARAM WARN]")
        for i in issues:
            print("  -", i)

    if args.csv:
        csv_path = (ROOT / args.csv) if not Path(args.csv).is_absolute() else Path(args.csv)
        # v1.2.3（P0-1）：两个入口共用同一套数据接入规则（结构/取值/日期/严格转换）
        load = I.load_and_validate_observations(str(csv_path), cfg, force=args.force_observations)
        if load["blocked"]:
            print(f"\n[CSV BLOCK] 观测数据接入/校验未通过（状态={load['input_state']}，{len(load['issues'])} 项）：")
            for kind, msg in load["issues"]:
                print(f"  - [{kind}] {msg}")
            print("\n  已阻断数据接入（默认）。修正 CSV 后重试；")
            print("  若确认仍要喂入该异常数据，请显式加 --force-observations。")
            print("  注意：force 仅放行结构/取值告警，非法布尔/非有限数仍会被严格转换拦截。")
            return 2
        if load["issues"]:
            # force 模式：有告警但被显式放行
            print(f"\n[CSV FORCE] {len(load['issues'])} 项告警被 --force-observations 放行：")
            for kind, msg in load["issues"]:
                print(f"  - [{kind}] {msg}")
        else:
            print("\n[CSV OK] 结构 + 取值域 / 布尔 / 有限数值 / 消费-笔数一致性校验全部通过")
        rows = load["rows"]
        if rows:
            latest = load["latest"]
            unknown_cols = load.get("unknown_cols", [])
            if unknown_cols:
                print(f"\n[WARN] {len(unknown_cols)} 个 CSV 列无参数映射，将被忽略: "
                      f"{', '.join(unknown_cols)}")
            flat = load["flat"]
            log = load["log"]
            print(f"\n[OBS] 已应用 {latest.get('as_of')} 观测 (source={load['source']}, "
                  f"provenance={load['provenance'] or 'unspecified'})")
            if load["provenance"]:
                print("      注：示意值覆盖后仍是示意值，不因进入 CSV 而成为观测事实（见 data/PROVENANCE.md）")
            if log:
                print(f"      覆盖 {len(log)} 项:")
                for e in log:
                    print(f"        · {e['field']}: {e['old']} → {e['new']}")
            diffs = load["diffs"]
            if diffs:
                last = diffs[-1]
                print(f"\n[DIFF] {last['from_date']} → {last['to_date']} 的字段变化:")
                for k, v in last["changed"].items():
                    print(f"        · {k}: {v['from']} → {v['to']}")
            ts = load["time_series"]
            if ts:
                print("\n[TS] 观测时间序列（关键指标演化，各点独立覆盖基线）:")
                print(f"  {'as_of':<12}{'净贡献':>10}{'NFC':>10}{'覆盖点':>10}{'公司级BE':>12}")
                for t in ts:
                    tr = t["result"]
                    be = tr.get("break_even_balance")
                    print(f"  {t['as_of']:<12}{tr['net_contribution']:>+10,.0f}"
                          f"{tr['net_financial_cost']:>+10,.0f}"
                          f"{tr['premium_coverage_point']:>10,.0f}{fmt_m(be):>12}")

    # ---------- 1. 默认情景基线（v1.2.0 校准假设（report 冻结基线））----------
    r = E.compute_point(flat)
    hr("1. 单用户年度经济模型（基准情景 · v1.2.0 report 口径）")
    print(f"  用户 APY (有效) : {E.fmt_pct(r['user_apy'])}")
    print(f"  Funding Yield   : {E.fmt_pct(flat['funding.funding_yield'])}")
    print(f"  净息差          : {E.fmt_pct(r['net_spread'])}")
    print(f"  户均余额        : ${flat['behavior.avg_balance']:,.0f}")
    print(f"  年消费          : ${flat['behavior.annual_spend']:,.0f}")
    print(f"  Premium 年费    : ${flat['product.premium_annual_fee']:,.0f}")
    print(f"  Interchange 费率: {E.fmt_pct(flat['payments.interchange_rate'])}")
    print(f"  Cashback 生效   : {E.fmt_pct(flat['product.cashback_effective'])}")
    print()
    print(f"  Premium 收入         +${flat['product.premium_annual_fee']:>8,.0f}")
    print(f"  净金融成本(息差)     {fmt_m(r['net_financial_cost']):>12}")
    print(f"  Interchange 收入     +${r['interchange_revenue']:>8,.0f}")
    print(f"  Cashback 成本        {fmt_m(r['cashback_cost']):>12}")
    print(f"  Ops 成本             {fmt_m(r['ops_cost']):>12}")
    print(f"  Risk 成本            {fmt_m(r['risk_cost']):>12}")
    print(f"  Eco 价值(非现金)     +${r['eco_value']:>8,.0f}")
    print(f"  ─────────────────────────────────────")
    print(f"  年度净贡献(可量化)   {fmt_m(r['net_contribution']):>12}")
    print(f"  非余额类净收益       {fmt_m(r['non_balance_net']):>12}")

    # ---------- 2. 三个平衡点并列对比 ----------
    hr("2. 三个平衡点并列对比")
    print(f"  用户覆盖点  ${flat['product.premium_annual_fee']:,.0f} / {r['user_apy']*100:.0f}% APY : ${r['premium_coverage_point']:,.0f}")
    print(f"  Premium 档覆盖点  ${flat['product.premium_tier_fee']:,.0f} / {r['user_apy']*100:.0f}% APY : ${flat['product.premium_tier_fee']/r['user_apy']:,.0f}")
    print(f"  公司级均衡点  (sub+ic+eco-cb-ops-risk)/利差: {fmt_m(r['break_even_balance'])}")
    print(f"  → 三者无法同时满足是模型结构性特征，不是参数错误")

    # ---------- 3. Subsidy ROI 三口径 ----------
    hr("3. Subsidy ROI 多口径")
    print(f"  1 年窄口径 (ann LTV / NFC)        : {E.fmt_ratio(r['subsidy_roi_narrow']) if r['subsidy_roi_narrow'] else '无解'}")
    # 3 年口径 = LTV₃ / NFC₃ = (ann LTV × 3) / (NFC × 3) = ann LTV / NFC = 窄口径（分子分母同乘 3，比率不变）
    print(f"  3 年口径 (LTV₃ / NFC₃)            : {E.fmt_ratio(r['subsidy_roi_narrow']) if r['subsidy_roi_narrow'] else '无解'}")
    print(f"  全口径 (ann LTV / (NFC+CB+Ops))   : {E.fmt_ratio(r['subsidy_roi_full']) if r['subsidy_roi_full'] else '无解'}")
    payback_str = f"{r['payback_years']:.1f} 年" if r.get("payback_years") else "无解"
    print(f"  补贴回收期                       : {payback_str}")

    # ---------- 4. 四情景横向 ----------
    hr("4. 四情景横向对比 (5.2 v1.2)")
    scs = S.run_scenarios(flat)
    print(f"  {'情景':<22}{'Yield':>8}{'IC':>8}{'CB':>8}{'NFC':>10}{'净贡献':>10}")
    for s in scs:
        sr = s["result"]
        print(f"  {s['label']:<22}{sr['funding_yield']:>7.1%}{sr['interchange_rate']:>7.1%}"
              f"{sr['cashback_effective']:>7.1%}{sr['net_financial_cost']:>+10,.0f}{sr['net_contribution']:>+10,.0f}")

    # ---------- 4b. 合格 vs 非合格 ----------
    hr("4b. 合格 vs 非合格用户 (2026-12 规则)")
    qsc = S.run_qualification_scenarios(flat)
    print(f"  {'情景':<28}{'有效APY':>8}{'NFC':>10}{'净贡献':>10}{'说明'}")
    for s in qsc:
        sr = s["result"]
        print(f"  {s['label']:<28}{sr['user_apy']:>7.1%}{sr['net_financial_cost']:>+10,.0f}"
              f"{sr['net_contribution']:>+10,.0f}  {s['note'][:40]}")

    # ---------- 4b-2. 最伤路径专项：DD 免订阅拿 6% ----------
    hr("4b-2. 最伤路径专项 · 工资直存拿 6% 但零订阅")
    dd = S.dd_free_breakdown(flat)
    base, fre, dlt = dd["baseline"], dd["dd_free"], dd["delta"]
    print(f"  订阅基准(合格 6%)      净贡献 ${base['net_contribution']:>+9,.0f}")
    print(f"  DD免订阅(合格 6%)      净贡献 ${fre['net_contribution']:>+9,.0f}")
    print(f"  ─────────────────────────────────────────")
    print(f"  缺口归因（免订阅 − 订阅基准）:")
    print(f"    订阅收入    ${dlt['subscription']:>+9,.0f}   ← 唯一变化的收入项")
    print(f"    利息成本    ${dlt['net_financial_cost']:>+9,.0f}")
    print(f"    返现成本    ${-dlt['cashback_cost']:>+9,.0f}")
    print(f"    其他项合计  ${dlt['net_contribution']-dlt['subscription']:>+9,.0f}")
    print(f"    净贡献差额  ${dlt['net_contribution']:>+9,.0f}  (= 少收的 ${dd['subscription_lost']:,.0f} 订阅费)")
    print(f"  → 免订阅只砍掉收入，成本一分未减；这是单位经济最脆弱的路径")

    # ---------- 4c. 地理 / NY 零利率 ----------
    hr("4c. 地理情景 · NY 零利率")
    gsc = S.run_geo_scenarios(flat)
    print(f"  {'情景':<22}{'有效APY':>8}{'NFC':>10}{'净贡献':>10}")
    for s in gsc:
        sr = s["result"]
        print(f"  {s['label']:<22}{sr['user_apy']:>7.1%}{sr['net_financial_cost']:>+10,.0f}"
              f"{sr['net_contribution']:>+10,.0f}")
        if "NY" in s["key"]:
            print(f"      → {s['note']}")

    # ---------- 4d. 返现 / 订阅假设切换 ----------
    hr("4d. 返现与订阅假设敏感性")
    ssc = S.run_sensitivity_scenarios(flat)
    print(f"  {'情景':<28}{'CB':>6}{'Sub':>8}{'净贡献':>10}")
    for s in ssc:
        sr = s["result"]
        print(f"  {s['label']:<28}{sr['cashback_effective']:>5.1%}"
              f"{sr['subscription']:>8,.0f}{sr['net_contribution']:>+10,.0f}")

    # ---------- 5. 敏感性矩阵 ----------
    hr("5. Yield × Cashback 二维敏感性 (公司级 BE)")
    grid = S.sensitivity_grid(flat, metric="break_even_balance")
    cb_vals = grid["yield_values"] and grid["rows"][0]["cells"] and [c["cashback"] for c in grid["rows"][0]["cells"]]
    # 用 yield_values 列名 + cashback 列头
    header = "  " + "Yield↓ \\ CB→".ljust(14) + "".join(f"{cb:>10.1%}" for cb in [c["cashback"] for c in grid["rows"][0]["cells"]])
    print(header)
    for row in grid["rows"]:
        line = f"  {row['funding_yield']:<14.1%}"
        for c in row["cells"]:
            v = c["value"]
            line += f"{fmt_m(v):>10}"
        print(line)

    # ---------- 6. ROI 随 Yield 变化 ----------
    hr("6. Subsidy ROI 双口径 随 Yield 变化")
    roi_data = S.roi_by_yield(flat)
    print(f"  {'Yield':>8}{'利差':>8}{'窄口径':>10}{'全口径':>10}{'OptimalSub':>12}{'净贡献':>10}")
    for r2 in roi_data:
        print(f"  {r2['funding_yield']:>7.1%}{r2['net_spread']:>7.1%}"
              f"{E.fmt_ratio(r2['roi_narrow']) if r2['roi_narrow'] else '无解':>10}"
              f"{E.fmt_ratio(r2['roi_full']) if r2['roi_full'] else '无解':>10}"
              f"{E.fmt_money(r2['optimal_subsidized_balance']) if r2['optimal_subsidized_balance'] else '无解':>12}"
              f"{r2['net_contribution']:>+10,.0f}")

    # ---------- 7. 套利用户 ----------
    hr("7. 套利用户阶梯 ($10K / $100K / $1M 余额 + $0 消费)")
    arb = S.arbitrage_ladder(flat)
    for a in arb:
        print(f"  ${a['scenario_balance']:>9,}  净 {fmt_m(a['net_contribution'])}   "
              f"NFC {fmt_m(a['net_financial_cost'])}")

    # ---------- 8. 健康度自检 ----------
    hr("8. 健康度自检")
    if r["health"]:
        for w in r["health"]:
            print(f"  [{w['level'].upper():>8}] {w['code']:<24} {w['message']}")
    else:
        print("  ✓ 当前基线下无警示")

    # ---------- 8b. 双轨口径对照（v1.2.0 审查修正）----------
    hr("8b. 双轨口径对照 · report（冻结） vs strict（9 项修正）")
    strict_cfg = SE.load_strict(str(ROOT))
    strict_flat = SE.flatten_strict(strict_cfg)
    dv = SE.dual_view(flat, strict_flat)
    sr = dv["strict"]
    print("  说明：strict 参数均为 assumed 示意值，仅作结构化保守建模对照，非实际经营数据")
    # v1.2.1：标准化三口径对照——先给可比数字，再给混合口径 headline
    st = dv["standardized"]
    print("  ── 标准化三口径对照（同口径可比，v1.2.1）──")
    print(f"  {'对比口径':<26}{'report':>14}{'strict':>14}{'差额':>14}")
    for row in st["rows"]:
        print(f"  {row['caliber']:<26}{fmt_m(row['report']):>14}"
              f"{fmt_m(row['strict']):>14}{fmt_m(row['delta']):>14}")
    print(f"    现金对现金: strict 低 {fmt_m(st['cash_gap'])}；"
          f"综合对综合: strict 低 {fmt_m(st['strategic_gap'])}")
    print("  ── headline 差额（混合口径，不可当同口径误差）──")
    print(f"    净贡献差额 {fmt_m(dv['headline']['delta'])} = "
          f"{dv['headline']['delta_label']}")
    print(f"  {'Optimal Subsidized Bal':<26}{fmt_m(dv['headline']['osb_report']):>14}"
          f"{fmt_m(dv['headline']['osb_strict']):>14}{'期间对齐':>14}")
    print("  ── strict 净贡献 vs report 的差额归因（合计须等于 headline 差额）──")
    for k, v in sr["gap_items"].items():
        print(f"    {k:<32}{fmt_m(v):>12}")
    print(f"    {'合计':<32}{fmt_m(sr['gap_total']):>12}")
    print("  ── 三口径价值分列（修正问题5）──")
    print(f"    直接现金贡献        {fmt_m(sr['value']['direct_cash_contribution']):>12}  ← 现金口径净贡献，不含 eco")
    print(f"    间接生态价值        {fmt_m(sr['value']['indirect_eco_value']):>12}  ← 可归因部分，不可当现金")
    print(f"    综合战略价值        {fmt_m(sr['value']['strategic_value']):>12}  ← 现金 + 可归因生态")
    print("  ── NFC 资产负债表拆分（修正问题1）──")
    nf = sr["nfc"]
    print(f"    客户利息支出 {fmt_m(nf['interest_paid']):>10}  可投资 ${nf['investable_balance']:,.0f} "
          f"({nf['investable_ratio']:.0%})  资产收益 {fmt_m(nf['asset_return']):>10}")
    print(f"    银行分成 {fmt_m(nf['bank_share']):>10}  流动性 {fmt_m(nf['liquidity_cost']):>8}  "
          f"错配 {fmt_m(nf['maturity_mismatch_cost']):>8}  保险 {fmt_m(nf['deposit_insurance_cost']):>8}")
    print(f"    → strict NFC {fmt_m(nf['nfc_strict']):>10} vs report {fmt_m(nf['nfc_report']):>10} "
          f"(低估 {fmt_m(nf['delta']):>10})")
    ic = sr["ic"]
    print("  ── Interchange 交易驱动模型（Regulation II，v1.2.1）──")
    print(f"    Durbin 判定 {ic['regime']}  依据: 发行机构资产 ${ic['issuer_assets_billion_usd']:,.0f}B "
          f"vs 门槛 ${ic['exemption_threshold_billion_usd']:,.0f}B（非合作银行名）")
    print(f"    受限档每笔上限 ${ic['regulated_per_txn']:.3f} (=0.21+0.0005×${ic['avg_ticket']:.0f}"
          f"+${strict_flat['interchange.regulated_fraud_adjustment']:.2f} 反欺诈)  "
          f"笔数 {ic['txn_count']:,.0f} → gross {fmt_m(ic['used']['gross'])}")
    print(f"    退款 {fmt_m(ic['used']['refund'])}（按被退交易冲回）  拒付 {fmt_m(ic['used']['chargeback'])}"
          f"（{ic['used']['chargeback_cases']:.0f}笔×${strict_flat['interchange.chargeback_fee_per_case']:.0f}）"
          f"  分成后置 {fmt_m(ic['used']['partner_share_amount'])}")
    print(f"    → strict IC {fmt_m(ic['ic_strict'])} vs report {fmt_m(ic['ic_report'])} "
          f"(report 高估 {fmt_m(ic['delta'])})")

    # ---------- 8c. 订阅权益经济 + 用户群体模型（v1.3.0）----------
    hr("8c. 订阅权益经济 + 用户群体加权 · Subscription & Cohort Economics")
    cohort_cfg = CE.load_cohort(str(ROOT))
    cr = CE.run_cohorts(flat, strict_flat, cohort_cfg)
    cs = cr["summary"]
    print("  用户侧两类指标（v1.3.0 分离）：")
    print("    · 产品净惠  = X Money 相对市场的整体收益 − 订阅费（是否值得用 X Money）")
    print("    · 订阅增量  = 同资格非订阅对照下订阅带来的增量 − 订阅费（是否值得付费订阅）")
    print("  平台侧 IncrementalValue = 增量订阅 + 增量资金收益 + 增量IC − 增量利息 − 增量返现 − 增量运营")
    print(f"  {'类型':<22}{'人数':>9}{'产品净惠':>12}{'订阅增量':>12}{'平台增量':>12}{'全量贡献':>12}{'加权全量':>16}")
    def fmt_big(v):
        return f"{v/1e6:>+,.1f}M" if abs(v) >= 1e6 else f"{v:>+,.0f}"
    for x in cr["rows"]:
        print(f"  {x['label']:<22}{x['users']:>9,}{fmt_m(x['user']['net_benefit']):>12}"
              f"{fmt_m(x['subscription']['incremental_benefit']):>12}"
              f"{fmt_m(x['platform']['incremental_value']):>12}"
              f"{fmt_m(x['full']['net_contribution_strict']):>12}"
              f"{fmt_big(x['weighted']['full_contribution']):>16}")
    print(f"  {'─'*96}")
    print(f"  资金池总额 {fmt_big(cs['deposit_pool'])}  支付总额 {fmt_big(cs['payment_volume'])}  "
          f"总人数 {cs['total_users']:,}  户均余额 {fmt_m(cs['avg_balance_per_user'])}")
    print(f"  平台整体全量净贡献 {fmt_big(cs['full_total_contribution'])} "
          f"(人均 {fmt_m(cs['full_per_user'])}) → "
          f"{'盈利' if cs['profitable'] else '亏损（示意参数下）'}")
    print(f"  权益激励增量总价值 {fmt_big(cs['incremental_total_value'])} "
          f"(人均 {fmt_m(cs['incremental_per_user'])})")
    print(f"  产品口径净实惠合计 {fmt_big(cs['user_net_benefit_total'])} ← X Money vs 市场（非订阅增量口径）")
    print("  注：D 类（DD 免订阅拿 6%）用户净惠最高却零订阅费——最伤路径在群体层面被放大。")
    print("  五类用户参数均为 assumed 示意值，整体盈亏仅为结构性演示，非 X Money 实际经营结论。")

    # ---------- 8c-2. 盈亏平衡点 / 付费免费对照 / 激励有效性 / 规模效应 ----------
    hr("8c-2. 盈亏平衡点 · 付费/免费对照 · 激励有效性 · 规模效应（v1.2.4 引入 / v1.3.0 沿用）")
    be = cr["break_even"]
    print(f"  {'类型':<22}{'市场APY临界':>14}{'市场返现临界':>14}{'产品订阅费临界':>16}{'平台可承受APY':>16}")
    for x in be:
        f = lambda v: "—" if v is None else f"{v*100:>13.2f}%"
        f_fee = lambda v: f"{v:>15,.0f}"
        print(f"  {x['cohort']:<22}{f(x['break_even_market_apy']):>14}"
              f"{f(x['break_even_market_cashback']):>14}"
              f"{f_fee(x['break_even_subscription_fee']):>16}"
              f"{f(x['platform_break_even_apy']):>16}")
    print("  注：临界值高于当前市场价格/订阅费时用户仍有净惠；平台可承受 APY 为增量价值归零的顶格利率。")
    pv = cr["paid_vs_free"]
    print(f"  付费 vs 免费：付费 {pv['paid']['users']:,} 人 人均全量 {fmt_m(pv['paid']['full_per_user'])} / "
          f"免费 {pv['free']['users']:,} 人 人均全量 {fmt_m(pv['free']['full_per_user'])}")
    dd = pv.get("dd_vs_paid_high_balance")
    if dd:
        print(f"  同余额对照：A 付费 {fmt_m(dd['paid_full_per_user'])} vs D 免订阅 {fmt_m(dd['dd_full_per_user'])}"
              f" → {'D 更差' if dd['dd_worse'] else 'D 不差'}")
    print(f"  {pv['note']}")
    ie = cr["incentive_effectiveness"]
    print(f"  激励有效性：高APY带来资金沉淀 {fmt_m(ie['incremental_deposit_pool'])} "
          f"({'是' if ie['apy_drives_deposits'] else '否'})；"
          f"返现带来消费增量 {fmt_m(ie['incremental_payment_volume'])} "
          f"({'是' if ie['cashback_drives_spend'] else '否'})；"
          f"付费订阅值得（订阅增量口径）{ie['paid_cohorts_covered']}/{ie['paid_cohorts_total']}；"
          f"X Money 整体划算（产品口径）{ie['product_worth_cohorts']}/{ie['total_cohorts']}")
    sc = cr["scale_effect"]
    print(f"  规模效应（固定成本 {fmt_m(sc['fixed_cost'])}）："
          + " → ".join(f"{p['scale']}x 人均 {fmt_m(p['full_per_user'])}" for p in sc["points"])
          + f" → {'正向' if sc['positive_scale_effect'] else '无正向'}")
    print(f"  {sc['note']}")

    # ---------- 8c-3. v1.3.0 三层法规与返现负债 ----------
    hr("8c-3. Interchange 三层判断 · Cashback 负债分列（v1.3.0）")
    ic3 = sr["ic"]
    print(f"  Issuer      资产 ${ic3['issuer_assets_billion_usd']:,.0f}B vs 门槛 "
          f"${ic3['exemption_threshold_billion_usd']:,.0f}B → covered={ic3['issuer_level']['covered_by_asset_size']}")
    print(f"  Card/Program 项目={ic3['program_level']['card_program']} 依据="
          f"{ic3['program_level']['statutory_exemption']} → 法定豁免={ic3['program_level']['statutory_exempt']}")
    print(f"  Transaction 类别={ic3['transaction_level']['txn_category']} 费率调整="
          f"${ic3['transaction_level']['network_rate_adjustment']:+.3f} → 实际网络费率 "
          f"${ic3['regulated_network_per_txn']:.3f} / 监管上限 ${ic3['regulated_cap_per_txn']:.3f}")
    cb3 = sr["cb"]
    print(f"  Cashback    Earned负债 {fmt_m(cb3['earned_liability'])} / Cash Redeemed "
          f"{fmt_m(cb3['cash_redeemed'])} / Expired {fmt_m(cb3['expired_liability'])} / "
          f"Reversed {fmt_m(cb3['reversed_amount'])} / Capped {fmt_m(cb3['capped_amount'])}")
    print(f"             现金成本 {fmt_m(cb3['cash_cost'])}；负债余额 {fmt_m(cb3['liability_balance'])}"
          f"（恒等式 {'成立' if cb3['liability_identity_ok'] else '不成立'}）")
    print("  注：法定豁免必须「法律依据 + 具体卡片/项目」匹配；交易类别只影响费率，不触发豁免。")

    # ---------- 9. 回归断言 ----------
    hr("9. 回归校验 (与 v1.2.0 report 基线期望值对比)")
    if args.no_assert:
        print("  [SKIP] --no-assert")
        return 0
    if args.csv:
        print("  [SKIP] 观测模式（--csv）已覆盖参数，基线期望值不再适用；")
        print("         如需校验基线请去掉 --csv，或显式加 --no-assert 静默跳过。")
        return 0

    fails = []
    n_checks = 0

    def chk(label, actual, expected, tol):
        nonlocal n_checks
        n_checks += 1
        ok = abs(actual - expected) <= tol
        mark = "OK  " if ok else "FAIL"
        print(f"  [{mark}] {label:<48} 实测 {actual:>+12,.2f}  期望 {expected:>+12,.2f} ±{tol}")
        if not ok:
            fails.append(label)

    # 4 情景基线（v1.1.0：premium=$360，scenarios 仍覆盖 CB 到 3%/1%）
    by_name = {s["key"]: s["result"] for s in scs}
    # 净贡献 = 旧值 -35（因 premium 从 395→360）
    chk("情景 A: 5%/0.5%/3%   → -190", by_name["A"]["net_contribution"], -190, 2)
    chk("情景 B: 4%/0.5%/3%   → -290", by_name["B"]["net_contribution"], -290, 2)
    chk("情景 C: 4%/1.1%/3%   → -170", by_name["C"]["net_contribution"], -170, 2)
    chk("情景 D: 4%/1.1%/1%   → +230", by_name["D"]["net_contribution"], 230, 2)

    # ROI 双口径（基准点使用新 cashback_effective=2%）
    chk("ROI 1年窄口径 (基准 ~1.42×)", r["subsidy_roi_narrow"], 1.42, 0.05)
    chk("ROI 全口径   (基准 ~0.44×)", r["subsidy_roi_full"], 0.44, 0.03)

    # 用户覆盖点 $360 / 6% = $6,000
    chk("用户覆盖点 (Premium $360 / 6%)", r["premium_coverage_point"], 6000, 10)

    # 公司级 BE 在情景 D 下（新 premium + CB=1% + 豁免 IC）≈ $21,500
    chk("公司级 BE (情景 D)", by_name["D"]["break_even_balance"], 21500, 100)

    # Optimal Subsidized Balance 情景 B 仍 ≈ $8,500（与 premium 无关）
    chk("Optimal Subsidized Balance (B: ~$8,500)", r["optimal_subsidized_balance"], 8500, 100)

    # 套利阶梯（eco_value=0；高余额触发分层 APY）
    by_bal = {a["scenario_balance"]: a for a in arb}
    chk("套利 $10K 用户年度净", by_bal[10000]["net_contribution"], 110, 5)
    chk("套利 $100K 用户年度净", by_bal[100000]["net_contribution"], -1690, 5)
    chk("套利 $1M 用户年度净 (分层APY)", by_bal[1000000]["net_contribution"], -2690, 5)

    if fails:
        print(f"\n  ✗ {len(fails)} 项断言失败: {fails}")
        return 1
    print(f"\n  ✓ 全部 {n_checks} 项期望值命中。report 口径已对齐 v1.2.0（冻结不变）；strict 口径承载 9 项审查修正，见第 8b 节。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
