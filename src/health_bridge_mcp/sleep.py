"""Sleep episode 算法 + get_sleep tool 实现。

按 schema-v1.md §9：
- 连续的 sleep/inBed stage samples，中间间隔 < 阈值（30 min）的 awake 视为同一 episode 内的短醒
- 主睡眠 = 最长 episode（按持续时间），其他归 naps
- sleepDay = 主睡眠 episode 结束时的本地日

stage code 映射（与 iOS HealthKitManager 一致）：
- 0  inBed
- 1  asleepUnspecified（legacy）
- 2  awake
- 3  asleepCore
- 4  asleepDeep
- 5  asleepREM
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta

from . import config
from .models import (
    CategoryValue,
    HealthSampleRecord,
    SleepCoverage,
    SleepEpisode,
    SleepQueryResult,
    SleepStageDuration,
)
from .store import JSONLReader

log = logging.getLogger(__name__)

ASLEEP_LABELS = {"asleepUnspecified", "asleepCore", "asleepDeep", "asleepREM"}
INBED_LABEL = "inBed"
AWAKE_LABEL = "awake"

# 多 source interval merging 的 stage 优先级。
# 重叠时段取 priority 数值大的 stage——awake 最高（睡眠中断不能被 asleep 覆盖），
# inBed 最低（最粗信息）。
STAGE_PRIORITY: dict[str, int] = {
    "awake":              6,
    "asleepDeep":         5,
    "asleepREM":          4,
    "asleepCore":         3,
    "asleepUnspecified":  2,
    "inBed":              1,
}


def get_sleep(
    reader: JSONLReader,
    start_date: str,
    end_date: str,
    *,
    include_raw: bool = False,
) -> SleepQueryResult:
    """查询睡眠数据。

    Parameters
    ----------
    reader: 已注入 TombstoneIndex 的 JSONLReader。
    start_date / end_date: "YYYY-MM-DD"。包含两端（end_date 当天的 00:00 → 23:59:59）。
    include_raw: 是否在 response 里附带原始 stage samples。

    Returns
    -------
    SleepQueryResult：包含 mainSleep / naps episode + coverage。
    """
    range_start, range_end = _parse_inclusive_range(start_date, end_date)

    samples, total, deleted = reader.read_metric(
        "sleep_analysis", range_start, range_end
    )

    # 只保留 sleep / inBed / awake stage（HealthKit category enum 不会有别的，但保险起见）
    usable = [s for s in samples if _is_known_sleep_stage(s)]
    used = len(usable)

    episodes = _build_episodes(usable)

    return SleepQueryResult(
        metric="sleep_analysis",
        query={"start_date": start_date, "end_date": end_date},
        episodes=episodes,
        coverage=SleepCoverage(
            samples_total=total,
            samples_deleted_via_tombstone=deleted,
            samples_used=used,
        ),
        raw_samples=usable if include_raw else None,
    )


# ---------- helpers ----------

def _parse_inclusive_range(start_date: str, end_date: str) -> tuple[datetime, datetime]:
    """把 'YYYY-MM-DD' 解析为 [start_00:00, end_00:00 + 1day) 的半开区间。

    注意：这里用 device-naive 比较 vs sample 是 UTC。简化策略——把 date 当 UTC 解释，
    overlap 语义对睡眠跨日已经够用（睡眠 record 的 end 一般凌晨 7 点 UTC 仍包含在"昨天"窗口）。
    后续可以做 timezone-aware 改进。
    """
    from datetime import timezone
    start = datetime.fromisoformat(f"{start_date}T00:00:00+00:00")
    end_inclusive = datetime.fromisoformat(f"{end_date}T00:00:00+00:00") + timedelta(days=1)
    return start, end_inclusive


def _is_known_sleep_stage(s: HealthSampleRecord) -> bool:
    if not isinstance(s.value, CategoryValue):
        return False
    return s.value.label in {INBED_LABEL, AWAKE_LABEL, *ASLEEP_LABELS}


def _build_episodes(samples: list[HealthSampleRecord]) -> list[SleepEpisode]:
    """按起始时间排 + 切 episode + 区分 main vs naps。

    Episode 切分规则：相邻 sample 起止 gap > 阈值 → 切。阈值见 config.SLEEP_EPISODE_GAP_THRESHOLD_MIN。
    """
    if not samples:
        return []

    sorted_samples = sorted(samples, key=lambda s: s.start)
    threshold = timedelta(minutes=config.SLEEP_EPISODE_GAP_THRESHOLD_MIN)

    # 切 episode（用 group 内 max(end)，不用上一个 sample 的 end）。
    # 否则：长 inBed sample 之后跟一个早结束的小 stage，会让后续 sample 被错误切到新 episode。
    groups: list[list[HealthSampleRecord]] = [[sorted_samples[0]]]
    current_max_end = sorted_samples[0].end
    for cur in sorted_samples[1:]:
        gap = cur.start - current_max_end
        if gap > threshold:
            groups.append([cur])
            current_max_end = cur.end
        else:
            groups[-1].append(cur)
            if cur.end > current_max_end:
                current_max_end = cur.end

    # 算每个 episode 的 duration（interval merging 去重多 source 重叠时段）
    built: list[tuple[float, SleepEpisode]] = []
    for group in groups:
        stages = _merge_intervals_to_stage_minutes(group)
        asleep_min = (
            stages.asleepUnspecified_min
            + stages.asleepCore_min
            + stages.asleepDeep_min
            + stages.asleepREM_min
        )
        # inBed 应包含整个 episode 时间（睡眠期间不可能"不在床"）。
        # 取 episode 总时长 vs stages.inBed_min 较大者。
        inbed_min = max(
            stages.inBed_min,
            asleep_min + stages.awake_min,
        )

        # sample 按 start 排序，但 end 可能不递增（同 source 不同 stage 可能交错，
        # 跨 source 也可能有不同 end）。所以 wakeTime 取整组最大 end，bedtime 取最小 start。
        bedtime = min(s.start for s in group)
        wake_time = max(s.end for s in group)
        episode = SleepEpisode(
            kind="main",   # 暂占位，下面会按"最长"挑出 main
            sleepDay=None,
            bedtime_utc=bedtime,
            wakeTime_utc=wake_time,
            inBed_min=round(inbed_min, 1),
            asleep_min=round(asleep_min, 1),
            stages=stages,
            sample_count=len(group),
        )
        built.append((asleep_min, episode))

    # per-sleepDay 分组，每组 asleep_min 最大 = main，其他 = nap。
    # 不做 fragment merging（v0.5 再优化）——避免午睡和当晚睡眠合并导致 gap 数字爆炸。
    #
    # 步骤：
    # 1) 给每个 episode 算自己的 sleepDay（醒来时本地日）
    # 2) 按 sleepDay 分组
    # 3) 每组取 asleep_min 最大者 kind="main" + 带 sleepDay；其余 kind="nap" + sleepDay=None
    from collections import defaultdict

    episodes_with_day: list[tuple[str, float, SleepEpisode, list[HealthSampleRecord]]] = []
    for i, (asleep, ep) in enumerate(built):
        day = _sleep_day_for(groups[i])
        episodes_with_day.append((day, asleep, ep, groups[i]))

    by_day: dict[str, list[int]] = defaultdict(list)
    for idx, (day, _, _, _) in enumerate(episodes_with_day):
        by_day[day].append(idx)

    main_indices: set[int] = set()
    for day, idx_list in by_day.items():
        main_idx = max(idx_list, key=lambda i: episodes_with_day[i][1])
        main_indices.add(main_idx)

    result: list[SleepEpisode] = []
    for i, (day, _, ep, _) in enumerate(episodes_with_day):
        if i in main_indices:
            result.append(ep.model_copy(update={"kind": "main", "sleepDay": day}))
        else:
            result.append(ep.model_copy(update={"kind": "nap", "sleepDay": None}))

    # 输出按时间排序（main 不一定第一个）
    result.sort(key=lambda e: e.bedtime_utc)
    return result


def _merge_intervals_to_stage_minutes(samples: list[HealthSampleRecord]) -> SleepStageDuration:
    """Interval merging：把所有 source 的 sleep stage intervals 投影到一条时间线上，
    重叠时段按 STAGE_PRIORITY 取优先级高的 stage。

    Sweep-line 算法：
    1. 把每个 sample 的 [start, end, label] 拆成 events (start=+1, end=-1)
    2. 按 timestamp 排序
    3. 扫一遍，维护当前活跃 intervals 集合 → 当前时段取 max-priority stage
    4. 累加每段时长到对应 stage

    时间复杂度 O(n log n)，n = sample 数。
    """
    if not samples:
        return SleepStageDuration()

    # 把每条 sample 拆成 (timestamp, kind, label) events
    # kind: 0 = start (sample 进入活跃集), 1 = end (sample 离开)
    events: list[tuple[datetime, int, str]] = []
    for s in samples:
        assert isinstance(s.value, CategoryValue)
        events.append((s.start, 0, s.value.label))
        events.append((s.end, 1, s.value.label))
    # 排序：同 timestamp 按 (kind asc) → start (kind=0) 先于 end (kind=1)。
    # 这样相邻 sample（前一个 end == 后一个 start）的 0-长 gap 时段，活跃集是非空的，不丢 stage 归属。
    events.sort(key=lambda e: (e[0], e[1]))

    stages = SleepStageDuration()
    active_labels: dict[str, int] = {}    # label → 当前活跃 count（同一 label 多 source 重叠）
    prev_time: datetime | None = None

    def _current_stage() -> str | None:
        if not active_labels:
            return None
        return max(active_labels.keys(), key=lambda lbl: STAGE_PRIORITY.get(lbl, 0))

    for ts, kind, label in events:
        # 在 ts 之前的活跃区间归属
        if prev_time is not None and ts > prev_time:
            seg_min = (ts - prev_time).total_seconds() / 60.0
            stage = _current_stage()
            if stage:
                _add_minutes(stages, stage, seg_min)
        # 更新活跃集
        if kind == 0:
            active_labels[label] = active_labels.get(label, 0) + 1
        else:
            cnt = active_labels.get(label, 0) - 1
            if cnt <= 0:
                active_labels.pop(label, None)
            else:
                active_labels[label] = cnt
        prev_time = ts

    return stages


def _add_minutes(stages: SleepStageDuration, label: str, mins: float) -> None:
    """把 mins 加到 stages 对应字段上。"""
    match label:
        case "inBed":               stages.inBed_min += mins
        case "asleepUnspecified":   stages.asleepUnspecified_min += mins
        case "awake":               stages.awake_min += mins
        case "asleepCore":          stages.asleepCore_min += mins
        case "asleepDeep":          stages.asleepDeep_min += mins
        case "asleepREM":           stages.asleepREM_min += mins


def _sleep_day_for(samples: list[HealthSampleRecord]) -> str:
    """主睡眠 episode 结束时本地日（schema §9）。

    用 episode 内最晚 end 的 sample 的 timezone 算（最接近"醒来时刻"的真实时区，
    比 group[-1] 更稳——后者按 start 排序，end 不一定最晚）。
    """
    from zoneinfo import ZoneInfo
    latest = max(samples, key=lambda s: s.end)
    try:
        tz = ZoneInfo(latest.timezone)
    except Exception:
        tz = ZoneInfo("UTC")
    local_wake = latest.end.astimezone(tz)
    return local_wake.strftime("%Y-%m-%d")
