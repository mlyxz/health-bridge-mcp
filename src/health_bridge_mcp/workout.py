"""`get_workouts` 实现。

默认返回列表 + summary（次数/总时长按 type 分组）；type 可选过滤；不挂关联心率。
"""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta
from typing import Optional

from pydantic import BaseModel, ConfigDict, Field

from .models import HealthSampleRecord, WorkoutValue
from .store import JSONLReader


class WorkoutItem(BaseModel):
    """单条 workout 记录。

    多 source dedup：
    multi-source 报告同一次 workout 时（Apple Watch + iPhone Health + 第三方 app），
    按 fuzzy (workoutType exact ∧ |start| < 5min ∧ |duration| < 5min) 聚类，
    保留信息度最高的一条（distance > energy > 都没有，distance 比 energy 稀缺，权重更高）。
    """
    model_config = ConfigDict(extra="forbid")
    workoutType: str
    start_utc: datetime
    end_utc: datetime
    duration_s: int
    duration_min: float
    totalEnergy_kcal: float | None
    totalDistance_m: float | None
    source: str
    sourceBundleId: str
    dedup_count: int = 1                                  # 合并了几个 source 报告的同一次 workout
    dedup_sources: list[str] = Field(default_factory=list)  # 被合并掉的其他 source 名（透明性）


class WorkoutTypeSummary(BaseModel):
    """按 workout type 的汇总。"""
    model_config = ConfigDict(extra="forbid")
    workoutType: str
    count: int
    total_duration_min: float
    total_energy_kcal: float | None
    total_distance_m: float | None


class WorkoutsQueryResult(BaseModel):
    model_config = ConfigDict(extra="forbid")
    metric: str = "workout"
    query: dict
    workouts: list[WorkoutItem]
    summary_by_type: list[WorkoutTypeSummary]
    coverage: dict


def get_workouts(
    reader: JSONLReader,
    start_dt: datetime,
    end_dt: datetime,
    workout_type: Optional[str] = None,
) -> WorkoutsQueryResult:
    """查询 workout 记录。

    Args:
        reader: JSONLReader（已建 tombstone index）
        start_dt / end_dt: 半开区间
        workout_type: 可选，过滤特定类型（"running" / "yoga" / ...，对齐 SyncEngine.workoutTypeName）
    """
    samples, total, deleted = reader.read_metric("workout", start_dt, end_dt)

    raw_items: list[WorkoutItem] = []
    for s in samples:
        if not isinstance(s.value, WorkoutValue):
            continue
        if workout_type is not None and s.value.workoutType != workout_type:
            continue
        raw_items.append(WorkoutItem(
            workoutType=s.value.workoutType,
            start_utc=s.start,
            end_utc=s.end,
            duration_s=s.value.duration_s,
            duration_min=round(s.value.duration_s / 60.0, 1),
            totalEnergy_kcal=s.value.totalEnergy_kcal,
            totalDistance_m=s.value.totalDistance_m,
            source=s.source,
            sourceBundleId=s.sourceBundleId,
        ))

    # dedup：fuzzy cluster + 信息度最高保留
    items = _dedup_workouts(raw_items)
    items.sort(key=lambda w: w.start_utc)

    # 按 type 汇总
    groups: dict[str, list[WorkoutItem]] = defaultdict(list)
    for it in items:
        groups[it.workoutType].append(it)

    summary: list[WorkoutTypeSummary] = []
    for wtype, group in groups.items():
        total_energy = [w.totalEnergy_kcal for w in group if w.totalEnergy_kcal is not None]
        total_distance = [w.totalDistance_m for w in group if w.totalDistance_m is not None]
        summary.append(WorkoutTypeSummary(
            workoutType=wtype,
            count=len(group),
            total_duration_min=round(sum(w.duration_min for w in group), 1),
            total_energy_kcal=round(sum(total_energy), 1) if total_energy else None,
            total_distance_m=round(sum(total_distance), 1) if total_distance else None,
        ))
    summary.sort(key=lambda s: s.workoutType)

    # raw 计数（去重前）vs dedup 后计数，方便 coverage 透明
    dedup_dropped = len(raw_items) - len(items)

    return WorkoutsQueryResult(
        query={
            "start_date": start_dt.date().isoformat(),
            "end_date": (end_dt - timedelta(days=1)).date().isoformat(),
            "workout_type_filter": workout_type,
        },
        workouts=items,
        summary_by_type=summary,
        coverage={
            "samples_total": total,
            "samples_deleted_via_tombstone": deleted,
            "raw_workouts_before_dedup": len(raw_items),
            "dedup_dropped": dedup_dropped,
        },
    )


# ---------- dedup helpers ----------

def _dedup_workouts(items: list[WorkoutItem]) -> list[WorkoutItem]:
    """Fuzzy cluster + 保留信息度最高的一条。

    cluster 规则：(workoutType exact) ∧ (|start_a - cluster_anchor.start| < 5min) ∧
                  (|duration_a - cluster_anchor.duration| < 5min)
    保留规则：信息度 score 最高（distance 优先权重 2，energy 1，都没有 0）；
              tie 按 sourceBundleId 字典序最小。

    fuzzy match 比固定 bucket 更稳，避免边界误分。
    """
    if not items:
        return []

    sorted_items = sorted(items, key=lambda w: (w.workoutType, w.start_utc))
    threshold = timedelta(minutes=5)

    clusters: list[list[WorkoutItem]] = []
    current: list[WorkoutItem] = []
    anchor: WorkoutItem | None = None

    for w in sorted_items:
        if (
            anchor is not None
            and w.workoutType == anchor.workoutType
            and abs(w.start_utc - anchor.start_utc) < threshold
            and abs(w.duration_s - anchor.duration_s) < threshold.total_seconds()
        ):
            current.append(w)
        else:
            if current:
                clusters.append(current)
            current = [w]
            anchor = w
    if current:
        clusters.append(current)

    result: list[WorkoutItem] = []
    for group in clusters:
        if len(group) == 1:
            result.append(group[0])
            continue
        # 选信息度最高
        def info_score(it: WorkoutItem) -> tuple[int, str]:
            score = 0
            if it.totalDistance_m is not None:
                score += 2          # distance 比 energy 稀缺，权重更高
            if it.totalEnergy_kcal is not None:
                score += 1
            # ties: 字典序最小 sourceBundleId 稳定输出
            return (-score, it.sourceBundleId)

        kept = min(group, key=info_score)
        dropped_sources = sorted({w.source for w in group if w is not kept})
        # 替换 kept 的 dedup_count + dedup_sources
        kept_with_meta = kept.model_copy(update={
            "dedup_count": len(group),
            "dedup_sources": dropped_sources,
        })
        result.append(kept_with_meta)
    return result
