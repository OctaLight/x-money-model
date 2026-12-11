# X Money 数据分析模型

> 基于《X Money 战略与商业模式分析 v1.2》构建的**可复算、可持续喂数**的四层模型。  
> **当前版本 1.2.1**（2026-12-11）：在双轨口径基础上深化 strict 口径（report 数值仍完全冻结）：① Interchange 重构为 **Regulation II 交易驱动模型**（受限档按每笔上限 `0.21 + 0.0005×金额 + 0.01` 反欺诈计算，受限/豁免由发行机构资产规模判定，非合作银行名）；② 新增**标准化三口径对照表**（现金对现金 / 间接生态 / 综合价值），解决 headline 差额混合口径不可比问题；③ CSV 校验从警告升级为**真正阻断**（严格转换 + 真日期校验 + `--force-observations` 人工确认开关）。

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
├── main.py                            # 运行入口 + 回归校验
├── export_html.py                     # 模型输出 → 自包含 HTML 报告
├── requirements.txt                   # 依赖声明（纯标准库，无第三方运行时依赖）
├── .github/
│   └── workflows/ci.yml               # CI：回归测试 + 喂数冒烟 + HTML 导出校验
├── config/
│   ├── baseline_params.json           # report 口径参数（冻结，SoT）
│   └── strict_params.json             # strict 口径参数（9 项修正，均为 assumed 示意值）
├── data/
│   ├── observations_template.csv      # 观测数据模板（含 provenance 来源标注列）
│   └── PROVENANCE.md                  # 逐字段来源边界：公开披露 / 公开推导 / 示意假设
├── src/
│   ├── __init__.py
│   ├── params.py                      # 参数层：定义、校验（含取值域）、覆盖、_coerce_strict
│   ├── engine.py                      # report 口径计算层（冻结）
│   ├── strict_engine.py               # strict 口径计算层：9 项修正 + 双轨对照
│   ├── scenarios.py                   # 情景层：四情景 + 资格四象限 + 敏感性 + 时间序列
│   └── ingest.py                      # 数据接入：CSV 读取、结构校验、取值域校验、diff
├── output/
│   └── model_report.html              # export_html.py 的输出（含第 7b 节双轨对照）
└── tests/
    ├── test_reproduce.py              # 33 项 report 口径回归断言
    ├── test_ingest.py                 # 36 项观测层测试
    └── test_strict.py                 # 93 项 strict 口径测试（IC/Durbin + 三口径 + 阻断 + 恒等式）
```

---

## 快速开始

```bash
# 复现 report 口径基线数字 + 回归校验（12 项主程序断言 + 第 8b 节双轨对照）
python main.py

# 用观测数据覆盖示意值 + 输出时间序列
# v1.2.1：校验失败会阻断接入（exit=2）；非法布尔/越界值/无效日期将被拒绝
python main.py --csv data/your_quarterly_data.csv

# 确认数据异常仍要强制喂入（人工确认，风险自负；非法布尔/非数值仍会被严格转换拦截）
python main.py --csv data/your_quarterly_data.csv --force-observations

# 跳过回归断言（只想看数字）
python main.py --no-assert

