# X Money 数据分析模型

> 基于《X Money 战略与商业模式分析 v1.2》构建的**可复算、可持续喂数**的四层模型。  
> **当前版本 1.3.0**（2026-12-11）：report 口径数值仍完全冻结。第五轮审查修复 6 组实质问题——
> **P0 数据安全闭环**：`main.py` / `export_html.py` 统一走 `ingest.load_and_validate_observations()`，缺日期行不再静默丢弃，NaN/Infinity 明确拒绝，消费-笔数-客单价严格一致性校验；
> **P1 模型准确性**：Interchange 区分「监管上限」与「实际网络费率」（实际收入 = `min(网络费率, Reg II 上限)`）+ 法定豁免情形（政府卡/预付卡/小发行机构），Cashback 拆五段式（Earned/Redeemed/Expired/Reversed/Capped）；
> **P2 商业模型闭环**：新增**订阅权益经济**（用户侧 Benefit/NetBenefit + 平台侧 IncrementalValue 六项分解）与**五类用户(A-E)群体加权模型**（资金池/支付额/平台整体净贡献）。
> **v1.3.0 修复要点**：① cohort 交易笔数由自身消费/客单价推导，删除「缺笔数默认 1 笔」，零消费零 IC；② 用户侧拆**产品净惠**与**订阅增量**（DD 免订阅的 6% 不归因于订阅）；③ 增量资金收益 full/base 各自算有效 APY；④ Cashback 强制比例约束 + 现金/负债分列；⑤ CSV 区分未指定/不存在/空数据行；⑥ Interchange 三层法规判断（Issuer / Card-Program / Transaction）。v1.2.4 的盈亏平衡点、付费对照与规模效应继续保留。默认 report/strict 基线数值零回归。

---

## 项目目标

把报告里散落的示意假设和公式抽离出来，变成：

1. **可复算** — 用代码精确复现关键数字，支持断言回归
2. **可喂数** — 把 X 后续披露的真实季度数据喂入，自动覆盖示意值重算
3. **可扩展** — 新增维度（如新竞品、新情景）只需在 JSON 中加一行
4. **可解释** — 每个结果都能溯源到一条公式与一组参数

---

## 目录结构

```
x-money-model/
├── README.md                          # 本文档
├── main.py                            # 运行入口 + 回归校验（含 8b 双轨 / 8c 群体经济）
├── export_html.py                     # 模型输出 → 自包含 HTML 报告（含 7b / 7c 节）
├── requirements.txt                   # 依赖声明（纯标准库，无第三方运行时依赖）
├── .github/workflows/ci.yml           # CI：5 组测试 + 坏 CSV 阻断冒烟 + HTML 导出
├── config/
│   ├── baseline_params.json           # report 口径参数（冻结，SoT）
│   ├── strict_params.json             # strict 口径参数（IC 上限治理 / Cashback 五段式）
│   └── cohort_params.json             # v1.2.3：订阅权益 + 五类用户群体参数（assumed）
├── data/
│   ├── observations_template.csv      # 观测数据模板（含 provenance 来源标注列）
│   └── PROVENANCE.md                  # 逐字段来源边界：公开披露 / 公开推导 / 示意假设
├── src/
│   ├── __init__.py
│   ├── params.py                      # 参数层：取值域/有限数校验、严格覆盖 _coerce_strict
│   ├── engine.py                      # report 口径计算层（冻结）
│   ├── strict_engine.py               # strict 分项：NFC/IC 上限治理/Cashback 五段式/价值/双轨
│   ├── scenarios.py                   # 情景层：四情景 + 资格四象限 + 敏感性 + 时间序列
│   ├── ingest.py                      # 统一数据出口 load_and_validate_observations()
│   └── cohort_engine.py               # v1.2.3：订阅权益经济 + 用户群体加权模型
├── output/
│   └── model_report.html              # export_html.py 输出（含 7b 双轨 / 7c 群体经济）
└── tests/
    ├── test_reproduce.py              # 33 项 report 口径回归断言
    ├── test_ingest.py                 # 67 项观测层（统一入口/缺日期/NaN/一致性）
    ├── test_strict.py                 # 145 项 strict（三层法规/负债分列/五段式/三口径）
    └── test_cohort.py                 # v1.3.0：95 项订阅权益 + 群体经济 + 收益分离 + 交易联动 + 盈亏平衡点 + 对照 + 规模效应
```

