# 数据来源与口径边界（Provenance）

> v1.2.0 新增。目的：明确区分「真实公开披露」「基于公开数据推导」「人为设定示意」三类数据，
> 防止把历史假设喂进 CSV 后误当成真实经营数据。

## 一、三类来源定义

| 类别 | 标记（status） | 含义 | 可否作为事实引用 |
|---|---|---|---|
| 公开披露 | `public` / `public_approx` | X 官方条款页、公开定价等可直接查证 | 是（注明日期） |
| 公开推导 | `derived` | 由公开数据 + 明确公式推导（如 FOMC 利率锚） | 有条件（附推导） |
| 示意假设 | `assumed` / `assumed_unverified` / `illustrative` | 无公开数据，人为设定用于演示 | **否** |

## 二、基准参数逐字段归属（config/baseline_params.json）

### 公开披露（public / public_approx）

| 参数 | 值 | 来源 |
|---|---|---|
| `product.user_apy` | 6% | X 官方利率页（2026-12-01 生效） |
| `product.apy_tier1_rate` / `cap` / `tier2_rate` | 6% / $150k / 4% | X 官方（2026-12-01） |
| `product.apy_base_rate` | 4% | X 官方（非合格基础利率） |
| `product.cashback_nominal` | 3% | X 官方 nominal（up to 3%） |
| `product.premium_annual_fee` | $360 | X 订阅档公开定价（档位有差异，故 approx） |
| `coverage.ny_zero_apy` | true | X 官方条款：NY 居民 0% |
| `coverage.ny_ma_live` | true | 公开报道（2026 下半年） |

### 公开推导（derived）

| 参数 | 值 | 推导 |
|---|---|---|
| `funding.funding_yield` | 4% | FOMC 目标区间 3.75–4.00% + HYSA 市场约 4.2% 的锚定（含判断成分） |
| `policy.target_cashback_headroom` | 0 | = affordable_cashback_rate − cashback_effective |

### 示意假设（assumed / assumed_unverified）——不可当事实

| 参数 | 值 | 为何是假设 |
|---|---|---|
| `product.cashback_effective` | 2% | MCC 排除、资格、领取率的综合估计，X 未披露 |
| `value.eco_value_annual` | $100 | Creator/Ads 增量价值，无公开数据 |
| `value.ltv_base_3y` / `ltv_money_3y` / `ltv_incremental_3y` | $1500 / $2350 / $850 | 用户价值示意，增量为差额且**未经验证** |
| `behavior.avg_balance` | $10,000 | 户均余额不可得 |
| `behavior.annual_spend` | $20,000 | = 400 笔 × $50，均笔本身是假设 |
| `behavior.primary_account_ratio` | 0.5 | 主账户 vs 第二钱包占比无公开数据，最大未量化变量 |
| `payments.interchange_rate` | 0.5% | Durbin 受限档估算，合作行实际档位需观察 |
| `payments.avg_ticket` / `annual_txn_count` | $50 / 400 | 测算口径，非披露值 |
| `costs.ops_cost_annual` | $50 | 银行/运营/风控合计示意 |
| `costs.risk_cost_annual` | $0 | 预留位，当前为 Gross 口径 |
| `policy.min_subsidy_roi` | 5.0 | 资本配置门槛示意 |

## 三、观测模板逐行 provenance（data/observations_template.csv）

| as_of | 原 source | 修正后 source | provenance | 真实/示意分界 |
|---|---|---|---|---|
| 2025-12-31 | ~~X_Corp_10Q~~ | `ILLUSTRATIVE_NOT_10Q` | `illustrative_assumption` | **整行示意**，非 SEC 10-Q 披露数字。原标记误导，已纠正 |
| 2026-06-30 | ~~X_Corp_10Q_FedReanchor~~ | `FED_REANCHOR_ASSUMED` | `derived_from_public_fed_plus_assumed_balance` | 仅 funding_yield 的 4.5%→锚定 FOMC；余额/消费仍示意 |
| 2026-12-01 | `X_Money_public_terms` | 保持 | `public_terms_rate_plus_assumed_behavior` | 仅 APY 分层/资格/NY 条款来自官方；余额/消费/成本仍示意 |

