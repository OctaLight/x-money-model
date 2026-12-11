"""观测层测试：CSV 读取、校验、diff、参数覆盖与时间序列集成。

覆盖「可持续喂数」核心路径，风格与 test_reproduce.py 一致（无 pytest 依赖）。
运行：python tests/test_ingest.py
"""
from __future__ import annotations

import csv
import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src import ingest as I
from src import params as P
from src import scenarios as S

PASSED = 0
FAILED = 0
FAILS = []

HEADER = ["as_of", "source", "confidence", "funding_yield", "avg_balance", "note"]
ROW1 = {"as_of": "2026-06-30", "source": "10Q", "confidence": "medium",
        "funding_yield": "0.045", "avg_balance": "12500", "note": "cut 25bp"}
ROW2 = {"as_of": "2026-09-05", "source": "10Q", "confidence": "high",
        "funding_yield": "0.04", "avg_balance": "10000", "note": "anchor 3.50-3.75%, hold"}


def chk(label: str, actual, expected) -> None:
    global PASSED, FAILED
    ok = actual == expected
    mark = "OK  " if ok else "FAIL"
    print(f"  [{mark}] {label:<44} 实测 {actual!r:<28} 期望 {expected!r}")
    if ok:
        PASSED += 1
    else:
        FAILED += 1
        FAILS.append(label)