---

## 快速开始

```bash
# 复现 report 口径基线 + 回归校验（12 项断言 + 8b 双轨 + 8c 群体经济）
python main.py

# 用观测数据覆盖示意值 + 输出时间序列
# v1.2.3：main.py 与 export_html.py 走同一套校验；失败阻断（exit=2）；NaN/Inf/非法布尔/无效日期均拒绝
python main.py --csv data/your_quarterly_data.csv

# HTML 导出入口同样严格校验（v1.2.3 修复的漏洞）
python export_html.py --csv data/your_quarterly_data.csv

# 确认数据异常仍要强制喂入（仅放行结构/取值告警；非法布尔/NaN 仍会被严格转换拦截）
python main.py --csv data/your_quarterly_data.csv --force-observations

# 跳过回归断言（只想看数字）
python main.py --no-assert

# 单独跑测试
python tests/test_reproduce.py   # 33 项 report 口径回归
python tests/test_ingest.py      # 67 项观测层（统一入口/缺日期/NaN/一致性）
python tests/test_strict.py      # 145 项 strict（三层法规/负债分列/五段式/三口径/阻断）
python tests/test_cohort.py      # 95 项订阅权益 + 群体经济 + 收益分离 + 交易联动 + 盈亏平衡点 + 对照 + 规模效应
```

CI（`.github/workflows/ci.yml`）会在每次 push / PR 时自动运行全部测试与喂数冒烟。

---

## 模型架构

### 五层分工

| 层 | 职责 | 关键文件 |
|---|---|---|
| **参数层** | 定义所有参数，含默认值、合法范围、单位、来源标注 | `src/params.py`, `config/baseline_params.json` |
| **观测层** | 统一数据出口：读取 → 结构/取值校验 → 严格转换 → 来源标注 | `src/ingest.py`, `data/*.csv` |
| **计算层** | 5.2/5.3/5.7/8.4/8.5 所有公式，纯函数无副作用（report 冻结） | `src/engine.py` |
| **情景层** | 横向切换参数做对比，输出 4 情景矩阵 + 时间序列 | `src/scenarios.py` |
| **群体层**（v1.2.3） | 订阅权益经济 + 五类用户加权 + 资金池与整体盈亏 | `src/cohort_engine.py`, `config/cohort_params.json` |

strict 口径分项（`src/strict_engine.py`）横跨计算层与群体层，为二者提供保守的分项基线。

### 公式索引

| 来源 | 公式 | 用途 |
|---|---|---|
| 5.2 | `npv = sub + eco + ic - nfc - cb - ops - risk` | 单用户年度净贡献 |
| 5.3 | `nfc = balance × (apy - funding_yield)` | 净资金成本（息差） |
| 5.7 (修正) | `BE_company = (sub + ic + eco - cb - ops - risk) / (apy - funding)` | 公司级均衡余额 |
| 8.4 | `BE_user = sub / apy` | 用户感知覆盖点 |
| 8.4 | `Optimal_Sub_Balance = inc_LTV / (5 × ROI要求 × (apy - funding))` | 最优补贴余额 |
| 8.5 双口径 | `ROI_narrow = ann inc_LTV / nfc`<br>`ROI_3y = inc_LTV_3y / nfc_3y`（分子分母同乘 3，与窄口径相等）<br>`ROI_full = ann inc_LTV / (nfc + cb + ops)` | 补贴效率三口径 |
| Card 层警示 | `ic = spend × 0.5% ≈ $100/yr`（report 口径示意费率，非 Durbin 监管计算）<br>strict 口径已改为 Reg II 每笔上限模型，见下 | 借记卡网络收入 |

---

## 数据契约（什么是示意假设、什么是可观测）

> 参数键名以 `config/baseline_params.json` 与 `src/params.py` 的 `OBSERVATION_MAP` 为唯一权威，本文档与其保持一致。

### 示意假设（不可得，需定期回校）
- `premium_annual_fee`: 订阅年化收入（v1.1 基准 $360，档位有差异）
- `cashback_nominal` / `cashback_effective`: 名义最高 3%，有效假设 2%（考虑 MCC 与领取率）
- `interchange_rate`: 受 Durbin 限制的实测互换费率
- `eco_value_annual`: 含蓄的间接经济价值
- `ltv_incremental_3y`: 增量 LTV（需 X 不公开）

### 可观测（X 披露后可直接覆盖）

