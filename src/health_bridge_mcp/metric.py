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

# 非 quantity 类 metric：有专用 tool 或不适合通用聚合，get_metric 一律拒绝。
NON_QUANTITY_METRICS: frozenset[str] = frozenset({
    "sleep_analysis",
    "workout",
    "menstrual_flow",
})

# 已知 quantity metric 的"精选表"——只用来提供合适的单位和默认聚合。
# **不是** allowlist：任何 app 同步下来的 quantity metric 都可查（见 available_metrics()）。
# 新 metric 只要 app 开始写 raw/<name>/，不改这里也能用，只是没有 unit 回显、
# 默认聚合退化为 "mean"。
KNOWN_QUANTITY_METRICS: set[str] = {
    "heart_rate",
    "hrv_sdnn",
    "resting_heart_rate",
    "active_energy",
    "steps",
    "weight",
    # --- 以下为常见但此前无法查询的 HealthKit quantity 类型 ---
    "vo2_max",
    "basal_energy",
    "respiratory_rate",
    "oxygen_saturation",
    "body_fat_percentage",
    "lean_body_mass",
    "body_mass_index",
    "distance_walking_running",
    "flights_climbed",
    "apple_exercise_time",
    "apple_stand_time",
    "walking_heart_rate_average",
    "heart_rate_recovery_one_minute",
    "wrist_temperature",
    "blood_pressure_systolic",
    "blood_pressure_diastolic",
}

# 向后兼容：老代码 import QUANTITY_METRICS。
QUANTITY_METRICS: set[str] = KNOWN_QUANTITY_METRICS


def available_metrics(documents_root) -> list[str]:
    """磁盘上实际存在的 quantity metric（raw/<name>/ 有内容的）。

    真实可查集合 = 磁盘上有的 - NON_QUANTITY_METRICS。精选表只影响 unit / 默认聚合。
    """
    raw = documents_root / "raw"
    if not raw.is_dir():
        return []
    out = []
    for d in sorted(raw.iterdir()):
        if not d.is_dir() or d.name.startswith("_"):
            continue
        if d.name in NON_QUANTITY_METRICS:
            continue
        if any(d.glob("*.jsonl")):
            out.append(d.name)
    return out

# per-metric default aggregation（最常见的"问什么"）
DEFAULT_AGGREGATION: dict[str, Aggregation] = {
    "heart_rate":                     "mean",
    "hrv_sdnn":                       "mean",
    "resting_heart_rate":             "latest",
    "active_energy":                  "sum",
    "steps":                          "sum",
    "weight":                         "latest",
    "vo2_max":                        "latest",
    "basal_energy":                   "sum",
    "respiratory_rate":               "mean",
    "oxygen_saturation":              "mean",
    "body_fat_percentage":            "latest",
    "lean_body_mass":                 "latest",
    "body_mass_index":                "latest",
    "distance_walking_running":       "sum",
    "flights_climbed":                "sum",
    "apple_exercise_time":            "sum",
    "apple_stand_time":               "sum",
    "walking_heart_rate_average":     "mean",
    "heart_rate_recovery_one_minute": "mean",
    "wrist_temperature":              "mean",
    "blood_pressure_systolic":        "latest",
    "blood_pressure_diastolic":       "latest",
}

# 未知 metric 的兜底聚合。mean 对生理量是最不容易误导的选择
# （对累积量偏保守，但不会像 sum 那样把心率加起来变成天文数字）。
FALLBACK_AGGREGATION: Aggregation = "mean"

# 每个 metric 的单位（schema-v1.md §4），response 里回显方便 AI 知道是 bpm 还是 kg
METRIC_UNIT: dict[str, str] = {
    "heart_rate":                     "count/min",
    "hrv_sdnn":                       "ms",
    "resting_heart_rate":             "count/min",
    "active_energy":                  "kcal",
    "steps":                          "count",
    "weight":                         "kg",
    "vo2_max":                        "mL/(kg*min)",
    "basal_energy":                   "kcal",
    "respiratory_rate":               "count/min",
    "oxygen_saturation":              "%",
    "body_fat_percentage":            "%",
    "lean_body_mass":                 "kg",
    "body_mass_index":                "count",
    "distance_walking_running":       "m",
    "flights_climbed":                "count",
    "apple_exercise_time":            "min",
    "apple_stand_time":               "min",
    "walking_heart_rate_average":     "count/min",
    "heart_rate_recovery_one_minute": "count/min",
    "wrist_temperature":              "degC",
    "blood_pressure_systolic":        "mmHg",
    "blood_pressure_diastolic":       "mmHg",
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
    if metric in NON_QUANTITY_METRICS:
        raise ValueError(
            f"Metric '{metric}' is not a quantity metric. "
            f"Use get_sleep for sleep_analysis and get_workouts for workout."
        )

    actual_agg: Aggregation = (
        aggregation or DEFAULT_AGGREGATION.get(metric, FALLBACK_AGGREGATION)
    )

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
