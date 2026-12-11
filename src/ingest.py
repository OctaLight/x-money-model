"""观测数据接入层。

设计意图
--------
报告 v1.2 的 8.9 节把数据分成「公开可得」与「不可得」两类。持续分析的核心动作就是：
每当有新的公开数据（X 调整 APY、变更返现条款、披露用户数、美联储加息降息……），
往 observations.csv 追加一行，重跑模型，看哪些结论翻转了。

本层只负责读取与基本清洗，不做业务判断。
"""

from __future__ import annotations

import csv
import datetime
import math
import os
import re

DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def is_valid_date(s: str) -> bool:
    """v1.2.1：真日期校验——YYYY-MM-DD 格式 + 日历有效性（拒绝 2026-99-99）。"""
    if not isinstance(s, str) or not DATE_RE.match(s):
        return False
    try:
        datetime.date.fromisoformat(s)
        return True
    except ValueError:
        return False

REQUIRED_COLUMNS = ("as_of", "source", "confidence")


def read_observations(path: str) -> list:
    """读取观测 CSV，返回按 as_of 升序排列的行列表。

    v1.2.3（P0-2）：不再静默丢弃缺少 as_of 的行。缺日期是数据缺陷，必须保留
    并交给 validate_observations() 统一拦截，否则坏行在读取阶段"消失"后会
    出现"校验通过"的假象。排序对缺失/异常日期做健壮处理。
    """
    if not os.path.exists(path):
        return []
    rows = []
    with open(path, "r", encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        for raw in reader:
            row = {k: (v.strip() if isinstance(v, str) else v) for k, v in raw.items()}
            # 保留所有行（含缺失 as_of），由校验层统一判定并阻断
            rows.append(row)
    rows.sort(key=lambda r: str(r.get("as_of") or ""))
    return rows


def validate_observations(rows: list) -> list:
    """基本校验：日期格式、缺失必需列。返回问题列表。"""
    issues = []
    seen = set()
    for i, row in enumerate(rows, start=1):
        as_of = row.get("as_of", "")
        if not is_valid_date(as_of):
            issues.append("第 %d 行 as_of 非有效日期（须为 YYYY-MM-DD 且日历有效），当前：%r" % (i, as_of))
        if as_of in seen:
            issues.append("第 %d 行 as_of 重复：%s（同一天多行请用 note 区分）" % (i, as_of))
        seen.add(as_of)
        for col in REQUIRED_COLUMNS:
            if not row.get(col):
                issues.append("第 %d 行缺少 %s" % (i, col))
    return issues


def is_finite_number(value) -> bool:
    """P0-3：有限数值判定——拒绝 NaN / ±Infinity（它们能过 float() 但会污染计算）。"""
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _to_float(raw):
    """把观测值转成有限 float，失败或非有限数返回 None。"""
    if raw is None or (isinstance(raw, str) and raw.strip() == ""):
        return None
    try:
        num = float(str(raw).replace("%", "").replace("$", "").replace(",", "").strip())
    except (ValueError, TypeError):
        return None
    return num if math.isfinite(num) else None


def validate_values(rows: list) -> list:
    """v1.2.0 修正代码问题3：数值范围 / 布尔合法 / 消费-笔数一致性校验。

    与 validate_observations 分开：后者只查结构，本函数查取值域。
    返回问题列表，空列表表示通过。所有校验仅针对实际出现的列。
    """
    from . import params as P

    issues = []
    for i, row in enumerate(rows, start=1):
        for col, (lo, hi, desc) in P.OBSERVATION_BOUNDS.items():
            if col not in row:
                continue
            raw = row.get(col)
            if raw is None or (isinstance(raw, str) and raw.strip() == ""):
                continue
            # P0-3：先识别 NaN/Infinity 字面量，明确拒绝（float('nan') 能转换成功，
            # 但 NaN 与任何数比较都为 False，会绕过下面的 lo/hi 范围检查）。
            token = str(raw).strip().lower().replace("$", "").replace(",", "")
            if token in ("nan", "+nan", "-nan", "inf", "+inf", "-inf", "infinity", "+infinity", "-infinity"):
                issues.append("第 %d 行 %s=%r 非有限数值（NaN/Infinity 禁止）" % (i, col, raw))
                continue
            val = _to_float(raw)
            if val is None:
                issues.append("第 %d 行 %s=%r 非数值" % (i, col, raw))
                continue
            if "%" in str(raw) and hi is not None:
                val = val / 100.0
            # 对所有字段无条件检查：若未来新增 lo=None 的字段，不得绕过有限数约束
            if not math.isfinite(val):
                issues.append("第 %d 行 %s=%r 非有限数值（NaN/Infinity 禁止）" % (i, col, raw))
                continue
            if lo is not None and val < lo:
                issues.append("第 %d 行 %s=%s 越界（%s）" % (i, col, raw, desc))
            if hi is not None and val > hi:
                issues.append("第 %d 行 %s=%s 越界（%s）" % (i, col, raw, desc))

        # 布尔字段合法值（拒绝 maybe/空串之类被宽松版静默转 False）
        for col in P.BOOL_FIELDS:
            if col in row and row.get(col) not in (None, "") and not P.is_valid_bool(row[col]):
                issues.append("第 %d 行 %s=%r 非合法布尔值" % (i, col, row[col]))

        # P0-4：年消费 / 笔数 / 客单价 三者一致性（严格约束）
        #   AnnualSpend = avg_ticket × annual_txn_count
        spend = _to_float(row.get("annual_spend"))
        ticket = _to_float(row.get("avg_ticket"))
        txns = _to_float(row.get("annual_txn_count"))
        spend_present = "annual_spend" in row and row.get("annual_spend") not in (None, "")
        ticket_present = "avg_ticket" in row and row.get("avg_ticket") not in (None, "")
        txns_present = "annual_txn_count" in row and row.get("annual_txn_count") not in (None, "")
        # 规则1：零消费必须对应零交易笔数（禁止"消费0但400笔"这类幽灵交易）
        if spend is not None and spend == 0 and txns is not None and txns > 0:
            issues.append("第 %d 行零消费但交易笔数为正：annual_spend=0，annual_txn_count=%s" % (i, row.get("annual_txn_count")))
        # 规则2：有消费但【显式】写了 0 笔 → 矛盾，拒绝（字段未提供不算矛盾，兼容历史模板）
        if spend_present and spend is not None and spend > 0 and txns_present and txns == 0:
            issues.append("第 %d 行有消费但交易笔数显式为 0（strict 不默认生成一笔交易）" % i)
        # 规则3：有笔数但客单价缺失/为零 → 拒绝
        if txns_present and txns is not None and txns > 0 and (not ticket_present or ticket == 0):
            issues.append("第 %d 行有交易笔数但客单价缺失或为 0（strict 不允许默认客单价）" % i)
        # 规则4：三者齐全时检验恒等式（容差 20%）
        if None not in (spend, ticket, txns) and ticket > 0 and txns > 0 and spend > 0:
            implied = ticket * txns
            if abs(implied - spend) / spend > 0.20:
                issues.append(
                    "第 %d 行消费与笔数不自洽：annual_spend=%s，但 avg_ticket×annual_txn_count=%.0f（偏差>20%%）"
                    % (i, row.get("annual_spend"), implied)
                )
    return issues


# ---------- v1.2.3（P0-1）：统一数据接入出口 ----------
# main.py 与 export_html.py 都调用本函数，杜绝两套 CSV 规则分叉。
META_FIELDS = ("as_of", "source", "confidence", "note", "provenance")


def load_and_validate_observations(path: str, cfg: dict, force: bool = False) -> dict:
    """统一数据接入：读取 → 结构校验 → 取值校验 → 严格参数转换 → 来源标注。

    v1.2.3（P0-1）：两个入口（main.py / export_html.py）共用的唯一数据出口。
    返回标准化结果字典：
      {
        "path", "rows", "ok", "issues": [(kind, msg), ...],
        "latest", "overrides", "flat", "log", "diffs", "time_series", "base_flat",
        "source", "provenance", "blocked",
      }
    blocked=True 表示校验/转换失败且未强制放行，调用方应返回退出码 2。
    force=True 时跳过结构/取值阻断，但严格转换失败仍阻断（脏布尔/非数值无法计算）。
    """
    from . import params as P
    from . import scenarios as S

    out = {
        "path": path, "rows": [], "ok": True, "issues": [], "blocked": False,
        "latest": None, "overrides": {}, "flat": None, "log": [],
        "diffs": [], "time_series": [], "base_flat": None,
        "source": "", "provenance": "", "input_state": "not_specified",
    }
    # v1.3.0（P1）：显式区分「未指定 CSV」「指定但文件不存在」「空数据行」。
    # 后两者一律阻断，不能悄悄退回 default baseline —— 用户会误以为已导入新数据。
    if not path:
        out["source"] = "baseline_params.json"
        return out
    if not os.path.isfile(path):
        out["input_state"] = "missing_file"
        out["issues"].append(("接入", "指定的 CSV 文件不存在：%s" % path))
        out["ok"] = False
        out["blocked"] = True
        return out
    rows = read_observations(path)
    out["rows"] = rows
    if not rows:
        out["input_state"] = "empty_file"
        out["issues"].append(("接入", "CSV 文件存在但没有数据行（空文件或只有表头）：%s" % path))
        out["ok"] = False
        out["blocked"] = True
        return out
    out["input_state"] = "loaded"

    struct_issues = validate_observations(rows)
    value_issues = validate_values(rows)
    all_issues = ([("结构", x) for x in struct_issues] + [("取值", x) for x in value_issues])
    out["issues"] = all_issues
    out["ok"] = not all_issues

    base_flat = P.flatten(cfg)
    out["base_flat"] = base_flat
    if all_issues and not force:
        out["blocked"] = True
        return out

    latest = latest_observation(rows)
    out["latest"] = latest
    overrides = {k: v for k, v in latest.items() if k not in META_FIELDS}
    overrides["source"] = latest.get("source", "")
    out["overrides"] = overrides
    out["source"] = latest.get("source", "")
    out["provenance"] = latest.get("provenance", "")
    out["unknown_cols"] = P.unknown_override_columns(overrides)

    try:
        updated, log = P.apply_overrides(cfg, overrides, strict=True)
        out["flat"] = P.flatten(updated)
        out["log"] = log
    except ValueError as exc:
        out["issues"].append(("转换", str(exc)))
        out["ok"] = False
        out["blocked"] = True
        return out

    try:
        out["time_series"] = S.time_series(base_flat, rows, strict=True)
    except ValueError as exc:
        out["issues"].append(("时间序列", str(exc)))
        out["ok"] = False
        out["blocked"] = True
        return out
    out["diffs"] = diff(rows)
    return out


def latest_observation(rows: list):
    """读取阶段不再丢弃缺日期行，latest 需取最后一个有效日期的行。"""
    valid = [r for r in rows if is_valid_date(str(r.get("as_of") or ""))]
    return valid[-1] if valid else (rows[-1] if rows else None)


def latest(rows: list):
    """取最新一条观测（兼容旧调用；缺日期行已由校验层处理）。"""
    return rows[-1] if rows else None


def diff(rows: list) -> list:
    """相邻观测点之间的字段变化，用于「这次数据更新改变了什么」。"""
    out = []
    for prev, cur in zip(rows, rows[1:]):
        changed = {}
        for key in cur:
            if key in ("as_of", "source", "confidence", "note"):
                continue
            if prev.get(key) != cur.get(key):
                changed[key] = {"from": prev.get(key), "to": cur.get(key)}
        if changed:
            out.append(
                {
                    "from_date": prev.get("as_of"),
                    "to_date": cur.get("as_of"),
                    "changed": changed,
                }
            )
    return out


def append_observation(path: str, row: dict, fieldnames: list) -> None:
    """追加一行观测。文件不存在时自动写入表头。"""
    exists = os.path.exists(path) and os.path.getsize(path) > 0
    with open(path, "a", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames, extrasaction="ignore")
        if not exists:
            writer.writeheader()
        writer.writerow(row)