`--csv` 观测文件按白名单覆盖，支持列（即 `OBSERVATION_MAP`，共 25 个）：

| 类别 | 可覆盖列 |
|---|---|
| 利率/费率 | `user_apy`, `apy_tier1_rate`, `apy_tier1_cap`, `apy_tier2_rate`, `apy_base_rate`, `funding_yield`, `interchange_rate`, `cashback_nominal`, `cashback_effective` |
| 收入/成本 | `premium_annual_fee`, `ops_cost_annual`, `risk_cost_annual`, `eco_value_annual` |
| 行为/余额 | `avg_balance`, `annual_spend`, `avg_ticket`, `annual_txn_count`, `primary_account_ratio` |
| 资格/地理 | `is_qualified`, `is_ny_resident`（bool：`true`/`false`） |
| LTV | `ltv_base_3y`, `ltv_money_3y`, `ltv_incremental_3y`, `ltv_horizon_years` |
| 策略/其他 | `min_subsidy_roi` |

> ⚠️ 白名单机制：不在上表的列会被忽略，运行时输出 `[WARN] 未知列` 提示（不会静默）。
> 报告 v1.2 提及但暂未建模的量（如 `total_users` / `tx_volume` / `ad_revenue`）请先映射到上表，或扩展 `OBSERVATION_MAP`。

### 关键公开/半公开数据源
- Cross River Bank Federal Reserve 数据（Durbin 豁免）
- Visa/Mastercard 公开费率表
- SEC 10-Q 中 X Corp. 财报（季度更新）
- 各州 MSB 注册名单

---

## 验证流程与变更追踪

任何参数调整建议保留 changeset：

```json
{
  "ts": "2026-09-05T16:30:00+08:00",
  "param": "funding_yield",
  "old": 0.05,
  "new": 0.04,
  "reason": "联邦基金利率 3.50–3.75%，5% 需额外承担信用风险"
}
```

每个重大参数版本均已打 git tag，并在 GitHub Releases 中发布对应说明，便于回放：

| Tag | 日期 | 要点 |
|---|---|---|
| `v1.3.0` | 2026-12-11 | 第五轮审查（report 仍冻结）：cohort 交易笔数随消费/客单价联动并去掉默认 1 笔；用户侧拆产品净惠 vs 订阅增量；基准 APY 分层修正；Cashback 比例约束 + 负债/现金分列；CSV 三种边界状态；IC 三层法规（Issuer/Card-Program/Transaction）。默认基线数值零回归；test 76/145/95 |
| `v1.2.4` | 2026-12-11 | 补齐审查遗留（report 仍冻结）：用户/平台盈亏平衡点（市场 APY / 返现 / 订阅费 / 平台可承受 APY）、付费 vs 免订阅同余额对照（A vs D）、资金池规模效应（固定成本摊薄，默认 0）、激励有效性三问；`validate_values` 有限数检查无条件生效。默认数值零回归；test 67/116/58 |
| `v1.2.3` | 2026-12-11 | 第四轮审查（report 仍冻结）：P0 统一 CSV 数据出口（两入口同一规则）/缺日期不丢弃/NaN-Inf 拒绝/一致性强校验；P1 IC 区分监管上限与实际网络费率 `min(网络,上限)` + 法定豁免 + Cashback 五段式；P2 订阅权益经济（Benefit/NetBenefit、IncrementalValue 六项）+ 五类用户(A-E)群体加权与资金池分析。默认数值零回归；test 67/116/30 |
| `v1.2.1` | 2026-12-11 | strict 深化（report 仍冻结）：Durbin IC 重构为 Reg II 交易驱动模型（受限档 $50 交易 $0.40→$0.245）、标准化三口径对照表、CSV 校验阻断机制；strict 现金 −$661.23，headline 差额 −$571.23（标注为混合口径） |
| `v1.2.0` | 2026-12-11 | 双轨口径：report 冻结 + strict 承载 9 项审查修正；净贡献现金口径 −$606.25（report −$90），差额 −$516.25 归因闭合；strict OSB $8,500→$2,833 |
| `v1.1.3` | 2026-12-11 | 新增 DD 免订阅最伤路径专项情景与差额归因（−$90 → −$450，缺口 = 少收的 $360 订阅费） |
| `v1.1.2` | 2026-12-11 | 合并情景扩展（资格/NY/敏感性）与数据契约修复（喂数不误报、去硬编码、模板对齐） |
| `v1.1.1` | 2026-12-11 | v1.1.0 之上修复喂数误报、显示硬编码、数据契约与测试覆盖 |
| `v1.1.0` | 2026-12-11 | 2026-12 产品规则：分层 APY、资格条件、地理例外、NY 零利率 |
| `v1.0.0` | 2026-09-05 | 初始版本，对齐《X Money 支付体系对比分析 v1.2》 |