def write_csv(path: str, rows: list) -> None:
    with open(path, "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=HEADER)
        w.writeheader()
        for r in rows:
            w.writerow(r)


def test_read_observations() -> None:
    print("\n[TEST 1] read_observations：读取、排序、清洗")
    with tempfile.TemporaryDirectory() as td:
        p = os.path.join(td, "obs.csv")
        write_csv(p, [ROW2, ROW1])  # 乱序写入
        rows = I.read_observations(p)
        chk("按 as_of 升序", [r["as_of"] for r in rows], ["2026-06-30", "2026-09-05"])
        chk("行数", len(rows), 2)
        chk("字段值清洗", rows[0]["funding_yield"], "0.045")
        chk("note 含逗号被正确引用", rows[1]["note"], "anchor 3.50-3.75%, hold")
    chk("文件缺失返回空", I.read_observations(os.path.join(tempfile.gettempdir(), "nope_missing.csv")), [])


def test_missing_date_not_dropped() -> None:
    """P0-2：缺日期行不得在读取阶段被静默丢弃，必须保留供校验拦截。"""
    print("\n[TEST 1b] P0-2：缺失日期行不被静默丢弃")
    with tempfile.TemporaryDirectory() as td:
        p = os.path.join(td, "obs_bad.csv")
        with open(p, "w", encoding="utf-8", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=HEADER)
            w.writeheader()
            w.writerow(ROW1)
            w.writerow(dict(ROW2, as_of=""))          # 空日期
            w.writerow(dict(ROW2, as_of="2027-01-01"))  # 另一有效行
        rows = I.read_observations(p)
        chk("缺日期行被保留（行数=3）", len(rows), 3)
        issues = I.validate_observations(rows)
        chk("缺日期触发结构告警", len(issues) >= 1, True)
        chk("告警含 as_of 关键字", any("as_of" in m for m in issues), True)
        chk("缺日期行被识别为无效", I.is_valid_date(""), False)
        # 只有一行异常数据：validate 仍报错，不会"校验通过"
        single = [dict(ROW2, as_of="")]
        chk("单行异常也被拦截", len(I.validate_observations(single)) >= 1, True)
        chk("字段完全缺失（无 as_of 键）被拦截",
            len(I.validate_observations([{"source": "x", "confidence": "high"}])) >= 1, True)


def test_validate_observations() -> None:
    print("\n[TEST 2] validate_observations：日期、必需列、重复")
    chk("合法数据无警告", I.validate_observations([dict(ROW1), dict(ROW2)]), [])
    bad_date = [dict(ROW1, as_of="2026/06/30"), dict(ROW2)]
    chk("日期格式警告 1 条", len(I.validate_observations(bad_date)), 1)
    dup = [dict(ROW1), dict(ROW1)]
    chk("重复日期警告 1 条", len(I.validate_observations(dup)), 1)
    missing_col = [{"as_of": "2026-06-30", "source": "10Q"}]
    chk("缺 confidence 警告 1 条", len(I.validate_observations(missing_col)), 1)


def test_diff() -> None:
    print("\n[TEST 3] diff：相邻观测变化检测")
    rows = [dict(ROW1), dict(ROW2)]
    d = I.diff(rows)
    chk("diff 段数", len(d), 1)
    chk("变化字段集合", sorted(d[0]["changed"].keys()), ["avg_balance", "funding_yield"])
    chk("字段变化值", d[0]["changed"]["funding_yield"], {"from": "0.045", "to": "0.04"})
    chk("元字段不入 diff", "note" in d[0]["changed"], False)


def test_apply_overrides() -> None:
    print("\n[TEST 4] apply_overrides：覆盖、日志、空值跳过")
    cfg = json.loads((ROOT / "config/baseline_params.json").read_text(encoding="utf-8"))
    updated, log = P.apply_overrides(cfg, {"funding_yield": "0.035", "avg_balance": "20000"})
    flat = P.flatten(updated)
    chk("funding_yield 覆盖", flat["funding.funding_yield"], 0.035)
    chk("avg_balance 覆盖", flat["behavior.avg_balance"], 20000)
    chk("覆盖日志 2 条", len(log), 2)
    chk("日志记录旧值", log[0]["old"], 0.04)
    updated2, log2 = P.apply_overrides(cfg, {"funding_yield": None})
    chk("空值不覆盖", P.flatten(updated2)["funding.funding_yield"], 0.04)
    chk("空值无日志", len(log2), 0)


def test_unknown_columns() -> None:
    print("\n[TEST 5] unknown_override_columns：未知列告警（F1）")
    chk("已知列不告警", P.unknown_override_columns(
        {"funding_yield": "0.04", "avg_balance": "10000"}), [])
    chk("source 不计入未知列", P.unknown_override_columns(
        {"funding_yield": "0.04", "source": "10Q"}), [])
    chk("未知列被识别并排序", P.unknown_override_columns(
        {"total_users": "1000", "tx_volume": "2e6", "funding_yield": "0.04"}),
        ["total_users", "tx_volume"])
    chk("全部未知列", P.unknown_override_columns(
        {"msm_share": "0.1", "ad_revenue": "50"}), ["ad_revenue", "msm_share"])


def test_template_and_time_series() -> None:
    print("\n[TEST 6] 模板 CSV 完整性 + time_series 集成")
    rows = I.read_observations(str(ROOT / "data/observations_template.csv"))
    chk("模板 3 行", len(rows), 3)
    chk("模板无 None 脏列（note 逗号已加引号）", all(None not in r for r in rows), True)
    chk("模板通过校验", I.validate_observations(rows), [])
    cfg = json.loads((ROOT / "config/baseline_params.json").read_text(encoding="utf-8"))
    flat = P.flatten(cfg)
    ts = S.time_series(flat, rows)
    chk("时间序列长度 = 观测行数", len(ts), 3)
    chk("按 as_of 升序", [t["as_of"] for t in ts], [r["as_of"] for r in rows])
    chk("每点含净贡献", all("net_contribution" in t["result"] for t in ts), True)
    chk("首点沿用 v1.1 假设 (yield 5%)", ts[0]["result"]["funding_yield"], 0.05)
    chk("末点与基准一致 (yield 4%)", ts[-1]["result"]["funding_yield"], 0.04)
    chk("末行 premium 对齐 v1.1.2 ($360)", int(rows[-1]["premium_annual_fee"]), 360)
    chk("末行 cashback 对齐 v1.1.2 (2%)", float(rows[-1]["cashback_effective"]), 0.02)
    chk("模板含分层 APY 列", "apy_tier1_cap" in rows[-1], True)
    chk("模板含资格/NY 观测列", "is_qualified" in rows[-1] and "is_ny_resident" in rows[-1], True)
    chk("末点分层假设不改变小余额有效 APY", round(ts[-1]["result"]["user_apy"], 6), 0.06)


def test_finite_numbers() -> None:
    """P0-3：NaN / Infinity 必须被拒绝，正常数值通过。"""
    print("\n[TEST 7] P0-3：有限数值校验（NaN/Infinity 拒绝）")
    row = {"as_of": "2026-12-01", "source": "x", "confidence": "high"}
    for token in ("nan", "NaN", "inf", "-inf", "Infinity"):
        chk(f"{token} 被拒绝", len(I.validate_values([dict(row, funding_yield=token)])) >= 1, True)
    chk("正常小数通过", I.validate_values([dict(row, funding_yield="0.045")]), [])
    chk("正常百分比通过", I.validate_values([dict(row, funding_yield="4.5%")]), [])
    # strict coerce 同步拒绝非有限数
    cfg = json.loads((ROOT / "config/baseline_params.json").read_text(encoding="utf-8"))
    chk("strict coerce 拒绝 NaN", _raises_ingest(lambda: P.apply_overrides(cfg, {"funding_yield": "nan"}, strict=True)), True)
    chk("strict coerce 拒绝 inf", _raises_ingest(lambda: P.apply_overrides(cfg, {"funding_yield": "inf"}, strict=True)), True)


def test_spend_txn_consistency() -> None:
    """P0-4：零消费↔零笔数、有笔数必有客单价、三者恒等。"""
    print("\n[TEST 8] P0-4：消费/笔数/客单价一致性")
    row = {"as_of": "2026-12-01", "source": "x", "confidence": "high"}
    chk("零消费+正笔数被拦截",
        len(I.validate_values([dict(row, annual_spend="0", annual_txn_count="400")])) >= 1, True)
    chk("有消费+零笔数被拦截",
        len(I.validate_values([dict(row, annual_spend="20000", annual_txn_count="0")])) >= 1, True)
    chk("有笔数+零客单价被拦截",
        len(I.validate_values([dict(row, annual_txn_count="400", avg_ticket="0")])) >= 1, True)
    chk("三者自洽通过",
        I.validate_values([dict(row, annual_spend="20000", annual_txn_count="400", avg_ticket="50")]), [])
    chk("三者不自洽被拦截",
        len(I.validate_values([dict(row, annual_spend="20000", annual_txn_count="100", avg_ticket="50")])) >= 1, True)


def test_unified_loader() -> None:
    """P0-1：统一数据出口——两入口共用，blocked/strict 转换/来源标注一致。"""
    print("\n[TEST 9] P0-1：load_and_validate_observations 统一接入")
    cfg = json.loads((ROOT / "config/baseline_params.json").read_text(encoding="utf-8"))
    # 正常模板：通过、有 flat、有时间序列、有 provenance
    good = I.load_and_validate_observations(str(ROOT / "data/observations_template.csv"), cfg)
    chk("模板不阻断", good["blocked"], False)
    chk("模板 ok", good["ok"], True)
    chk("模板返回 flat", good["flat"] is not None, True)
    chk("模板返回时间序列", len(good["time_series"]), 3)
    chk("模板含 provenance 标注", bool(good["provenance"]), True)
    # 脏数据：NaN 阻断
    with tempfile.TemporaryDirectory() as td:
        p = os.path.join(td, "nan.csv")
        with open(p, "w", encoding="utf-8", newline="") as fh:
            fh.write("as_of,source,confidence,funding_yield\n2026-12-01,x,high,nan\n")
        bad = I.load_and_validate_observations(p, cfg)
        chk("NaN 阻断", bad["blocked"], True)
        chk("NaN 有 issues", len(bad["issues"]) >= 1, True)
        chk("阻断时无 flat", bad["flat"], None)
        # force 也不能绕过 NaN（严格转换阶段仍失败）
        forced = I.load_and_validate_observations(p, cfg, force=True)
        chk("force 仍拦截 NaN", forced["blocked"], True)
        # 缺日期行：结构校验阻断
        p2 = os.path.join(td, "nodate.csv")
        with open(p2, "w", encoding="utf-8", newline="") as fh:
            fh.write("as_of,source,confidence,funding_yield\n,x,high,0.04\n")
        nd = I.load_and_validate_observations(p2, cfg)
        chk("缺日期阻断", nd["blocked"], True)
        chk("缺日期行被保留", len(nd["rows"]), 1)


def test_csv_input_states() -> None:
    """v1.3.0（P1）：未指定 / 文件不存在 / 空数据行 / 正常导入 显式区分。"""
    print("\n[TEST 10] P1：CSV 接入边界状态（v1.3.0）")
    cfg = json.loads((ROOT / "config/baseline_params.json").read_text(encoding="utf-8"))
    none = I.load_and_validate_observations(None, cfg)
    chk("未指定 CSV → 使用基准不阻断", (none["input_state"], none["blocked"], none["ok"]),
        ("not_specified", False, True))
    chk("未指定时无 rows", none["rows"], [])
    with tempfile.TemporaryDirectory() as td:
        missing = os.path.join(td, "does_not_exist.csv")
        miss = I.load_and_validate_observations(missing, cfg)
        chk("指定不存在文件 → 阻断", (miss["input_state"], miss["blocked"]), ("missing_file", True))
        chk("不存在文件有接入告警", any("不存在" in m for _, m in miss["issues"]), True)
        chk("force 也不能绕过文件不存在",
            I.load_and_validate_observations(missing, cfg, force=True)["blocked"], True)
        empty = os.path.join(td, "header_only.csv")
        with open(empty, "w", encoding="utf-8", newline="") as fh:
            fh.write("as_of,source,confidence,funding_yield\n")
        emp = I.load_and_validate_observations(empty, cfg)
        chk("只有表头 → 阻断", (emp["input_state"], emp["blocked"]), ("empty_file", True))
        chk("空文件有接入告警", any("没有数据行" in m for _, m in emp["issues"]), True)
        chk("force 也不能绕过空文件",
            I.load_and_validate_observations(empty, cfg, force=True)["blocked"], True)
        good = I.load_and_validate_observations(str(ROOT / "data/observations_template.csv"), cfg)
        chk("正常文件 → loaded 且不阻断", (good["input_state"], good["blocked"]), ("loaded", False))


def _raises_ingest(fn) -> bool:
    try:
        fn()
        return False
    except Exception:
        return True


def main() -> int:
    for t in (test_read_observations, test_missing_date_not_dropped, test_validate_observations,
              test_diff, test_apply_overrides, test_unknown_columns, test_template_and_time_series,
              test_finite_numbers, test_spend_txn_consistency, test_unified_loader,
              test_csv_input_states):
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