# 单独跑测试
python tests/test_reproduce.py   # 33 项 report 口径回归
python tests/test_ingest.py      # 36 项观测层
python tests/test_strict.py      # 93 项 strict 口径（IC/Durbin + 三口径 + 阻断 + 恒等式）
```

CI（`.github/workflows/ci.yml`）会在每次 push / PR 时自动运行全部测试与喂数冒烟。

---

## 模型架构

### 四层分工

| 层 | 职责 | 关键文件 |
|---|---|---|
| **参数层** | 定义所有参数，含默认值、合法范围、单位、来源标注 | `src/params.py`, `config/baseline_params.json` |
| **观测层** | 把 X 披露的真实数据转成结构化时间序列 | `src/ingest.py`, `data/*.csv` |
| **计算层** | 5.2/5.3/5.7/8.4/8.5 所有公式，纯函数无副作用 | `src/engine.py` |
| **情景层** | 横向切换参数做对比，输出 4 情景矩阵 | `src/scenarios.py` |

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

### 当前版本局限
- strict 口径参数均为示意值，填入真实经营数据前只能作敏感性对照
- 单用户模型，未建模用户分层（cashback 重度套利 vs. 普通用户混合）
- 订阅收入使用单一基准值，未完整区分 Premium / Super / Ultra 多档
- 地理差异仅标记 NY 零利率，未完整建模各州边际成本差异
- 时间维度以年度为口径；`--csv` 输出各观测点的时间序列（CLI 文本形态，趋势图待下版）

### 内置情景组（v1.2.0）
- `BUILTIN_SCENARIOS`：A/B/C/D 四情景（历史基准，保留兼容）
- `QUALIFICATION_SCENARIOS`（四象限名实对齐）：Q（合格+订阅 6%）/ DD_FREE_6（合格+免订阅 · 最伤路径）/ NQ（非合格+订阅 4%）/ NQ_LOW_SUB（非合格+免订阅）
- `GEO_SCENARIOS`：US-合格 / NY（0% 利率）/ NY-非合格
- `SENSITIVITY_SCENARIOS`：CB 高/基准/低（3%/2%/1%）、Sub $395/$360/$0
- **最伤路径归因**：`scenarios.dd_free_breakdown(flat)` 拆解免订阅缺口 −$360；**严格口径归因**：`strict_engine.dual_view(flat, strict)` 输出双轨对照与五项差额归因
- CLI 中显示为第 4b/4b-2/4c/4d/8b 节；编程接口 `scenarios.run_all_extended(flat)` / `strict_engine.dual_view()`

### 口径说明（避免误用）
- **funding_yield / asset_yield / NFC 三者不可互换**：`funding_yield` 是资金收益基准 / 机会成本锚点（report 口径用于息差与 OSB）；`asset_yield` 是 strict 口径资产负债表上的**实际资产端收益率**；`NFC` 是资产负债表实际净资金成本（利息支出 − 净资产收益 + 附属成本）。strict 的 NFC 不再直接用 `funding_yield`，该参数仅保留给 OSB 利差计算。
- **claim_rate 的含义**：当前 strict 把 `claim_rate=0.95` 直接作为返现成本折减系数（视为「最终形成成本的比例」）。但它可能是领取率、兑换率或负债形成率——若权益已发放只是未领取，可能已形成平台负债，不能简单视为零成本。后续应拆成「权益产生比例 / 实际领取率 / 过期失效率 / 退款冲回比例 / 预算封顶」五段。
- **订阅 35% 增量归因是示意假设**：`incremental_subscription_ratio=0.35` 需通过用户行为数据、转化实验、订阅前后对照验证；应区分「原本就订阅 / 因 X Money 订阅 / 因 X Money 升级档位 / 只用不订阅」四类用户。
- **strict 参数均为 assumed**：公式更细 ≠ 数据更准。填入真实经营数据前，strict 输出只能作敏感性对照，不可作为结论引用。

### 用户群体模型路线图（后续重点）
当前为单用户模型，下一阶段应转为群体加权模型，而非继续增加单个情景。建议至少分五类并按人数/余额/交易/资格/返现行为加权：

| 用户类型 | 余额 | 消费 | 订阅 |
|---|---|---|---|
| A | 高 | 低 | 订阅 |
| B | 高 | 高 | 订阅 |
| C | 低 | 高 | 订阅 |
| D | 高 | 低 | 免订阅、工资直存 |
| E | 低 | 低 | 免订阅 |

### 推荐下个版本加入
1. **用户群体加权模型** — 按上表五类用户加权，回答 X Money 整体（而非单用户）商业模式是否成立
2. **返现五段式** — 权益产生 / 领取 / 失效 / 退款冲回 / 预算封顶分开建模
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