后续重大参数版本继续沿用此约定（如 `v2.0-after-X-Q3-earnings`）。

---

## 局限与扩展方向

### 双轨口径（v1.2.0 引入，v1.2.1 深化）

| | report 口径 | strict 口径 |
|---|---|---|
| 参数 | `config/baseline_params.json` | `config/strict_params.json`（v1.1.0） |
| 计算 | `src/engine.py`（冻结） | `src/strict_engine.py` |
| 用途 | 复现报告 v1.2，历史断言全绿 | 9 项审查修正 + v1.2.1 深化的保守测算 |
| 净贡献 | −$90（含 eco，全量订阅） | **−$661.23**（现金口径，不含 eco，增量订阅） |
| OSB | $8,500（3年LTV÷1年利差） | **$2,833**（分子分母同为 3 年） |
| 隔离性 | 互不覆盖，并列输出 | 参数均为 assumed 示意值 |

**strict 口径的 9 项修正**：① NFC 拆资产负债表（利息支出/可投资比例/资产收益/银行分成/流动性/准备金/期限错配/存款保险）；② IC 重构为 Durbin/Reg II 交易驱动模型（见下）；③ 返现分项（合格消费×名义×领取×类别，含年度上限）；④ 订阅增量归因（总 $360 vs X Money 增量 $126）；⑤ eco 三口径（直接现金/间接生态/综合战略）；⑥ Optimal 分母补 N 年；⑦ NQ 四象限名实对齐；⑧ 观测取值域校验 + `_coerce_strict`；⑨ provenance 来源边界。

**v1.2.1 · Interchange 升级为 Regulation II 交易驱动模型**（本轮最重要修正）：
- **受限档**（covered issuer，合并资产 > $10B）：按每笔上限计算 `0.21 + 0.0005 × 交易额 + 0.01`（符合条件时加反欺诈调整）。$50 交易 = **$0.245**；旧模型 `0.5%×50 + $0.15 = $0.40` 明显高于监管上限。
- **豁免档**：不受 Reg II 约束，用实际适用的 Visa/Mastercard **发行行费率表**（配置中为示意输入，非通用规则）。
- **判定依据**：发行机构资产规模 + 法定条件（`regime=auto` 时自动判定），**不由合作银行名称决定**。
- **冲回与分成**：退款按被退交易对应 interchange 冲回；拒付按每笔固定费用（网络结算口径，非按收入比例）；合作方分成在净额算出后单独扣除。

**标准化三口径对照**（解决 headline 混合口径不可比）：

| 对比口径 | report | strict | 差额 |
|---|---|---|---|
| 现金收入及成本 | −$190 | −$661.23 | **−$471.23** |
| 间接生态价值 | $100 | $50 | −$50 |
| 综合价值（现金+生态） | −$90 | −$611.23 | **−$521.23** |

现金对现金 strict 低 $471.23、综合对综合低 $521.23，才是同口径可比结论。headline 的 `strict − report = −$571.23` 必须标注为 **「strict 现金净贡献 − report 综合净贡献」**（混合口径，同时混入商业归因修正与现金/非现金口径变化），**不可直接当同口径模型误差**。归因闭合：NFC 低估 −$75.75、IC 高估 −$76.98、返现低估 −$84.50、订阅非增量 −$234、eco 剔出 −$100，合计 −$571.23。CLI 第 8b 节 / HTML 第 7b 节展示。

