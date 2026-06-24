"""JSONL 读取层 + Tombstone reconcile。

设计：
- `TombstoneIndex` 在 MCP server 启动时全量扫一遍 `_tombstones/*.jsonl`，
  内存里建 uuid → max(recordedAt) 索引；后续查询 O(1) 跳过被删除的 sample。
- `JSONLReader` 按 metric + date range 读对应月份的 raw 文件。
  按 schema-v1.md §8 用 overlap 语义；自动多读一个前一个月份覆盖跨月样本。

In-memory index：MCP server long-lived，启动建索引摊销开销。
UUID → max(recordedAt) 索引：tombstone 稀疏，预扫快，查询 O(1)。
"""

from __future__ import annotations

import errno
import logging
import time
from datetime import datetime
from pathlib import Path

from pydantic import ValidationError

from . import config
from .models import HealthSampleRecord, TombstoneRecord

log = logging.getLogger(__name__)


# raw 数据在 iCloud 容器里，iOS app 写入 + macOS fileproviderd 同步过程中可能让
# 普通 read() 返回 EDEADLK（内核为防死锁主动放弃）。这里对这种特定错误做有限退避重试。
# - readlines() 一次读完，缩短文件打开窗口，降低撞 iCloud 锁的概率
# - 只对 errno == EDEADLK 重试；其他 OSError 直接抛
#
# Framing：不追求 "这次一定读到"。本轮读不到就抛错让 caller 跳过，
# 上层 aggregator 每 5 分钟跑一次，下一轮自然补读。所以总等待窗口控制在 ~8s 即可。
#
# Apple TN3150：iCloud 文件被驱逐本地缓存（dataless）时，POSIX 读也会抛 EDEADLK。
# 这种情况 retry 无效，必须等 fileproviderd 下载完。和 active-sync 锁竞争（retry 有效）
# 区分不开，所以重试耗尽时打一行诊断，便于事后判断是哪种。
_EDEADLK_RETRY_DELAYS = (0.2, 0.5, 1.0, 2.0, 4.0)  # 5 次 sleep + 首次尝试 = 6 attempts, 最坏 ~7.7s
_SF_DATALESS = 0x40000000  # macOS BSD flag，sys/stat.h


def _read_jsonl_lines(path: Path) -> list[str]:
    """读 iCloud-synced JSONL 文件。撞 EDEADLK 做有限退避重试；耗尽后记诊断再抛。"""
    last_err: OSError | None = None
    total_attempts = len(_EDEADLK_RETRY_DELAYS) + 1
    for attempt in range(total_attempts):
        try:
            with path.open() as f:
                return f.readlines()
        except OSError as e:
            if e.errno != errno.EDEADLK:
                raise
            last_err = e
            if attempt < total_attempts - 1:
                wait_s = _EDEADLK_RETRY_DELAYS[attempt]
                log.warning(
                    "EDEADLK reading %s (attempt %d/%d), retrying in %.0fms",
                    path.name, attempt + 1, total_attempts, wait_s * 1000,
                )
                time.sleep(wait_s)

    # 重试耗尽：抛错前留一行诊断，帮助区分 dataless（retry 无效）vs sync 竞争（retry 不够长）
    try:
        st = path.stat()
        flags = getattr(st, "st_flags", 0)
        mtime_iso = datetime.fromtimestamp(st.st_mtime).isoformat(timespec="seconds")
        log.error(
            "EDEADLK exhausted reading %s: is_dataless=%s size=%d mtime=%s",
            path.name, bool(flags & _SF_DATALESS), st.st_size, mtime_iso,
        )
    except OSError as diag_err:
        log.error("EDEADLK exhausted reading %s; stat also failed: %s", path.name, diag_err)

    assert last_err is not None
    raise last_err


# ---------- Tombstone Index ----------

