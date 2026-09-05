"""观测数据接入层。

设计意图
--------
报告 v1.2 的 8.9 节把数据分成「公开可得」与「不可得」两类。持续分析的核心动作就是：
每当有新的公开数据（X 调整 APY、变更返现条款、披露用户数、美联储加息降息……），
往 observations.csv 追加一行，重跑模型，看哪些结论翻转了。

本层只负责读取与基本清洗，不做业务判断。

WorkBuddy generated.
"""

from __future__ import annotations

import csv
import os
import re

DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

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
        if not DATE_RE.match(as_of or ""):
            issues.append("第 %d 行 as_of 格式应为 YYYY-MM-DD，当前：%r" % (i, as_of))
        if as_of in seen:
            issues.append("第 %d 行 as_of 重复：%s（同一天多行请用 note 区分）" % (i, as_of))
        seen.add(as_of)
        for col in REQUIRED_COLUMNS:
            if not row.get(col):
                issues.append("第 %d 行缺少 %s" % (i, col))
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