### v1.2.3 新增：P0 数据安全闭环
- **统一数据出口**：`main.py` 与 `export_html.py` 都调用 `ingest.load_and_validate_observations()`，读 CSV → 结构校验 → 取值校验 → 严格转换 → 来源标注一次完成，杜绝两套规则分叉（修复 v1.2.1 中 HTML 入口仍是宽松转换的漏洞）。
- **缺日期不再静默丢弃**：`read_observations()` 保留所有行，由校验层统一拦截（空日期 / 字段缺失 / 格式错 / 重复 / 单行异常均被阻断）。
- **NaN / Infinity 明确拒绝**：`float('nan')` 会绕过范围比较，现用 `math.isfinite()` 在 `_to_float` / `validate_values` / `_coerce_strict` 三处拦截。
- **消费-笔数-客单价一致性**：零消费必须对应零笔数；显式 0 笔但有消费、有笔数但零客单价、三者偏差 >20% 均被拦截；strict 不默认生成一笔交易。
- 校验失败默认 `exit=2` 阻断；`--force-observations` 仅放行结构/取值告警，非法值仍在严格转换阶段被拒。

### v1.2.3 新增：P1 模型准确性
- **Interchange 上限治理**：监管允许的上限 ≠ 实际可得收入。受限档每笔实际收入 = `min(network_interchange_per_txn, 0.21+0.0005×金额+0.01)`。默认网络费率贴上限，v1.2.1 数值零回归；填入更低网络费率后自动取较小者。`reg_cap_binding` 标记约束来源。
- **法定豁免独立判定**：除资产规模外，新增 `statutory_exemption`（政府项目卡 / 预付礼卡 / 小发行机构）与 `txn_category`，法定豁免优先于 `regime` 情景开关与资产判定（12 CFR 235.3(b)）。
- **Cashback 五段式**：`Earned`（权益形成，可能已是负债）→ `Redeemed`（现金成本）→ `Expired`（失效）→ `Reversed`（退款/拒付冲回）→ `Capped`（预算封顶）。默认 `earned_ratio=1 / redemption=0.95 / reversal=0` 使结果与 v1.2.1 一致；`claim_rate` 保留为兼容字段。恒等式 Earned = Redeemed + Expired。

### v1.2.3 新增：P2 订阅权益经济 + 用户群体模型
回答审查的核心商业问题：**平台用 6% APY + Cashback 买来存款与消费，靠订阅 + Interchange 回本，能否整体盈利？**

**用户侧**（`cohort_engine.user_benefit_economics`）：
- `Benefit = ΔInterest + ΔCashback`，其中 Δ利息 = 余额 ×(有效 APY − 市场利率)，Δ返现 = 消费 ×(生效返现 − 市场返现)
- `NetBenefit = Benefit − 订阅费`；`worth_subscribing = NetBenefit > 0`

**平台侧**（`platform_incremental_value`，六项分解）：
- `IncrementalValue = 增量订阅 + 增量资金收益 + 增量IC − 增量利息 − 增量返现 − 增量运营成本`
- 增量 = 权益激励带来的行为变化：余额/消费按 uplift 反推 baseline，取差额

**群体侧**（`run_cohorts`）：`TotalValue = Σ users_i × contribution_i`，并列给出平台整体全量净贡献、权益激励增量总价值、用户侧净实惠合计，以及资金池总额 / 支付总额 / 户均余额。

五类用户（`config/cohort_params.json`，人数/余额/消费/uplift 均为示意）：

| 类型 | 余额 | 消费 | 订阅 | 角色 |
|---|---|---|---|---|
| A | 高 | 低 | 付费 | 被 6% 吸引沉淀大额余额 |
| B | 高 | 高 | 付费 | 理想用户，订阅+IC 双贡献 |
| C | 低 | 高 | 付费 | IC 主导，补贴成本小 |
| D | 高 | 低 | DD 免订阅 | **最伤路径**：白拿 6%，用户净惠最高 |
| E | 低 | 低 | 免费 | 长尾低成本，贡献近中性 |

CLI 第 8c 节 / HTML 第 7c 节展示。示意参数下整体为亏损、用户侧净惠为正——即用户拿到实惠但平台补贴未回本，D 类被放大。

### v1.2.4 补齐：审查清单的 P2 遗留项
前版已建群体模型，但审查要求的盈亏平衡点、付费/免费对照与规模效应尚未单独建模，本版补齐（report 与 strict 口径、默认数值均不变）：

