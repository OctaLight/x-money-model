# X Money 数据分析模型

> 基于《X Money 战略与商业模式分析 v1.2》构建的**可复算、可持续喂数**的四层模型。

---

## 项目目标

把报告里散落的示意假设和公式抽离出来，变成：

1. **可复算** — 用代码精确复现 v1.2 全部关键数字，支持断言回归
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
│   └── baseline_params.json           # 全部示意假设的单一来源（SoT）
├── data/
│   └── observations_template.csv      # 观测数据模板（可覆盖列见 OBSERVATION_MAP）
├── src/
│   ├── __init__.py
│   ├── params.py                      # 参数层：定义、校验、覆盖
│   ├── engine.py                      # 计算层：所有公式与口径（含 v1.2 修正）
│   ├── scenarios.py                   # 情景层：四情景 + 敏感性矩阵 + 时间序列
│   └── ingest.py                      # 数据接入：CSV 读取、校验、diff
├── output/
│   └── model_report.html              # export_html.py 的输出（每次重跑覆盖）
└── tests/
    ├── test_reproduce.py              # 23 项回归断言
    └── test_ingest.py                 # 观测层测试：CSV 读取/校验/diff/覆盖集成
```

---

## 快速开始

```bash
# 复现报告 v1.2 全部数字 + 自动回归校验
python main.py

# 用观测数据覆盖示意值 + 输出时间序列
python main.py --csv data/your_quarterly_data.csv

# 跳过回归断言（只想看数字）
python main.py --no-assert

# 单独跑回归测试（23 项断言）
python tests/test_reproduce.py

# 单独跑观测层测试（CSV 读取/校验/diff/覆盖）
python tests/test_ingest.py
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
| Card 层警示 | `ic = tx × (0.21% + 0.05%×$50 + 1%) ≈ $100/yr` (Durbin)<br>`ic_exempt = tx × (0.15% + 0.8%) ≈ $220/yr` | 借记卡网络收入 |

---

## 数据契约（什么是示意假设、什么是可观测）

> 参数键名以 `config/baseline_params.json` 与 `src/params.py` 的 `OBSERVATION_MAP` 为唯一权威，本文档与其保持一致。

### 示意假设（不可得，需定期回校）
- `premium_annual_fee`: Premium+ 年化收入（当前 $395，注：另有 $168 版本在流传）
- `cashback_nominal` / `cashback_effective`: 名义与实际生效费率（3% 名义 vs 1–2% 实际）
- `interchange_rate`: 受 Durbin 限制的实测互换费率
- `eco_value_annual`: 含蓄的间接经济价值
- `ltv_incremental_3y`: 增量 LTV（需 X 不公开）

### 可观测（X 披露后可直接覆盖）

`--csv` 观测文件按白名单覆盖，支持列（即 `OBSERVATION_MAP`，共 19 个）：

| 类别 | 可覆盖列 |
|---|---|
| 利率/费率 | `user_apy`, `funding_yield`, `interchange_rate`, `cashback_nominal`, `cashback_effective` |
| 收入/成本 | `premium_annual_fee`, `ops_cost_annual`, `risk_cost_annual`, `eco_value_annual` |
| 行为/余额 | `avg_balance`, `annual_spend`, `avg_ticket`, `annual_txn_count` |
| LTV | `ltv_base_3y`, `ltv_money_3y`, `ltv_incremental_3y`, `ltv_horizon_years` |
| 策略/其他 | `primary_account_ratio`, `min_subsidy_roi` |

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

建议 git tag 每个重大参数版本（v1.2-baseline / v2.0-after-X-Q3-earnings），便于回放。

---

## 局限与扩展方向

### 当前版本局限
- 单用户模型，未建模用户分层（cashback 重度套利 vs. 普通用户混合）
- Premium+ 收入固定，未区分 Premium / Premium+ 两档
- 无地理分层（NY/MA 未上线 vs. 已上线州的边际成本差异）
- 时间维度以年度为口径；`--csv` 时输出各观测点的关键指标时间序列（CLI 文本形态，趋势图待下版）

### 推荐下个版本加入
1. **用户异质性** — 按 `cashback_claim_rate` 把用户分三档（0%/50%/95%）
2. **季度滚动趋势图** — 在 HTML 报告中渲染时间序列图表（`scenarios.time_series()` 已提供）
3. **监管路径** — EU EMI 牌照申请状态监测、MiCA 合规成本估算
4. **竞品基准** — 自动接入 Chime / Robinhood / SoFi 公开利率表

---

## 来源标注

报告中所有数据的出处（节选）：
- 6% APY、Cross River Bank：X 官方公告 2026-08
- 3% Cashback 名义：X 应用注册页面 2026-08
- 覆盖 41 州 + DC，缺 NY/MA：X 帮助中心地理可用列表
- Federal Funds Rate 3.50–3.75%：FOMC 2026-09 声明
- 市场最优 HYSA 4.21%：Bankrate 全国调查 2026-09
- Durbin 互换费基线 + 豁免档：Federal Reserve Regulation II

---

*仅供研究用途，基于公开信息与示意假设建模，不构成投资建议。*
