"""`get_metric` 通用 quantity 查询。

Fixed enum aggregation + per-metric default + by_source 分组 + bucket=day 支持。
Response 回显实际 aggregation；all_sources 带 "may double-count" 警告。
"""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Literal

from pydantic import BaseModel, ConfigDict
from zoneinfo import ZoneInfo

from .models import HealthSampleRecord, QuantityValue
from .store import JSONLReader

Aggregation = Literal["sum", "mean", "min", "max", "count", "latest"]

# 仅 quantity 类 metric 支持 get_metric。sleep / workout / menstrual 有专用 tool / 不适合通用聚合。
QUANTITY_METRICS: set[str] = {
    "heart_rate",
    "hrv_sdnn",
    "resting_heart_rate",
    "active_energy",
    "steps",
    "weight",
}

# per-metric default aggregation（最常见的"问什么"）
DEFAULT_AGGREGATION: dict[str, Aggregation] = {
    "heart_rate":           "mean",
    "hrv_sdnn":             "mean",
    "resting_heart_rate":   "latest",
    "active_energy":        "sum",
    "steps":                "sum",
    "weight":               "latest",
}

# 每个 metric 的单位（schema-v1.md §4），response 里回显方便 AI 知道是 bpm 还是 kg
METRIC_UNIT: dict[str, str] = {
    "heart_rate":           "count/min",
    "hrv_sdnn":             "ms",
    "resting_heart_rate":   "count/min",
    "active_energy":        "kcal",
    "steps":                "count",
    "weight":               "kg",
}


class BucketAgg(BaseModel):
    """单 bucket 的 aggregate 结果。bucket=None 表示整 range 一个 bucket。"""
    model_config = ConfigDict(extra="forbid")
    bucket: str | None      # "YYYY-MM-DD" if bucket="day"; None if no bucketing
    value: float | None     # latest 用的话可能是 float（quantity）；count 是 int 但用 float OK
    count: int              # 该 bucket 内 sample 数（用于 caller 判断 "0 条数据 vs 真值 0"）


class SourceAggResult(BaseModel):
    """单个 source 的聚合结果。"""
    model_config = ConfigDict(extra="forbid")
    sourceBundleId: str
    source: str
    buckets: list[BucketAgg]


class MetricQueryResult(BaseModel):
    model_config = ConfigDict(extra="forbid")
    metric: str
    aggregation: Aggregation                # 回显实际用的 aggregation
    unit: str | None
    bucket: Literal["none", "day"]
    query: dict
    by_source: list[SourceAggResult]
    all_sources: list[BucketAgg]            # 跨 source 合并的聚合
    all_sources_note: str                   # "may double-count across sources..."
    coverage: dict


def get_metric(
    reader: JSONLReader,
    metric: str,
    start_dt: datetime,
    end_dt: datetime,
    aggregation: Aggregation | None = None,
    bucket: Literal["none", "day"] = "none",
) -> MetricQueryResult:
    """通用 quantity metric 查询。

    Args:
        reader: JSONLReader（已建 tombstone index）
        metric: HealthMetric ID（仅支持 quantity 类，见 QUANTITY_METRICS）
        start_dt / end_dt: 半开区间 [start, end)
        aggregation: 见 Aggregation enum；None → per-metric default
        bucket: "none" 整 range 一个 agg；"day" 按日切分多个 agg
    """
    if metric not in QUANTITY_METRICS:
        raise ValueError(
            f"Metric '{metric}' not supported by get_metric. "
            f"Use get_sleep / get_workouts for non-quantity metrics. "
            f"Supported: {sorted(QUANTITY_METRICS)}"
        )

    actual_agg: Aggregation = aggregation or DEFAULT_AGGREGATION[metric]

    samples, total, deleted = reader.read_metric(metric, start_dt, end_dt)

    # 只保留 quantity value（保险，理论上每个 quantity metric 应该全是 QuantityValue）
    qs = [s for s in samples if isinstance(s.value, QuantityValue)]
    used = len(qs)

    # 按 source 分组
    by_source_groups: dict[tuple[str, str], list[HealthSampleRecord]] = defaultdict(list)
    for s in qs:
        by_source_groups[(s.sourceBundleId, s.source)].append(s)

    # 计算每个 source × bucket 的 aggregate
    by_source_results: list[SourceAggResult] = []
    for (bundle_id, source_name), source_samples in by_source_groups.items():
        buckets = _aggregate(source_samples, actual_agg, bucket)
        by_source_results.append(SourceAggResult(
            sourceBundleId=bundle_id,
            source=source_name,
            buckets=buckets,
        ))
    by_source_results.sort(key=lambda r: r.sourceBundleId)

    # 跨 source 合并的 aggregate
    all_sources_buckets = _aggregate(qs, actual_agg, bucket)

    return MetricQueryResult(
        metric=metric,
        aggregation=actual_agg,
        unit=METRIC_UNIT.get(metric),
        bucket=bucket,
        query={
            "start_date": start_dt.date().isoformat(),
            "end_date": (end_dt - timedelta(days=1)).date().isoformat(),
        },
        by_source=by_source_results,
        all_sources=all_sources_buckets,
        all_sources_note=(
            "all_sources is computed across all data sources combined. "
            "For metrics like steps / active_energy where iPhone + Watch both record concurrently, "
            "this may double-count. Use by_source for per-device accuracy, or pick the most trusted "
            "sourceBundleId (typically Apple Watch starts with 'com.apple.health.<UUID>')."
        ),
        coverage={
            "samples_total": total,
            "samples_deleted_via_tombstone": deleted,
            "samples_used": used,
        },
    )


# ---------- aggregation helpers ----------

def _aggregate(
    samples: list[HealthSampleRecord],
    agg: Aggregation,
    bucket: Literal["none", "day"],
) -> list[BucketAgg]:
    """按 bucket 切 samples，每个 bucket 算一个 aggregate。"""
    if not samples:
        return []

    if bucket == "none":
        return [_aggregate_one_bucket(samples, agg, bucket_key=None)]

    # bucket="day"：按每条 sample 的 localDate 分组
    groups: dict[str, list[HealthSampleRecord]] = defaultdict(list)
    for s in samples:
        groups[s.localDate].append(s)
    result: list[BucketAgg] = []
    for day in sorted(groups.keys()):
        result.append(_aggregate_one_bucket(groups[day], agg, bucket_key=day))
    return result


def _aggregate_one_bucket(
    samples: list[HealthSampleRecord],
    agg: Aggregation,
    bucket_key: str | None,
) -> BucketAgg:
    values = [s.value.amount for s in samples if isinstance(s.value, QuantityValue)]
    if not values:
        return BucketAgg(bucket=bucket_key, value=None, count=0)

    value: float | None
    match agg:
        case "sum":     value = sum(values)
        case "mean":    value = sum(values) / len(values)
        case "min":     value = min(values)
        case "max":     value = max(values)
        case "count":   value = float(len(values))
        case "latest":
            # 按 sample.end 取最新
            latest = max(samples, key=lambda s: s.end)
            assert isinstance(latest.value, QuantityValue)
            value = latest.value.amount

    return BucketAgg(bucket=bucket_key, value=round(value, 4) if value is not None else None, count=len(values))