1. **盈亏平衡点**（`user_break_even`）：由 `NetBenefit = 0` 解析出三个用户侧临界值——市场 APY、市场返现、订阅费；另用二分法求「平台增量价值归零」的顶格 APY。示意参数下 A 类订阅费临界 $2,031（当前 $360）、市场 APY 临界 5.34%（当前市场 2%），平台可承受 APY 仅 4.35%——**用户尚有空间，平台空间很小**。
2. **付费 vs 免订阅对照**（`paid_vs_free_comparison`）：付费 A/B/C 与免订阅 D/E 分组汇总。**群体平均不可直接比较**：免费组人均全量贡献 −$432 优于付费组 −$1,177，是被 E 类低余额长尾稀释；同余额配对 A（付费）−$1,360 vs D（DD 免订阅）−$1,730，才回答审查所问「免订阅是否更容易亏损」——**是**。
3. **资金池规模效应**（`scale_effect_analysis`）：按 0.5/1/2/5x 缩放用户数，固定成本不随人数缩放而摊薄。`platform_fixed_cost_annual` 默认 **0**，因此当前人均贡献线性不变、**无正向规模效应**；填入真实固定成本后可观察摊薄效果。该参数不进入主口径汇总。
4. **激励有效性三问**（`incentive_effectiveness`）：高 APY 带来资金沉淀（增量余额 +$37,385）、Cashback 带来消费提升（增量消费 +$10,273）、付费用户权益 3/3 覆盖订阅费——均给出布尔结论与 uplift 参数。

CLI 第 8c-2 节 / HTML 第 7c-2 至 7c-4 节展示；`tests/test_cohort.py` 从 30 增至 58 项。

### v1.3.0 修复：第六轮审查的 6 组问题
report 口径与 strict 基线数值继续冻结；以下改动只修正群体层、数据接入与法规建模的结构性错误。

1. **P0 · 交易笔数联动**：每类用户配置独立 `avg_ticket`（A 50 / B 100 / C 50 / D 50 / E 25），年交易笔数 = 该类消费 ÷ 客单价（A 100 / B 300 / C 500 / D 60 / E 40），不再继承 baseline 的 400 笔；增量 IC 用增量消费 ÷ 客单价对应的增量笔数。`ic_breakdown()` 删除「缺笔数默认 1 笔」，零消费必零交易、零 IC。消费翻倍且客单价不变时，笔数与 IC 同步翻倍。
2. **P1 · 用户收益口径分离**：`product_net_benefit` = X Money 相对外部市场的整体收益 − 订阅费；`subscription_incremental_benefit` = 同资格非订阅对照下订阅专属利率/返现档的变化 − 订阅费。D 类工资直存即得 6%，该利息不再归因于订阅；`worth_subscribing` 只取订阅增量。默认参数下 A/B/C 产品净惠为正、订阅增量为负（$360 订阅费高于返现档差），这是两个不同的问题。
3. **P1 · 基准 APY 分层**：`nf_full` 用全量余额的有效 APY，`nf_base` 用基准余额各自的有效 APY；余额跨越 $150k 门槛时不再误用同一利率。
4. **P1 · Cashback 负债核算**：强制 `redemption_ratio + expired_ratio = 1`（不满足直接拒绝）。输出 Earned Liability / Cash Redeemed / Expired Liability / Reversed Amount / Capped Amount / Liability Balance / Cash Cost 七项分列，现金成本与权益负债不再混为一个数字。
5. **P1 · CSV 边界**：`input_state` 区分 `not_specified`（用基准）、`missing_file`（阻断）、`empty_file`（阻断）、`loaded`、`invalid`。指定路径不存在或只有表头时双入口均 `exit=2`，`--force` 也不能绕过——避免误以为已导入新数据。
6. **P1 · IC 三层法规**：Issuer（资产 vs 门槛）→ Card/Program（`statutory_exemption` 必须与 `card_program` 匹配，政府卡/特定预付礼卡不再按大类一刀切）→ Transaction（`txn_category` 通过 `network_rate_category_adjustments` 实际参与网络费率，实际收入 = `min(网络费率, 监管上限)`）。

CLI 第 8c-3 节 / HTML 第 7d 节展示；测试：ingest 67→76、strict 116→145、cohort 58→95。

### 当前版本局限
- strict 与群体模型参数均为示意值，填入真实经营数据前只能作敏感性对照
- 五类用户的人数/余额/消费/uplift 为单一示意值，未做分布建模；盈亏平衡点与规模效应同样依赖这些示意假设
- 订阅收入使用单一基准值，未完整区分 Premium / Super / Ultra 多档
- 地理差异仅标记 NY 零利率，未完整建模各州边际成本差异
- 时间维度以年度为口径；`--csv` 输出各观测点的时间序列（CLI 文本形态，趋势图待下版）

