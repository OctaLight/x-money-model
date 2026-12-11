#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""模型输出 → 自包含 HTML 报告（无外部依赖）

用法：
    python export_html.py                       # 用默认 baseline
    python export_html.py --csv data/xxx.csv     # 用观测数据
    python export_html.py --out report.html      # 指定输出路径

输出是单文件 HTML，可在任意浏览器打开、转发、上传。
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


def html_escape(s) -> str:
    return (str(s).replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;"))


def fmt_money(v) -> str:
    if v is None:
        return '<span class="nil">无解</span>'
    if v < 0:
        return f'<span class="neg">${-v:,.0f}</span>'
    return f"${v:,.0f}"


def fmt_pct(v, d=2) -> str:
    if v is None:
        return '<span class="nil">无解</span>'
    return f"{v*100:.{d}f}%"


def fmt_ratio(v, d=2) -> str:
    if v is None:
        return '<span class="nil">无解</span>'
    return f"{v:.{d}f}×"


def render(flat: dict, scs, grid, roi, arb, health, meta: dict) -> str:
    r = E.compute_point(flat)
    css = """
    :root { --bg:#f8f9fa; --fg:#1a1a1a; --muted:#666; --line:#e2e6ea;
            --accent:#3b82f6; --neg:#dc2626; --pos:#16a34a; --warn:#d97706; }
    * { box-sizing: border-box; }
    body { margin:0; padding:32px; background:var(--bg); color:var(--fg);
           font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,
           "PingFang SC","Microsoft Yahei",sans-serif; font-size:14px; line-height:1.6; }
    .wrap { max-width:980px; margin:0 auto; background:white; padding:36px;
            border-radius:12px; box-shadow:0 1px 3px rgba(0,0,0,0.06); }
    h1 { margin:0 0 4px; font-size:28px; }
    h2 { margin:36px 0 16px; font-size:18px; padding-bottom:8px;
         border-bottom:2px solid var(--line); }
    h3 { margin:24px 0 12px; font-size:15px; color:#374151; }
    .meta { color:var(--muted); font-size:12px; margin-bottom:8px; }
    table { width:100%; border-collapse:collapse; margin:12px 0; font-size:13px; }
    th, td { padding:8px 12px; text-align:right; border-bottom:1px solid var(--line); }
    th:first-child, td:first-child { text-align:left; }
    thead th { background:#f1f5f9; font-weight:600; color:#475569; }
    .neg { color:var(--neg); font-weight:600; }
    .pos { color:var(--pos); font-weight:600; }
    .nil { color:var(--muted); font-style:italic; }
    .badge { display:inline-block; padding:2px 8px; border-radius:4px;
             font-size:11px; font-weight:600; }
    .badge-c { background:#fee2e2; color:var(--neg); }
    .badge-h { background:#ffedd5; color:var(--warn); }
    .badge-m { background:#fef3c7; color:#a16207; }
    .badge-l { background:#e0f2fe; color:#0369a1; }
    .footnote { font-size:11px; color:var(--muted); margin-top:8px; }
    .grid2 { display:grid; grid-template-columns:1fr 1fr; gap:16px; }
    .box { background:#f8fafc; border:1px solid var(--line); border-radius:8px;
           padding:16px; }
    .kpi { font-size:24px; font-weight:700; margin:4px 0; }
    .kpi-label { font-size:11px; color:var(--muted); text-transform:uppercase;
                 letter-spacing:0.05em; }
    code { background:#f1f5f9; padding:1px 6px; border-radius:3px; font-size:12px; }
    .formula { font-family:"JetBrains Mono",monospace; background:#f8fafc;
               border:1px solid var(--line); padding:12px 16px; border-radius:6px;
               margin:8px 0; font-size:13px; }
    """
    body = []
    body.append(f'<div class="wrap">')
    body.append(f'<h1>X Money 单位经济模型 — 输出报告</h1>')
    body.append(f'<div class="meta">模型 v{meta["version"]} · 校准 {meta["calibrated_against"]}'
                f' · 生成时间 {meta["generated_at"]}</div>')

    # KPI 行（v1.2.1：明确标注 report 口径，strict 结果见 7b 节）
    body.append('<div class="footnote" style="margin:-4px 0 10px">以下 KPI 均为 <b>report 口径</b>（冻结基线，含全量订阅与 Eco）；strict 口径见第 7b 节双轨对照。</div>')
    body.append('<div class="grid2">')
    body.append('<div class="box"><div class="kpi-label">基线情景 净贡献（report）</div>'
                f'<div class="kpi">{fmt_money(r["net_contribution"])}</div>'
                f'<div class="footnote">Premium ${flat["product.premium_annual_fee"]:,.0f} − 净息差 − Cashback + IC − Ops</div></div>')
    body.append('<div class="box"><div class="kpi-label">全口径 Subsidy ROI</div>'
                f'<div class="kpi">{fmt_ratio(r["subsidy_roi_full"])}</div>'
                '<div class="footnote">ann LTV ÷ (NFC + Cashback + Ops)。&lt; 1 即补贴换不回 1 美元</div></div>')
    body.append('<div class="box"><div class="kpi-label">可承受返现率上限</div>'
                f'<div class="kpi">{fmt_pct(r["affordable_cashback_rate"])}</div>'
                f'<div class="footnote">当前 {fmt_pct(flat["product.cashback_nominal"])} 名义 / {fmt_pct(flat["product.cashback_effective"])} 生效 vs 上限。缺口 <code>cashback_headroom</code></div></div>')
    body.append('<div class="box"><div class="kpi-label">公司级均衡余额</div>'
                f'<div class="kpi">{fmt_money(r["break_even_balance"])}</div>'
                '<div class="footnote">非余额净收益 ÷ (APY − Funding)。&lt; 0 时无解</div></div>')
    body.append('</div>')

    # 单用户年度经济模型
    body.append('<h2>1 · 单用户年度经济模型</h2>')
    body.append('<table><thead><tr><th>项目</th><th>金额</th><th>备注</th></tr></thead><tbody>')
    rows = [
        ("Premium 收入",       r["subscription"],        "订阅"),
        ("净金融成本",          -r["net_financial_cost"], f"利差 {fmt_pct(r['net_spread'])}"),
        ("Interchange 收入",    r["interchange_revenue"],  f"费率 {fmt_pct(r['interchange_rate'])}"),
        ("Cashback 成本",      -r["cashback_cost"],       f"生效 {fmt_pct(r['cashback_effective'])}"),
        ("Ops 成本",           -r["ops_cost"],            "运营/银行"),
        ("Risk 成本",          -r["risk_cost"],            "风控/欺诈（当前为 0，可升级）"),
        ("Eco 价值(非现金)",    r["eco_value"],            "Creator / Ads 增量"),
    ]
    for name, amt, note in rows:
        cls = "neg" if amt < 0 else ""
        body.append(f'<tr><td>{name}</td><td class="{cls}">{fmt_money(amt)}</td><td>{note}</td></tr>')
    body.append(f'<tr style="font-weight:600;background:#f8fafc">'
                f'<td>年度净贡献</td><td>{fmt_money(r["net_contribution"])}</td>'
                f'<td>含 Eco 价值</td></tr>')
    body.append('</tbody></table>')

    # 公式索引
    body.append('<h2>2 · 公式索引（与报告 v1.2 一致）</h2>')
    body.append('<h3>5.3 净金融成本</h3>')
    body.append('<div class="formula">NFC = balance × (APY − Funding Yield) '
                f'= {flat["behavior.avg_balance"]:,.0f} × {fmt_pct(r["net_spread"])} '
                f'= {fmt_money(r["net_financial_cost"])}</div>')
    body.append('<h3>5.7 公司级均衡余额（v1.2 修正）</h3>')
    body.append('<div class="formula">BE_company = (Subscription + IC + Eco − Cashback − Ops − Risk) '
                '÷ (APY − Funding Yield)</div>')
    body.append('<div class="footnote">原报告写 $825÷1% = $8,250 是 10 倍算术错误，'
                '且分子来源不明。本模型要求 non_balance_net &gt; 0 才存在正 BE，否则判定无解。</div>')
    body.append('<h3>8.4 用户覆盖点（订阅）</h3>')
    body.append('<div class="formula">BE_user = Subscription ÷ APY '
                f'= {flat["product.premium_annual_fee"]:.0f} ÷ {flat["product.user_apy"]:.2%} '
                f'= {fmt_money(r["premium_coverage_point"])}</div>')
    body.append('<h3>8.5 Subsidy ROI 双口径</h3>')
    body.append('<div class="formula">ROI_narrow = ann Inc LTV ÷ NFC = '
                f'{flat["value.ltv_incremental_3y"]:.0f}/{flat["product.ltv_horizon_years"]} '
                f'÷ {fmt_money(r["net_financial_cost"])} = {fmt_ratio(r["subsidy_roi_narrow"])}</div>')
    body.append('<div class="formula">ROI_full = ann Inc LTV ÷ (NFC + Cashback + Ops) = '
                f'{fmt_ratio(r["subsidy_roi_full"])}</div>')

    # 四情景
    body.append('<h2>3 · 四情景横向对比 (5.2)</h2>')
    body.append('<table><thead><tr><th>情景</th><th>Yield</th><th>IC</th>'
                '<th>Cashback</th><th>NFC</th><th>净贡献</th></tr></thead><tbody>')
    for s in scs:
        sr = s["result"]
        cls = "neg" if sr["net_contribution"] < 0 else "pos"
        body.append(f'<tr><td>{s["label"]}<div style="font-size:11px;color:var(--muted)">'
                    f'{s["note"]}</div></td>'
                    f'<td>{fmt_pct(sr["funding_yield"],1)}</td>'
                    f'<td>{fmt_pct(sr["interchange_rate"],1)}</td>'
                    f'<td>{fmt_pct(sr["cashback_effective"],1)}</td>'
                    f'<td>{fmt_money(sr["net_financial_cost"])}</td>'
                    f'<td class="{cls}">{fmt_money(sr["net_contribution"])}</td></tr>')
    body.append('</tbody></table>')

    # 最伤路径：DD 免订阅拿 6%
    dd = S.dd_free_breakdown(flat)
    dbase, dfree, ddelta = dd["baseline"], dd["dd_free"], dd["delta"]
    body.append('<h2>3b · 最伤路径：工资直存拿 6% 但零订阅</h2>')
    body.append('<div class="formula">同样是合格用户（6% 分层、返现 2%、成本相同），'
                '唯一差别是订阅费：订阅 $360 vs DD 免订阅 $0。</div>')
    body.append('<table><thead><tr><th>路径</th><th>订阅收入</th><th>净金融成本</th>'
                '<th>返现成本</th><th>净贡献</th></tr></thead><tbody>')
    body.append(f'<tr><td>订阅基准（合格 6%）</td>'
                f'<td>{fmt_money(dbase["subscription"])}</td>'
                f'<td>{fmt_money(dbase["net_financial_cost"])}</td>'
                f'<td>{fmt_money(dbase["cashback_cost"])}</td>'
                f'<td class="neg">{fmt_money(dbase["net_contribution"])}</td></tr>')
    body.append(f'<tr><td>DD 免订阅（合格 6%）</td>'
                f'<td>{fmt_money(dfree["subscription"])}</td>'
                f'<td>{fmt_money(dfree["net_financial_cost"])}</td>'
                f'<td>{fmt_money(dfree["cashback_cost"])}</td>'
                f'<td class="neg">{fmt_money(dfree["net_contribution"])}</td></tr>')
    body.append(f'<tr><td><b>差额（免订阅 − 订阅）</b></td>'
                f'<td class="neg">{fmt_money(ddelta["subscription"])}</td>'
                f'<td>{fmt_money(ddelta["net_financial_cost"])}</td>'
                f'<td>{fmt_money(ddelta["cashback_cost"])}</td>'
                f'<td class="neg"><b>{fmt_money(ddelta["net_contribution"])}</b></td></tr>')
    body.append('</tbody></table>')
    body.append(f'<div class="footnote">净贡献差额 {fmt_money(ddelta["net_contribution"])} '
                f'精确等于少收的 {fmt_money(dd["subscription_lost"])} 订阅费；'
                '利息、返现、运营成本一分未减。这是单位经济最脆弱的路径。</div>')

    # 敏感性矩阵
    body.append('<h2>4 · Yield × Cashback 二维敏感性（公司级 BE）</h2>')
    body.append('<table><thead><tr><th>Yield ↓ \\ CB →</th>')
    for c in grid["rows"][0]["cells"]:
        body.append(f'<th>{fmt_pct(c["cashback"],1)}</th>')
    body.append('</tr></thead><tbody>')
    for row in grid["rows"]:
        body.append(f'<tr><td><b>{fmt_pct(row["funding_yield"],1)}</b></td>')
        for c in row["cells"]:
            body.append(f'<td>{fmt_money(c["value"])}</td>')
        body.append('</tr>')
    body.append('</tbody></table>')
    body.append('<div class="footnote">空单元格 = 该参数组合下 non_balance_net 为负，公司级 BE 无解</div>')

    # ROI 随 Yield
    body.append('<h2>5 · Subsidy ROI 随 Yield 变化</h2>')
    body.append('<table><thead><tr><th>Yield</th><th>利差</th><th>窄口径 ROI</th>'
                '<th>全口径 ROI</th><th>Optimal Sub Balance</th><th>净贡献</th></tr></thead><tbody>')
    for x in roi:
        cls = "neg" if x["net_contribution"] < 0 else "pos"
        body.append(f'<tr><td>{fmt_pct(x["funding_yield"],1)}</td>'
                    f'<td>{fmt_pct(x["net_spread"],1)}</td>'
                    f'<td>{fmt_ratio(x["roi_narrow"])}</td>'
                    f'<td>{fmt_ratio(x["roi_full"])}</td>'
                    f'<td>{fmt_money(x["optimal_subsidized_balance"])}</td>'
                    f'<td class="{cls}">{fmt_money(x["net_contribution"])}</td></tr>')
    body.append('</tbody></table>')

    # 套利阶梯
    body.append('<h2>6 · 套利用户阶梯（eco_value=0）</h2>')
    body.append('<table><thead><tr><th>余额</th><th>NFC</th><th>净贡献</th>'
                '<th>解读</th></tr></thead><tbody>')
    for a in arb:
        bal = a["scenario_balance"]
        nfc = a["net_financial_cost"]
        net = a["net_contribution"]
        if net > 0:
            verdict = "Premium 收入盖过息差，无套利风险"
        elif bal <= 10_000:
            verdict = "小户套利空间小，监控成本不高"
        elif bal <= 100_000:
            verdict = "中等套利，明显亏损"
        else:
            verdict = "大户套利，必须风控（余额上限 / MCC 排除）"
        net_class = "pos" if net > 0 else "neg"
        body.append(f'<tr><td>${bal:,.0f}</td>'
                    f'<td>{fmt_money(nfc)}</td>'
                    f'<td class="{net_class}">{fmt_money(net)}</td>'
                    f'<td>{verdict}</td></tr>')
    body.append('</tbody></table>')

    # 健康度自检
    body.append('<h2>7 · 模型健康度自检</h2>')
    if health:
        body.append('<table><thead><tr><th>级别</th><th>代码</th><th>说明</th></tr></thead><tbody>')
        for w in health:
            cls = f"badge-{w['level'][0]}" if w['level'] != 'critical' else "badge-c"
            body.append(f'<tr><td><span class="badge {cls}">{w["level"].upper()}</span></td>'
                        f'<td><code>{w["code"]}</code></td><td>{w["message"]}</td></tr>')
        body.append('</tbody></table>')
    else:
        body.append('<p class="footnote">当前基线无警示 ✓</p>')

    # 双轨口径对照（v1.2.0 审查修正）
    strict_cfg = SE.load_strict(str(ROOT))
    strict_flat = SE.flatten_strict(strict_cfg)
    dv = SE.dual_view(flat, strict_flat)
    sr = dv["strict"]
    body.append('<h2>7b · 双轨口径对照：report（冻结） vs strict（9 项修正）</h2>')
    body.append('<p class="footnote">report 口径复现报告 v1.2，保持不变；strict 口径承载 2026-12-11 审查的 9 项修正。'
                'strict 参数均为 assumed 示意值，仅作结构化保守建模对照，非实际经营数据。</p>')
    # v1.2.1：标准化三口径对照（解决 headline 混合口径不可比）
    st = dv["standardized"]
    body.append('<h3>标准化三口径对照（同口径可比）</h3>')
    body.append('<table><thead><tr><th>对比口径</th><th>report</th><th>strict</th><th>差额</th></tr></thead><tbody>')
    for row in st["rows"]:
        cls = "neg" if row["delta"] < 0 else "pos"
        body.append(f'<tr><td>{row["caliber"]}</td><td>{fmt_money(row["report"])}</td>'
                    f'<td>{fmt_money(row["strict"])}</td>'
                    f'<td class="{cls}">{fmt_money(row["delta"])}</td></tr>')
    body.append('</tbody></table>')
    body.append(f'<p class="footnote">现金对现金：strict 低 {fmt_money(st["cash_gap"])}；'
                f'综合对综合：strict 低 {fmt_money(st["strategic_gap"])}。'
                f'下方 headline 差额 {fmt_money(dv["headline"]["delta"])} 是 <b>strict 现金净贡献 − report 综合净贡献</b>'
                f'（混合口径，不可直接当同口径模型误差）。</p>')
    body.append('<table><thead><tr><th>指标</th><th>report 口径</th><th>strict 口径</th><th>差额</th></tr></thead><tbody>')
    body.append(f'<tr><td>年度净贡献（现金口径）</td><td>{fmt_money(dv["headline"]["net_contribution_report"])}</td>'
                f'<td>{fmt_money(dv["headline"]["net_contribution_strict"])}</td>'
                f'<td class="neg">{fmt_money(dv["headline"]["delta"])}</td></tr>')
    body.append(f'<tr><td>Optimal Subsidized Balance</td><td>{fmt_money(dv["headline"]["osb_report"])}</td>'
                f'<td>{fmt_money(dv["headline"]["osb_strict"])}</td>'
                f'<td>分子分母同为 3 年</td></tr>')
    body.append('</tbody></table>')
    body.append('<h3>9 项修正落点</h3>')
    body.append('<table><thead><tr><th>审查问题</th><th>report 口径</th><th>strict 口径</th></tr></thead><tbody>')
    nf, ic, cb, sub = sr["nfc"], sr["ic"], sr["cb"], sr["subscription"]
    fixes = [
        ("1 · NFC 资金成本", fmt_money(nf["nfc_report"]),
         f'{fmt_money(nf["nfc_strict"])}（利息{fmt_money(nf["interest_paid"])}−资产收益{fmt_money(nf["asset_return"])}'
         f'+银行分成{fmt_money(nf["bank_share"])}+附加{fmt_money(nf["ancillary_total"])}）'),
        ("2 · IC 交换费", fmt_money(ic["ic_report"]),
         f'{fmt_money(ic["ic_strict"])}（Reg II 每笔 0.21+0.0005×金额+反欺诈；受限/豁免按发行机构资产判定；'
         f'退款/拒付按网络结算冲回；分成后置）'),
        ("3 · 返现成本", fmt_money(cb["cashback_report"]),
         f'{fmt_money(cb["cashback_strict"])}（有效费率 {fmt_pct(cb["effective_rate_strict"])}；合格×名义×领取×类别）'),
        ("4 · 订阅归因", f'{fmt_money(sub["total_subscription"])} 全额',
         f'增量仅 {fmt_money(sub["incremental_subscription"])}（{fmt_pct(sub["incremental_ratio"],0)}）'),
        ("5 · 生态价值", "eco 计入净贡献", "三口径分列：现金 / 间接生态 / 综合战略"),
    ]
    for name, rep, st in fixes:
        body.append(f'<tr><td>{name}</td><td>{rep}</td><td>{st}</td></tr>')
    body.append('</tbody></table>')
    body.append('<h3>strict 三口径价值分列（修正问题5）</h3>')
    body.append('<table><thead><tr><th>口径</th><th>金额</th><th>含义</th></tr></thead><tbody>')
    body.append(f'<tr><td>直接现金贡献</td><td>{fmt_money(sr["value"]["direct_cash_contribution"])}</td>'
                '<td>现金口径净贡献，不含 eco</td></tr>')
    body.append(f'<tr><td>间接生态价值</td><td>{fmt_money(sr["value"]["indirect_eco_value"])}</td>'
                '<td>可归因部分，不可当现金</td></tr>')
    body.append(f'<tr><td>综合战略价值</td><td>{fmt_money(sr["value"]["strategic_value"])}</td>'
                '<td>现金 + 可归因生态</td></tr>')
    body.append('</tbody></table>')
    body.append('<h3>strict vs report 差额归因（恒等式：合计 = 五项之和）</h3>')
    body.append('<table><thead><tr><th>归因项</th><th>金额</th></tr></thead><tbody>')
    labels = {
        "nfc_understatement": "NFC 资金成本低估",
        "ic_overstatement_vs_report": "IC 交换费高估",
        "cb_understatement": "返现成本低估",
        "subscription_attribution": "订阅非增量部分",
        "eco_excluded": "eco 剔出现金口径",
    }
    for k, v in sr["gap_items"].items():
        body.append(f'<tr><td>{labels.get(k,k)}</td><td class="neg">{fmt_money(v)}</td></tr>')
    body.append(f'<tr style="font-weight:600;background:#f8fafc"><td>合计</td>'
                f'<td class="neg">{fmt_money(sr["gap_total"])}</td></tr>')
    body.append('</tbody></table>')

    # 7c · 订阅权益经济 + 用户群体模型（v1.2.3 P2）
    cohort_cfg = CE.load_cohort(str(ROOT))
    cr = CE.run_cohorts(flat, strict_flat, cohort_cfg)
    cs = cr["summary"]
    body.append('<h2>7c · 订阅权益经济 + 用户群体加权（v1.3.0）</h2>')
    body.append('<p class="footnote">回答商业闭环：平台用 6% APY + Cashback 换取订阅、余额沉淀与消费，'
                '最终能否整体盈利？v1.3.0 起用户侧分为<b>产品净惠</b>（X Money vs 市场）与'
                '<b>订阅增量</b>（同资格非订阅对照，仅计订阅专属利率/返现档 − 订阅费）；'
                'D 类工资直存即可拿 6%，不计入订阅价值。平台侧 IncrementalValue = '
                '增量订阅+增量资金收益+增量IC−增量利息−增量返现−增量运营。五类用户均为示意值。</p>')
    body.append('<table><thead><tr><th>类型</th><th>人数</th><th>余额</th><th>消费</th>'
                '<th>产品净惠</th><th>订阅增量</th><th>平台增量价值</th><th>全量贡献/人</th><th>加权全量贡献</th></tr></thead><tbody>')
    for x in cr["rows"]:
        w = x["weighted"]
        sub = x["subscription"]
        body.append(f'<tr><td>{x["label"]}</td><td>{x["users"]:,}</td>'
                    f'<td>{fmt_money(x["platform"]["balance"])}</td>'
                    f'<td>{fmt_money(x["platform"]["spend"])}</td>'
                    f'<td>{fmt_money(x["user"]["net_benefit"])}</td>'
                    f'<td class="{"" if sub["incremental_benefit"]>=0 else "neg"}">{fmt_money(sub["incremental_benefit"])}</td>'
                    f'<td class="{"" if x["platform"]["incremental_value"]>=0 else "neg"}">{fmt_money(x["platform"]["incremental_value"])}</td>'
                    f'<td class="neg">{fmt_money(x["full"]["net_contribution_strict"])}</td>'
                    f'<td class="neg">{fmt_money(w["full_contribution"])}</td></tr>')
    body.append('</tbody></table>')
    body.append('<table><thead><tr><th>群体汇总指标</th><th>数值</th></tr></thead><tbody>')
    body.append(f'<tr><td>资金池总额</td><td>{fmt_money(cs["deposit_pool"])}</td></tr>')
    body.append(f'<tr><td>支付总额</td><td>{fmt_money(cs["payment_volume"])}</td></tr>')
    body.append(f'<tr><td>总人数 / 户均余额</td><td>{cs["total_users"]:,} / {fmt_money(cs["avg_balance_per_user"])}</td></tr>')
    body.append(f'<tr><td>平台整体全量净贡献</td><td class="neg">{fmt_money(cs["full_total_contribution"])}</td></tr>')
    body.append(f'<tr><td>权益激励增量总价值</td><td class="neg">{fmt_money(cs["incremental_total_value"])}</td></tr>')
    body.append(f'<tr><td>产品口径净实惠合计（非订阅增量）</td><td>{fmt_money(cs["user_net_benefit_total"])}</td></tr>')
    body.append(f'<tr style="font-weight:600;background:#f8fafc"><td>整体结论（示意）</td>'
                f'<td>{"盈利" if cs["profitable"] else "亏损"}</td></tr>')
    body.append('</tbody></table>')
    body.append('<div class="footnote">D 类（DD 免订阅拿 6%）用户净惠最高却零订阅费——'
                '最伤路径在群体层面被放大。整体盈亏依赖真实分层数据，当前仅作结构性演示。'
                '参数见 config/cohort_params.json。</div>')

    # 7c-2 · 盈亏平衡点（v1.2.4 补齐）
    body.append('<h2>7c-2 · 用户与平台盈亏平衡点（v1.2.4 引入 / v1.3.0 沿用）</h2>')
    body.append('<p class="footnote">NetBenefit = 余额×(APY−市场APY) + 消费×(返现−市场返现) − 订阅费。'
                '临界值为 NetBenefit=0 的旋钮取值；平台可承受 APY 为增量价值归零的顶格利率（数值解）。</p>')
    body.append('<table><thead><tr><th>类型</th><th>市场APY临界</th><th>市场返现临界</th>'
                '<th>产品订阅费临界</th><th>平台可承受APY</th></tr></thead><tbody>')
    def pct(v):
        return '—' if v is None else f'{v*100:.2f}%'
    for x in cr["break_even"]:
        body.append(f'<tr><td>{x["cohort"]}</td><td>{pct(x["break_even_market_apy"])}</td>'
                    f'<td>{pct(x["break_even_market_cashback"])}</td>'
                    f'<td>{fmt_money(x["break_even_subscription_fee"])}</td>'
                    f'<td>{pct(x["platform_break_even_apy"])}</td></tr>')
    body.append('</tbody></table>')

    # 7c-3 · 付费 vs 免费对照 + 激励有效性
    pv = cr["paid_vs_free"]
    dd = pv.get("dd_vs_paid_high_balance")
    body.append('<h2>7c-3 · 付费 / 免订阅收益对照与激励有效性（v1.2.4 引入 / v1.3.0 沿用）</h2>')
    body.append('<table><thead><tr><th>群体</th><th>人数</th><th>人均全量贡献</th>'
                '<th>人均增量价值</th><th>人均用户净惠</th></tr></thead><tbody>')
    for key, label in (("paid", "付费订阅"), ("free", "免订阅（含长尾）"), ("dd_free", "其中：DD 免订阅拿 6%")):
        g = pv[key]
        body.append(f'<tr><td>{label}</td><td>{g["users"]:,}</td>'
                    f'<td>{fmt_money(g["full_per_user"])}</td>'
                    f'<td>{fmt_money(g["incremental_per_user"])}</td>'
                    f'<td>{fmt_money(g["user_net_benefit_per_user"])}</td></tr>')
    body.append('</tbody></table>')
    if dd:
        body.append(f'<div class="footnote">同余额对照：{dd["paid_label"]} {fmt_money(dd["paid_full_per_user"])}/人'
                    f'（订阅 {fmt_money(dd["paid_fee"])}） vs {dd["dd_label"]} '
                    f'{fmt_money(dd["dd_full_per_user"])}/人（订阅 {fmt_money(dd["dd_fee"])}） → '
                    f'{"DD 免订阅更差" if dd["dd_worse"] else "DD 免订阅不差"}。</div>')
    body.append(f'<div class="footnote">{pv["note"]}</div>')
    ie = cr["incentive_effectiveness"]
    body.append('<table><thead><tr><th>验证问题</th><th>结论</th><th>量化</th></tr></thead><tbody>')
    body.append(f'<tr><td>高 APY 是否带来更多资金沉淀</td><td>{"是" if ie["apy_drives_deposits"] else "否"}</td>'
                f'<td>增量余额 {fmt_money(ie["incremental_deposit_pool"])}；uplift 付费 '
                f'{ie["balance_uplift_paid"]*100:.0f}% / DD 免订阅 {ie["balance_uplift_dd_free"]*100:.0f}%</td></tr>')
    body.append(f'<tr><td>Cashback 是否提高消费</td><td>{"是" if ie["cashback_drives_spend"] else "否"}</td>'
                f'<td>增量消费 {fmt_money(ie["incremental_payment_volume"])}；uplift 付费 '
                f'{ie["spend_uplift_paid"]*100:.0f}% / DD 免订阅 {ie["spend_uplift_dd_free"]*100:.0f}%</td></tr>')
    body.append(f'<tr><td>订阅权益能否覆盖订阅费（订阅增量口径）</td>'
                f'<td>{"是" if ie["benefits_cover_fee"] else "否"}</td>'
                f'<td>付费用户中 {ie["paid_cohorts_covered"]}/{ie["paid_cohorts_total"]} 类订阅增量&gt;0；'
                f'产品口径下 {ie["product_worth_cohorts"]}/{ie["total_cohorts"]} 类整体划算（不可混用）</td></tr>')
    body.append('</tbody></table>')

    # 7c-4 · 资金池规模效应
    sc = cr["scale_effect"]
    body.append('<h2>7c-4 · 资金池规模效应（v1.2.4 引入 / v1.3.0 沿用）</h2>')
    body.append('<table><thead><tr><th>规模倍数</th><th>用户数</th><th>资金池</th>'
                '<th>全量净贡献</th><th>人均全量</th><th>每美元存款贡献</th></tr></thead><tbody>')
    for p in sc["points"]:
        body.append(f'<tr><td>{p["scale"]:.1f}x</td><td>{p["users"]:,.0f}</td>'
                    f'<td>{fmt_money(p["deposit_pool"])}</td>'
                    f'<td>{fmt_money(p["full_contribution"])}</td>'
                    f'<td>{fmt_money(p["full_per_user"])}</td>'
                    f'<td>{p["contribution_per_deposit_dollar"]:.4f}</td></tr>')
    body.append('</tbody></table>')
    body.append(f'<div class="footnote">固定成本 {fmt_money(sc["fixed_cost"])}；'
                f'{"存在正向规模效应" if sc["positive_scale_effect"] else "无正向规模效应"}。'
                f'{sc["note"]}</div>')

    # 7d · v1.3.0 三层法规 + 返现负债分列
    body.append('<h2>7d · Interchange 三层法规判断与 Cashback 负债核算（v1.3.0）</h2>')
    body.append('<table><thead><tr><th>层级</th><th>判定要素</th><th>当前结果</th></tr></thead><tbody>')
    il, pl, tl = ic["issuer_level"], ic["program_level"], ic["transaction_level"]
    body.append(f'<tr><td>1 · Issuer</td><td>发行机构资产 vs 门槛</td>'
                f'<td>${il["assets_billion_usd"]:,.0f}B vs ${il["exemption_threshold_billion_usd"]:,.0f}B → '
                f'covered={il["covered_by_asset_size"]}</td></tr>')
    body.append(f'<tr><td>2 · Card/Program</td><td>法律依据 + 具体卡片项目（必须匹配）</td>'
                f'<td>{pl["statutory_exemption"]} / {pl["card_program"]} → 豁免={pl["statutory_exempt"]}</td></tr>')
    body.append(f'<tr><td>3 · Transaction</td><td>交易类别与实际网络费率</td>'
                f'<td>{tl["txn_category"]}（调整 {tl["network_rate_adjustment"]:+.3f}）→ 网络 '
                f'${ic["regulated_network_per_txn"]:.3f} / 上限 ${ic["regulated_cap_per_txn"]:.3f}</td></tr>')
    body.append('</tbody></table>')
    body.append('<div class="footnote">交易类别只影响费率，不触发法定豁免；'
                '政府项目卡/特定预付礼卡必须同时匹配 card_program，不能按大类一刀切。</div>')
    body.append('<table><thead><tr><th>返现分项</th><th>金额</th><th>性质</th></tr></thead><tbody>')
    for label, key, nature in (
        ("Earned Liability", "earned_liability", "已形成权益负债"),
        ("Cash Redeemed", "cash_redeemed", "实际支付现金"),
        ("Expired Liability", "expired_liability", "过期释放负债"),
        ("Reversed Amount", "reversed_amount", "退款/拒付冲回"),
        ("Capped Amount", "capped_amount", "超上限未形成权益"),
        ("Cash Cost", "cash_cost", "现金成本口径"),
        ("Liability Balance", "liability_balance", "期末负债余额"),
    ):
        body.append(f'<tr><td>{label}</td><td>{fmt_money(cb[key])}</td><td>{nature}</td></tr>')
    body.append('</tbody></table>')
    body.append(f'<div class="footnote">负债恒等式 {"成立" if cb["liability_identity_ok"] else "不成立"}；'
                'redemption_ratio + expired_ratio = 1 已强制约束，比例不匹配直接拒绝计算。</div>')

    body.append('<div class="footnote">数据来源边界见 data/PROVENANCE.md；严格参数定义见 config/strict_params.json。</div>')

    # footer
    body.append('<h2>8 · 数据契约与可观测性</h2>')
    body.append('<p style="font-size:13px">本模型的输入分两类：</p>')
    body.append('<ul style="font-size:13px">')
    body.append('<li><b>示意假设</b>：premium_revenue、cashback_rate、funding_yield、ecosystem_value、inc_ltv 等，'
                'X 未公开，需定期根据公开数据回校。</li>')
    body.append('<li><b>可观测</b>：用户数、消费额、披露的 interchange、Funding 收益率等，通过 '
                '<code>data/observations_template.csv</code> 持续喂入。</li>')
    body.append('</ul>')
    body.append('<div class="footnote">本报告基于公开信息与示意假设建模，关键参数未经 X 官方确认，不构成投资建议。</div>')
    body.append('</div>')

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<title>X Money 模型输出报告</title>
<style>{css}</style>
</head>
<body>{''.join(body)}</body>
</html>"""


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--baseline", default="config/baseline_params.json")
    ap.add_argument("--csv", default=None)
    ap.add_argument("--out", default="output/model_report.html")
    ap.add_argument("--force-observations", action="store_true",
                    help="v1.2.3：与 main.py 一致，强制接入未通过校验的观测数据（风险自负）")
    args = ap.parse_args()

    cfg = json.loads((ROOT / args.baseline).read_text(encoding="utf-8"))
    flat = P.flatten(cfg)
    issues = P.validate(flat)

    source_label = "baseline_params.json"
    if args.csv:
        csv_path = (ROOT / args.csv) if not Path(args.csv).is_absolute() else Path(args.csv)
        # v1.2.3（P0-1）：与 main.py 共用统一数据出口，消除宽松转换漏洞
        load = I.load_and_validate_observations(str(csv_path), cfg, force=args.force_observations)
        if load["blocked"]:
            print(f"[CSV BLOCK] 观测数据接入/校验未通过（状态={load['input_state']}，{len(load['issues'])} 项）：")
            for kind, msg in load["issues"]:
                print(f"  - [{kind}] {msg}")
            print("已阻断 HTML 报告生成（与 main.py 同一规则）。修正 CSV 后重试。")
            return 2
        if load["rows"]:
            flat = load["flat"]
            latest = load["latest"]
            source_label = f"{latest.get('as_of')} ({load['source']})"
            print(f"[CSV OK] HTML 入口已应用 {latest.get('as_of')} 观测（strict 转换 + 统一校验）")

    scs = S.run_scenarios(flat)
    grid = S.sensitivity_grid(flat, metric="break_even_balance")
    roi = S.roi_by_yield(flat)
    arb = S.arbitrage_ladder(flat)
    r = E.compute_point(flat)
    meta = {
        "version": cfg["meta"].get("version", "1.0"),
        "calibrated_against": cfg["meta"].get("calibrated_against", "v1.2"),
        "generated_at": f"基线={source_label}",
    }

    html = render(flat, scs, grid, roi, arb, r["health"], meta)

    out_path = (ROOT / args.out) if not Path(args.out).is_absolute() else Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(html, encoding="utf-8")
    print(f"[OK] 报告已生成: {out_path} ({out_path.stat().st_size / 1024:.1f} KB)")
    if issues:
        print(f"[WARN] {len(issues)} 项参数校验问题: {issues}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