> 关键：`source` 列现在标注**该行整体的数据性质**，`provenance` 列标注**推导路径**。
> 二者都不意味着该行所有字段都是公开数据。逐字段归属始终以第二节的 status 表为准。

## 四、喂数时的边界规则（v1.2.3 更新：默认阻断）

1. **统一出口**：`main.py` 与 `export_html.py` 都调用 `ingest.load_and_validate_observations()`，
   一次完成 CSV 读取 → 结构校验（`validate_observations`）→ 取值域校验（`validate_values`）→
   严格参数转换 → 来源标注。两个入口规则完全一致，不再有"HTML 出口宽松转换"的旁路。
2. **默认阻断**：任一结构/取值告警（无效日期、缺必需列、重复日期、越界、非法布尔、
   NaN/Infinity、消费-笔数-客单价不自洽、缺日期行）默认 `exit=2` 阻断，不再"告警后采用"。
   `--force-observations` 仅放行结构/取值告警；非法布尔与非有限数值在严格转换阶段仍被拒绝。
3. **严格转换为主**：主流程 `apply_overrides(strict=True)` / `time_series(strict=True)`
   使用 `_coerce_strict`；宽松 `_coerce` 仅为兼容历史测试保留，不参与喂数主流程。
4. 任何被 `overridden_from` 记录的字段，其新值来源沿用该行的 provenance——
   **示意值覆盖后仍是示意值**，不会因为进了 CSV 就变成观测事实。
5. 对外引用结论时，须同时披露该结论依赖的参数中 `assumed` 类占比。

## 五、v1.2.3 新增数据的来源边界

- `config/cohort_params.json`（五类用户人数/余额/消费/uplift、市场利率/返现对照）全部为 `assumed` 示意值，
  **不可作为 X Money 实际用户结构或整体盈亏结论**；`src/cohort_engine.py` 的输出仅作结构性演示。
- `config/strict_params.json` v1.2.0 新增的 `network_interchange_per_txn` / `earned_ratio` /
  `redemption_ratio` / `expired_ratio` / `reversal_ratio` 均为 `assumed`；
  `regulated_base_per_txn` / `regulated_proportional` 等 Reg II 字段为 `public`（12 CFR 235.9），
  但"监管上限"与"实际网络费率"必须区分，前者不是后者。

## 六、v1.2.4 新增数据的来源边界

- `config/cohort_params.json` 的 `global_assumptions.platform_fixed_cost_annual` 为 `assumed` 示意值，
  默认 **0**（不进入主口径汇总，仅用于规模效应摊薄分析）。填入真实固定成本前，规模效应结论只能作结构性演示。
- 盈亏平衡点（市场 APY / 市场返现 / 订阅费临界值）与"平台可承受 APY"均由上述 assumed 参数解析或数值求解得出，
  是**模型内部临界值**，不是 X Money 公开承诺或市场报价。
- 付费 vs 免订阅对照须使用同余额配对（A vs D）；群体整体平均受 E 类低余额长尾影响，不可直接回答
  "免订阅是否更容易亏损"。

## 七、v1.3.0 新增数据的来源边界

- `config/cohort_params.json` 新增的每类 `avg_ticket`、`cashback_nominal_unsubscribed` 与
  `subscription_apy_bonus` 均为 `assumed` 示意值。交易笔数由消费/客单价推导，不是观测事实。
- `config/strict_params.json` 新增的 `card_program`、`network_rate_category_adjustments`、
  `exempt_category_multiplier` 均为 `assumed` 示意值。Regulation II 的监管上限字段仍为 `public`
  （12 CFR 235.9），但**实际网络费率与豁免资格必须来自具体发行行合同/监管认定**，当前仅为结构演示。
- Cashback 负债分列（Earned Liability / Cash Redeemed / Expired / Reversed / Capped / Liability Balance）
  由 assumed 比例推导，恒等式成立不代表真实负债余额；`redemption_ratio + expired_ratio = 1` 为强制约束。
- CSV 接入状态 `missing_file` / `empty_file` 一律阻断；`not_specified` 才使用基准参数，
  不存在"悄悄沿用旧基准"的情形。