### 内置情景组（v1.2.0）
- `BUILTIN_SCENARIOS`：A/B/C/D 四情景（历史基准，保留兼容）
- `QUALIFICATION_SCENARIOS`（四象限名实对齐）：Q（合格+订阅 6%）/ DD_FREE_6（合格+免订阅 · 最伤路径）/ NQ（非合格+订阅 4%）/ NQ_LOW_SUB（非合格+免订阅）
- `GEO_SCENARIOS`：US-合格 / NY（0% 利率）/ NY-非合格
- `SENSITIVITY_SCENARIOS`：CB 高/基准/低（3%/2%/1%）、Sub $395/$360/$0
- **最伤路径归因**：`scenarios.dd_free_breakdown(flat)` 拆解免订阅缺口 −$360；**严格口径归因**：`strict_engine.dual_view(flat, strict)` 输出双轨对照与五项差额归因
- CLI 中显示为第 4b/4b-2/4c/4d/8b/8c/8c-2 节；编程接口 `scenarios.run_all_extended(flat)` / `strict_engine.dual_view()` / `cohort_engine.run_cohorts()`

### 口径说明（避免误用）
- **funding_yield / asset_yield / NFC 三者不可互换**：`funding_yield` 是资金收益基准 / 机会成本锚点（report 口径用于息差与 OSB）；`asset_yield` 是 strict 口径资产负债表上的**实际资产端收益率**；`NFC` 是资产负债表实际净资金成本（利息支出 − 净资产收益 + 附属成本）。strict 的 NFC 不再直接用 `funding_yield`，该参数仅保留给 OSB 利差计算。
- **claim_rate 与五段式**：`claim_rate` 保留为兼容字段；v1.2.3 已拆成五段（`earned_ratio` 权益产生 / `redemption_ratio` 实际兑换 / `expired_ratio` 过期失效 / `reversal_ratio` 退款冲回 / `annual_cap` 预算封顶）。Earned 是潜在的权益负债，Redeemed−Reversed 才是现金成本；默认参数使新链路等于旧 `claim_rate` 折算值。
- **订阅 35% 增量归因是示意假设**：`incremental_subscription_ratio=0.35` 需通过用户行为数据、转化实验、订阅前后对照验证；应区分「原本就订阅 / 因 X Money 订阅 / 因 X Money 升级档位 / 只用不订阅」四类用户。
- **strict 参数均为 assumed**：公式更细 ≠ 数据更准。填入真实经营数据前，strict 输出只能作敏感性对照，不可作为结论引用。

### 已完成的演进路径
v1.2.3 已完成「单用户 → 用户群体」的升级：从 `User Economics → Net Contribution` 扩展为
`Subscription Incentives → User Behavior → Deposit Pool → Payment Volume → Financial Revenue → Cohort Profitability`。
以上五类用户加权、返现五段式均已落地（见本节 P1/P2 说明）。

### 推荐下个版本加入
1. **真实分层数据接入** — 用 X 披露的用户数 / 余额分布 / 消费结构替换 cohort_params 示意值
2. **队列留存与 LTV 联动** — 把群体贡献与留存率、交叉销售、广告变现的增量 LTV 打通
3. **季度滚动趋势图** — 在 HTML 报告中渲染时间序列图表（`scenarios.time_series()` 已提供）
4. **监管路径** — EU EMI 牌照申请状态监测、MiCA 合规成本估算
5. **竞品基准** — 自动接入 Chime / Robinhood / SoFi 公开利率表

---

## 来源标注（v1.2.0 更新）

逐字段的来源边界（公开披露 / 公开推导 / 示意假设）见 **`data/PROVENANCE.md`**；观测模板新增 `provenance` 列标注每行推导路径。示意值覆盖后仍是示意值，不因进入 CSV 而成为观测事实。

- 分层 APY（前 $150k 6% / 超出 4%）、资格条件、NY 零利率：X Money 官方利率页（2026-12-01 生效）
- Cross River Bank + FDIC / Cash Sweep：官方与第三方验证（2026-12）
- 3% Cashback 名义上限：X 卡条款
- Federal Funds / HYSA 锚点：市场公开数据（2026 年末附近）
- Durbin 互换费基线 + 豁免档：Federal Reserve Regulation II
- 早期报告口径：X Money 支付体系对比分析 v1.2（2026-09）

---

*仅供研究用途，基于公开信息与示意假设建模，不构成投资建议。*
