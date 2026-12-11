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
    """读取观测 CSV，返回按 as_of 升序排列的行列表。"""
    if not os.path.exists(path):
        return []
    rows = []
    with open(path, "r", encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        for raw in reader:
            row = {k: (v.strip() if isinstance(v, str) else v) for k, v in raw.items()}
            if not row.get("as_of"):
                continue
            rows.append(row)
    rows.sort(key=lambda r: r.get("as_of", ""))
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


def _to_float(raw):
    """把观测值转成 float，失败返回 None。"""
    if raw is None or (isinstance(raw, str) and raw.strip() == ""):
        return None
    try:
        return float(str(raw).replace("%", "").replace("$", "").replace(",", "").strip())
    except ValueError:
        return None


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
            val = _to_float(raw)
            if val is None:
                issues.append("第 %d 行 %s=%r 非数值" % (i, col, raw))
                continue
            if "%" in str(raw) and hi is not None:
                val = val / 100.0
            if lo is not None and val < lo:
                issues.append("第 %d 行 %s=%s 越界（%s）" % (i, col, raw, desc))
            if hi is not None and val > hi:
                issues.append("第 %d 行 %s=%s 越界（%s）" % (i, col, raw, desc))

        # 布尔字段合法值（拒绝 maybe/空串之类被宽松版静默转 False）
        for col in P.BOOL_FIELDS:
            if col in row and row.get(col) not in (None, "") and not P.is_valid_bool(row[col]):
                issues.append("第 %d 行 %s=%r 非合法布尔值" % (i, col, row[col]))

        # 年消费与笔数一致性：avg_ticket × annual_txn_count ≈ annual_spend（容差 20%）
        spend = _to_float(row.get("annual_spend"))
        ticket = _to_float(row.get("avg_ticket"))
        txns = _to_float(row.get("annual_txn_count"))
        if None not in (spend, ticket, txns) and ticket > 0 and txns > 0:
            implied = ticket * txns
            if spend > 0 and abs(implied - spend) / spend > 0.20:
                issues.append(
                    "第 %d 行消费与笔数不自洽：annual_spend=%s，但 avg_ticket×annual_txn_count=%.0f（偏差>20%%）"
                    % (i, row.get("annual_spend"), implied)
                )
    return issues


def latest(rows: list):
    """取最新一条观测。"""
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