class TombstoneIndex:
    """uuid → 最新 tombstone 的 recordedAt。"""

    def __init__(self) -> None:
        self._latest: dict[str, datetime] = {}

    def build(self, tombstones_root: Path | None = None) -> None:
        root = tombstones_root or config.TOMBSTONES_ROOT
        if not root.exists():
            log.info("Tombstones dir not found, index empty: %s", root)
            return
        loaded = 0
        for path in sorted(root.glob("*.jsonl")):
            for line in _read_jsonl_lines(path):
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = TombstoneRecord.model_validate_json(line)
                except ValidationError as e:
                    log.warning("Skipping malformed tombstone in %s: %s", path.name, e)
                    continue
                current = self._latest.get(rec.uuid)
                if current is None or rec.recordedAt > current:
                    self._latest[rec.uuid] = rec.recordedAt
                    loaded += 1
        log.info("TombstoneIndex built: %d unique uuids", len(self._latest))

    def is_deleted(self, sample: HealthSampleRecord) -> bool:
        """复活语义：若 tombstone.recordedAt > sample.recordedAt → 该 sample 被该 tombstone 覆盖。"""
        tomb_time = self._latest.get(sample.uuid)
        if tomb_time is None:
            return False
        return tomb_time > sample.recordedAt


# ---------- JSONL Reader ----------

class JSONLReader:
    def __init__(
        self,
        documents_root: Path | None = None,
        tombstones: TombstoneIndex | None = None,
    ) -> None:
        self.documents_root = documents_root or config.ICLOUD_DOCUMENTS_ROOT
        self.tombstones = tombstones or TombstoneIndex()

    def read_metric(
        self,
        metric: str,
        range_start: datetime,
        range_end: datetime,
    ) -> tuple[list[HealthSampleRecord], int, int]:
        """读 raw/{metric}/{YYYY-MM}.jsonl + 应用 tombstone reconcile + overlap 过滤 + UUID 去重。

        返回 (alive_samples, total_seen, deleted_by_tombstone)。
        coverage 信息由 caller 用于 UI / API response。

        schema-v1.md §8: 时间区间用 overlap 语义，要读"目标月份 + 前一个月"防漏跨月样本。

        Bug fix 2026-05-28：JSONL append-only 写入意味着同一 UUID 可能因 multi-sync
        被写入多次（每次 sync 重写本月内已存 sample 是常态）。schema-v1.md §6 规定
        "reconcile 按 UUID + recordedAt 排序、最新事件说了算"——之前只在 tombstone
        路径实现，普通 raw 同 UUID 多写入漏了 dedup，导致 _sum_by_source 类计算
        被乘 2-3 倍（例如多 source 并发记录的 steps/active_energy 求和会放大数倍）。
        修：collect 完所有 candidates 后按 UUID dedup，per UUID 选 recordedAt 最新的。
        """
        metric_dir = self.documents_root / "raw" / metric
        if not metric_dir.exists():
            return [], 0, 0

        months = _months_with_buffer(range_start, range_end)
        candidates: dict[str, HealthSampleRecord] = {}   # UUID → latest-wins record
        total = 0
        deleted = 0

        for month in months:
            path = metric_dir / f"{month}.jsonl"
            if not path.exists():
                continue
            for line in _read_jsonl_lines(path):
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = HealthSampleRecord.model_validate_json(line)
                except ValidationError as e:
                    log.warning("Skipping malformed sample in %s: %s", path.name, e)
                    continue
                total += 1
                if self.tombstones.is_deleted(rec):
                    deleted += 1
                    continue
                # Overlap: sample.start < range_end AND sample.end > range_start
                if rec.start >= range_end or rec.end <= range_start:
                    continue
                # UUID dedup: latest-wins by recordedAt
                existing = candidates.get(rec.uuid)
                if existing is None or rec.recordedAt > existing.recordedAt:
                    candidates[rec.uuid] = rec

        return list(candidates.values()), total, deleted


def _months_with_buffer(range_start: datetime, range_end: datetime) -> list[str]:
    """覆盖 [range_start.month - 1, range_end.month]，含前一个月 buffer。

    e.g. range = [2026-06-01, 2026-06-03] → ["2026-05", "2026-06"]
    """
    # 起点 = range_start 月份的前一个月
    year, month = range_start.year, range_start.month - 1
    if month == 0:
        year -= 1
        month = 12

    end_year, end_month = range_end.year, range_end.month
    months: list[str] = []
    while (year, month) <= (end_year, end_month):
        months.append(f"{year:04d}-{month:02d}")
        month += 1
        if month == 13:
            year += 1
            month = 1
    return months
