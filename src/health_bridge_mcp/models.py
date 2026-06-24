"""Pydantic 模型，对齐 docs/schema-v1.md §2 / §3 / §5。

Swift 端写出来的 JSONL 用这里的模型来 parse。任何 schema 改动两边都要同步升 schemaVersion。
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Discriminator, Field


# ---------- Value 多态（schema §3） ----------

class QuantityValue(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: Literal["quantity"]
    amount: float


class CategoryValue(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: Literal["category"]
    code: int
    label: str
    isCycleStart: bool | None = None


class WorkoutValue(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: Literal["workout"]
    workoutType: str
    duration_s: int
    totalEnergy_kcal: float | None = None
    totalDistance_m: float | None = None


SampleValue = Annotated[
    QuantityValue | CategoryValue | WorkoutValue,
    Discriminator("type"),
]


# ---------- Records ----------

class HealthSampleRecord(BaseModel):
    """对齐 Swift HealthSampleRecord（16 字段）。"""
    model_config = ConfigDict(extra="forbid")

    schemaVersion: int
    recordType: Literal["sample"]
    uuid: str
    metric: str
    value: SampleValue
    unit: str | None
    start: datetime
    end: datetime
    localDate: str        # "YYYY-MM-DD"
    timezone: str         # IANA
    timezoneSource: Literal["metadata", "assumed_current"]
    source: str
    sourceBundleId: str
    wasUserEntered: bool
    device: str | None
    recordedAt: datetime


class TombstoneRecord(BaseModel):
    """对齐 Swift TombstoneRecord（schema §5）."""
    model_config = ConfigDict(extra="forbid")

    schemaVersion: int
    recordType: Literal["tombstone"]
    uuid: str
    recordedAt: datetime


# ---------- Sleep 相关输出（get_sleep tool 用） ----------

class SleepStageDuration(BaseModel):
    """睡眠 episode 内按 stage 分组的累计时长。键是 schema §4 的 label，值是分钟数."""
    model_config = ConfigDict(extra="forbid")

    inBed_min: float = 0
    asleepUnspecified_min: float = 0
    awake_min: float = 0
    asleepCore_min: float = 0
    asleepDeep_min: float = 0
    asleepREM_min: float = 0


class SleepEpisode(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["main", "nap"]
    sleepDay: str | None = None     # 仅 main 有，按 schema §9 = 醒来时本地日
    bedtime_utc: datetime
    wakeTime_utc: datetime
    inBed_min: float
    asleep_min: float
    stages: SleepStageDuration
    sample_count: int               # 该 episode 内包含的原始 stage sample 数


class SleepCoverage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    samples_total: int                          # 原始范围内拿到的 sample 数
    samples_deleted_via_tombstone: int          # 被 tombstone 隐藏的
    samples_used: int                           # 实际进 episode 计算的


class SleepQueryResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    metric: Literal["sleep_analysis"]
    query: dict
    episodes: list[SleepEpisode]
    coverage: SleepCoverage
    raw_samples: list[HealthSampleRecord] | None = None
