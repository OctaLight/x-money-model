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
        rows = I.read_observations(str(csv_path))
        if rows:
            val_issues = I.validate_observations(rows)
            if val_issues:
                print("\n[CSV WARN]")
                for i in val_issues:
                    print("  -", i)
            base_flat = dict(flat)          # 未覆盖基线：时间序列的起点
            latest = I.latest(rows)
            # 应用 override：跳过元字段
            overrides = {k: v for k, v in latest.items()
                         if k not in ("as_of", "source", "confidence", "note")}
            overrides["source"] = latest.get("source", "")
            unknown_cols = P.unknown_override_columns(overrides)
            if unknown_cols:
                print(f"\n[WARN] {len(unknown_cols)} 个 CSV 列无参数映射，将被忽略: "
                      f"{', '.join(unknown_cols)}")
            updated, log = P.apply_overrides(cfg, overrides)
            flat = P.flatten(updated)
            print(f"\n[OBS] 已应用 {latest.get('as_of')} 观测 (source={latest.get('source')})")
            if log:
                print(f"      覆盖 {len(log)} 项:")
                for e in log:
                    print(f"        · {e['field']}: {e['old']} → {e['new']}")
            diffs = I.diff(rows)
            if diffs:
                last = diffs[-1]
                print(f"\n[DIFF] {last['from_date']} → {last['to_date']} 的字段变化:")
                for k, v in last["changed"].items():
                    print(f"        · {k}: {v['from']} → {v['to']}")
            # 时间序列：每个观测点基于基线独立覆盖，展示关键指标演化
            ts = S.time_series(base_flat, rows)
            if ts:
                print("\n[TS] 观测时间序列（关键指标演化，各点独立覆盖基线）:")
                print(f"  {'as_of':<12}{'净贡献':>10}{'NFC':>10}{'覆盖点':>10}{'公司级BE':>12}")
                for t in ts:
                    tr = t["result"]
                    be = tr.get("break_even_balance")
                    print(f"  {t['as_of']:<12}{tr['net_contribution']:>+10,.0f}"
                          f"{tr['net_financial_cost']:>+10,.0f}"
                          f"{tr['premium_coverage_point']:>10,.0f}{fmt_m(be):>12}")

    # ---------- 1. 默认情景基线（v1.2 校准假设）----------
    r = E.compute_point(flat)
    hr("1. 单用户年度经济模型（情景 B · v1.2 基准）")
    print(f"  用户 APY        : {E.fmt_pct(flat['product.user_apy'])}")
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
    print(f"  用户覆盖点  $395 / 6% APY              : ${r['premium_coverage_point']:,.0f}")
    print(f"  Premium 档覆盖点  $96 / 6%            : ${flat['product.premium_tier_fee']/flat['product.user_apy']:,.0f}")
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

    # ---------- 9. 回归断言 ----------
    hr("9. 回归校验 (与报告 v1.2 期望值对比)")
    if args.no_assert:
        print("  [SKIP] --no-assert")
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

    # 4 情景基线
    by_name = {s["key"]: s["result"] for s in scs}
    chk("情景 A: 5%/0.5%/3%   → -155", by_name["A"]["net_contribution"], -155, 1)
    chk("情景 B: 4%/0.5%/3%   → -255", by_name["B"]["net_contribution"], -255, 1)
    chk("情景 C: 4%/1.1%/3%   → -135", by_name["C"]["net_contribution"], -135, 1)
    chk("情景 D: 4%/1.1%/1%   → +265", by_name["D"]["net_contribution"], 265, 1)

    # ROI 双口径
    chk("ROI 1年窄口径 (情景 B 1.42×)", r["subsidy_roi_narrow"], 1.42, 0.05)
    chk("ROI 全口径   (情景 B 0.33×)", r["subsidy_roi_full"], 0.33, 0.02)

    # 用户覆盖点 $6,583
    chk("用户覆盖点 (Premium+ $395 / 6%)", r["premium_coverage_point"], 6583, 10)

    # 公司级 BE 在情景 D 下 = $23,250
    chk("公司级 BE (情景 D: $23,250)", by_name["D"]["break_even_balance"], 23250, 50)

    # Optimal Subsidized Balance 情景 B = $8,500
    chk("Optimal Subsidized Balance (B: ~$8,500)", r["optimal_subsidized_balance"], 8500, 100)

    # 套利阶梯（eco_value=0，订阅收入 = $345）
    by_bal = {a["scenario_balance"]: a for a in arb}
    chk("套利 $10K 用户年度净", by_bal[10000]["net_contribution"], 145, 5)
    chk("套利 $100K 用户年度净 (报告 -$1,655)", by_bal[100000]["net_contribution"], -1655, 5)
    chk("套利 $1M 用户年度净", by_bal[1000000]["net_contribution"], -19655, 5)

    if fails:
        print(f"\n  ✗ {len(fails)} 项断言失败: {fails}")
        return 1
    print(f"\n  ✓ 全部 {n_checks} 项期望值命中。模型与报告 v1.2 一致。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
