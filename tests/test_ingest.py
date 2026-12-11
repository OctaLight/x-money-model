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


def main() -> int:
    for t in (test_read_observations, test_validate_observations, test_diff,
              test_apply_overrides, test_unknown_columns, test_template_and_time_series):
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
