"""`daily_summary` - 整合 sleep / HRV / RHR / activity / cycle 给 dashboard 用。

设计：
- Recovery score = 0.5*HRV_z - 0.2*RHR_z + 0.3*Sleep_score，30 天 simple baseline
- HRV 当日缺数据 → "信号不足"，不补 7d 均值
- Cycle phase 用通用边界 + 排卵期标 estimated
- Today activity 用当日累计 + as_of 时间戳
- 这是 library function；MCP tool 在 __init__.py wrap

Library 函数可被 trusted Python 程序直接 import（绕过 MCP 协议）。
single source of truth：library + MCP tool 共享同一实现。
"""

from __future__ import annotations

import math
import os
import statistics
from datetime import datetime, timedelta, timezone, tzinfo as _TzInfo
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .models import CategoryValue, HealthSampleRecord, QuantityValue
from .sleep import get_sleep as _get_sleep_impl
from .store import JSONLReader

BASELINE_DAYS = 30


def _local_timezone() -> _TzInfo:
    """获取**带 DST 规则**的系统本地时区。

    陷阱：`datetime.now().astimezone().tzinfo` 返回的是
    当前时刻的固定 offset（e.g. "EDT" / -04:00），不是 IANA `ZoneInfo` 对象。
    用它给冬令时日期算 boundary 会偏 1 小时（e.g. EDT -04 标到 2026-01-01，
    实际应该是 EST -05），DST 切换日也会错。

    优先级：
    1. `/etc/localtime` symlink 解析（macOS / Linux 标准做法）
    2. `TZ` 环境变量（CI / Docker 常用）
    3. fixed-offset fallback（只有当前时刻正确，冬夏令时会错——但比 UTC 好）
    """
    try:
        link = os.readlink("/etc/localtime")
        marker = "/zoneinfo/"
        idx = link.find(marker)
        if idx >= 0:
            return ZoneInfo(link[idx + len(marker):])
    except (OSError, ValueError):
        pass

    tz_env = os.environ.get("TZ")
    if tz_env:
        try:
            return ZoneInfo(tz_env)
        except Exception:
            pass

    return datetime.now().astimezone().tzinfo or timezone.utc

# Cycle phase 通用边界（标 estimated 因为没 BBT/LH）
_CYCLE_PHASE_LABELS = {
    "menstrual":   "月经期",
    "follicular":  "卵泡期",
    "ovulation":   "排卵期(estimated)",
    "luteal":      "黄体期",
    "unknown":     "未知",
}


# ---------- pydantic 输出模型 ----------

class RecoveryBreakdown(BaseModel):
    model_config = ConfigDict(extra="forbid")
    score: int | None                  # 1-10；None 表示信号不足
    status: Literal["ok", "insufficient_signal"]
    hrv_today_ms: float | None
    hrv_30d_mean_ms: float | None
    hrv_pct_vs_baseline: float | None  # +5% / -3% (vs 30d mean)
    rhr_today_bpm: float | None
    rhr_30d_mean_bpm: float | None
    rhr_pct_vs_baseline: float | None
    sleep_asleep_min: float | None
    sleep_score_0_100: float | None    # 单项睡眠分（debug 用）
    note: str                          # 信号不足时给原因


class CycleStatus(BaseModel):
    model_config = ConfigDict(extra="forbid")
    cycle_day: int | None
    last_cycle_start: str | None       # "YYYY-MM-DD"
    phase: Literal["menstrual", "follicular", "ovulation", "luteal", "unknown"]
    phase_label_zh: str
    is_phase_estimated: bool            # 排卵期没 BBT/LH 永远 estimated


class TodayActivity(BaseModel):
    model_config = ConfigDict(extra="forbid")
    date: str
    steps: int
    active_energy_kcal: float
    as_of_utc: datetime
    note: str = "Today data is cumulative as of as_of_utc; will continue to grow until midnight."


class SleepSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sleepDay: str | None
    bedtime_utc: datetime | None
    wakeTime_utc: datetime | None
    asleep_min: float | None
    inBed_min: float | None
    deep_min: float | None
    rem_min: float | None
    awake_min: float | None


class ReadinessSignal(BaseModel):
    """[+/-/·/?] 单条信号 — 把数据转成 actionable 评估。

    status 语义：
    - "+" / "-": 评价性指标（有好坏判断）：sleep / hrv / rhr
    - "·":       展示性指标（不评好坏，只给 phase / 数值）：cycle, today metrics
    - "?":       真没数据 / 基线不足
    """
    model_config = ConfigDict(extra="forbid")
    key: Literal["sleep", "hrv", "rhr", "cycle"]
    status: Literal["+", "-", "·", "?"]
    label: str                          # "SLEEP" / "HRV" / "RHR" / "CYCLE"
    value: str                          # formatted display string (duration / percent / bpm / cycle-day)
    note: str                           # 中文 evaluation ("充足" / "低于基线" / "黄体期" / ...)


class MorningReadiness(BaseModel):
    """早晨 readiness 评估（指导今日训练 / 工作强度）。"""
    model_config = ConfigDict(extra="forbid")
    label: Literal["HIGH", "MODERATE", "LOW", "UNKNOWN"]
    label_zh: str
    action_zh: str                      # preset 三选一 + UNKNOWN 文案
    as_of_local: str | None             # "07:30" — 醒来时间作为 morning readiness 时间戳
    signals: list[ReadinessSignal]


class DailySummary(BaseModel):
    """dashboard BODY 模块 + AI get_daily_summary 都消费这个."""
    model_config = ConfigDict(extra="forbid")

    schemaVersion: int = 1
    date: str                          # "YYYY-MM-DD"
    computed_at_utc: datetime

    morning_readiness: MorningReadiness  # 上半 panel · 早上看的
    recovery: RecoveryBreakdown          # raw 数据，evidence supporting readiness
    cycle: CycleStatus
    today_activity: TodayActivity        # 下半 panel · 晚上回看的
    last_night_sleep: SleepSummary

    sources_note: str = (
        "Recovery uses 30-day baseline of HRV/RHR; Cycle phase boundaries are generic (not personalized "
        "from BBT/LH); Today activity is cumulative; sleep is last main sleep ending on or before date."
    )


# ---------- 主入口 ----------

def compute_daily_summary(
    reader: JSONLReader,
    date: str,
    baseline_days: int = BASELINE_DAYS,
    tz: str | None = None,
) -> DailySummary:
    """计算指定日期的 BODY 模块摘要。

    Args:
        reader: JSONLReader（tombstone 已 build）
        date: "YYYY-MM-DD"（按 `tz` 参数解读为自然日；默认用系统本地时区）
        baseline_days: 算 HRV/RHR baseline 用多少天历史（默认 30）
        tz: IANA timezone name（e.g. "Asia/Shanghai"、"America/New_York"、"Asia/Tokyo"）。
            None → 用 `_local_timezone()` 自动取系统本地时区。
            **回查历史日期时必传**：跨时区时，e.g. 从 NY 查某个当时人在上海的历史日期，
            必须传 `tz="Asia/Shanghai"`，否则 window 会按 NY 时区算错。

    Bug fix 2026-05-28：原代码 `f"{date}T00:00:00+00:00"` 硬编码 UTC，在 non-UTC
    环境下 window 偏移 N 小时。今日 → 用 Mac 本地 tz 解决；历史日期 → caller 传 `tz`。
    """
    try:
        local_tz = ZoneInfo(tz) if tz else _local_timezone()
    except ZoneInfoNotFoundError as e:
        raise ValueError(
            f"Invalid tz '{tz}'. Use an IANA timezone name like "
            f"'America/New_York' or 'Asia/Shanghai'."
        ) from e
    target = datetime.fromisoformat(f"{date}T00:00:00").replace(tzinfo=local_tz)
    target_end = target + timedelta(days=1)
    baseline_start = target - timedelta(days=baseline_days)

    sleep = _get_last_night_sleep(reader, date)
    recovery = _compute_recovery(reader, target, target_end, baseline_start, sleep)
    cycle = _compute_cycle_status(reader, target_end, local_tz)
    activity = _compute_today_activity(reader, target, target_end)
    readiness = _compute_morning_readiness(recovery, sleep, cycle, local_tz)

    return DailySummary(
        date=date,
        computed_at_utc=datetime.now(timezone.utc),
        morning_readiness=readiness,
        recovery=recovery,
        cycle=cycle,
        today_activity=activity,
        last_night_sleep=sleep,
    )


def _compute_morning_readiness(
    recovery: RecoveryBreakdown,
    sleep: SleepSummary,
    cycle: CycleStatus,
    local_tz: _TzInfo,
) -> MorningReadiness:
    """从 raw 数据合成 readiness label + 信号 + action。

    - label: HIGH (8-10) / MODERATE (5-7) / LOW (1-4) / UNKNOWN
    - signals: 每个 metric 的 [+/-/?] 评估
    - action_zh: preset 三选一中文（不需要 narrative AI 生成）
    """
    # ---- label + action ----
    if recovery.score is None:
        label = "UNKNOWN"
        label_zh = "数据不足"
        action_zh = "等数据累积后再判断（首次安装 / 昨晚无 HRV）"
    elif recovery.score >= 8:
        label = "HIGH"
        label_zh = "良好"
        action_zh = "适合高强度训练，安排自由"
    elif recovery.score >= 5:
        label = "MODERATE"
        label_zh = "中等"
        action_zh = "适合正常工作，避免高强度训练"
    else:
        label = "LOW"
        label_zh = "偏低"
        action_zh = "建议轻量活动 + 早睡 + 多补水"

    # ---- signals ----
    signals: list[ReadinessSignal] = []

    # SLEEP
    if sleep.asleep_min is None:
        signals.append(ReadinessSignal(
            key="sleep", status="?", label="SLEEP", value="—", note="昨晚无数据"))
    else:
        h = int(sleep.asleep_min // 60)
        m = int(sleep.asleep_min % 60)
        sleep_str = f"{h}h {m:02d}m"
        if sleep.asleep_min >= 7 * 60:
            signals.append(ReadinessSignal(
                key="sleep", status="+", label="SLEEP", value=sleep_str, note="充足"))
        elif sleep.asleep_min >= 6 * 60:
            signals.append(ReadinessSignal(
                key="sleep", status="-", label="SLEEP", value=sleep_str, note="略短"))
        else:
            signals.append(ReadinessSignal(
                key="sleep", status="-", label="SLEEP", value=sleep_str, note="严重不足"))

    # HRV
    if recovery.hrv_pct_vs_baseline is None:
        signals.append(ReadinessSignal(
            key="hrv", status="?", label="HRV", value="—", note="基线不足（需 7+ 天历史）"))
    elif recovery.hrv_pct_vs_baseline >= -3:
        sign = "+" if recovery.hrv_pct_vs_baseline > 0 else ""
        signals.append(ReadinessSignal(
            key="hrv", status="+", label="HRV",
            value=f"{sign}{recovery.hrv_pct_vs_baseline:.1f}%", note="接近/高于基线"))
    else:
        signals.append(ReadinessSignal(
            key="hrv", status="-", label="HRV",
            value=f"{recovery.hrv_pct_vs_baseline:.1f}%", note="低于 30 天基线"))

    # RHR — 越低越好（恢复信号），所以阈值方向和 HRV 反过来
    if recovery.rhr_pct_vs_baseline is None:
        rhr_value = f"{recovery.rhr_today_bpm:.0f} bpm" if recovery.rhr_today_bpm else "—"
        signals.append(ReadinessSignal(
            key="rhr", status="?", label="RHR", value=rhr_value,
            note="基线不足（需 7+ 天历史）"))
    elif recovery.rhr_pct_vs_baseline <= 2:
        signals.append(ReadinessSignal(
            key="rhr", status="+", label="RHR",
            value=f"{recovery.rhr_today_bpm:.0f} bpm", note="接近/低于基线"))
    else:
        signals.append(ReadinessSignal(
            key="rhr", status="-", label="RHR",
            value=f"{recovery.rhr_today_bpm:.0f} bpm", note="高于 30 天基线"))

    # CYCLE — 不评价好坏，只显示 phase
    if cycle.cycle_day is None:
        signals.append(ReadinessSignal(
            key="cycle", status="·", label="CYCLE", value="Day —", note="未知"))
    else:
        signals.append(ReadinessSignal(
            key="cycle", status="·", label="CYCLE",
            value=f"Day {cycle.cycle_day}", note=cycle.phase_label_zh))

    # ---- as_of_local: 醒来时刻（morning readiness 的"早上" timestamp） ----
    # 用 caller 传入的 local_tz（已支持跨时区查询），不再自己取 system tz
    as_of_local: str | None = None
    if sleep.wakeTime_utc is not None:
        as_of_local = sleep.wakeTime_utc.astimezone(local_tz).strftime("%H:%M")

    return MorningReadiness(
        label=label,
        label_zh=label_zh,
        action_zh=action_zh,
        as_of_local=as_of_local,
        signals=signals,
    )


# ---------- 单项计算 ----------

def _get_last_night_sleep(reader: JSONLReader, date: str) -> SleepSummary:
    """拿 sleepDay = date 的主睡眠。如果没有（早班 / 没数据），退到前一天的主睡眠。"""
    # 查询窗口：前一天到 date 当天结束，覆盖跨日睡眠
    yesterday = (datetime.fromisoformat(date) - timedelta(days=1)).strftime("%Y-%m-%d")
    result = _get_sleep_impl(reader, yesterday, date, include_raw=False)

    # 优先匹配 sleepDay == date 的 main episode
    candidates = [ep for ep in result.episodes if ep.kind == "main" and ep.sleepDay == date]
    if not candidates:
        candidates = [ep for ep in result.episodes if ep.kind == "main"]
    if not candidates:
        return SleepSummary(
            sleepDay=None, bedtime_utc=None, wakeTime_utc=None,
            asleep_min=None, inBed_min=None, deep_min=None, rem_min=None, awake_min=None,
        )
    ep = candidates[-1]   # 最近一觉
    return SleepSummary(
        sleepDay=ep.sleepDay,
        bedtime_utc=ep.bedtime_utc,
        wakeTime_utc=ep.wakeTime_utc,
        asleep_min=ep.asleep_min,
        inBed_min=ep.inBed_min,
        deep_min=ep.stages.asleepDeep_min,
        rem_min=ep.stages.asleepREM_min,
        awake_min=ep.stages.awake_min,
    )


def _compute_recovery(
    reader: JSONLReader,
    target_start: datetime,
    target_end: datetime,
    baseline_start: datetime,
    sleep: SleepSummary,
) -> RecoveryBreakdown:
    """HRV 0.5 / RHR 0.2 / Sleep 0.3，30 天 baseline，HRV 缺则 insufficient_signal。"""
    # ---- HRV ----
    hrv_today_samples, _, _ = reader.read_metric("hrv_sdnn", target_start, target_end)
    hrv_today_values = [s.value.amount for s in hrv_today_samples if isinstance(s.value, QuantityValue)]
    hrv_baseline_samples, _, _ = reader.read_metric("hrv_sdnn", baseline_start, target_start)
    hrv_baseline_values = [s.value.amount for s in hrv_baseline_samples if isinstance(s.value, QuantityValue)]

    if not hrv_today_values:
        return RecoveryBreakdown(
            score=None,
            status="insufficient_signal",
            hrv_today_ms=None,
            hrv_30d_mean_ms=_safe_mean(hrv_baseline_values),
            hrv_pct_vs_baseline=None,
            rhr_today_bpm=None,
            rhr_30d_mean_bpm=None,
            rhr_pct_vs_baseline=None,
            sleep_asleep_min=sleep.asleep_min,
            sleep_score_0_100=None,
            note="HRV not measured today; recovery score skipped (avoid false precision)",
        )

    hrv_today = statistics.mean(hrv_today_values)
    hrv_z, hrv_pct, hrv_baseline_mean = _z_and_pct(hrv_today, hrv_baseline_values)

    # ---- RHR ----
    rhr_today_samples, _, _ = reader.read_metric("resting_heart_rate", target_start, target_end)
    rhr_today_values = [s.value.amount for s in rhr_today_samples if isinstance(s.value, QuantityValue)]
    rhr_baseline_samples, _, _ = reader.read_metric("resting_heart_rate", baseline_start, target_start)
    rhr_baseline_values = [s.value.amount for s in rhr_baseline_samples if isinstance(s.value, QuantityValue)]

    rhr_today_val = rhr_today_values[-1] if rhr_today_values else None
    rhr_z, rhr_pct, rhr_baseline_mean = (None, None, _safe_mean(rhr_baseline_values))
    if rhr_today_val is not None:
        rhr_z, rhr_pct, rhr_baseline_mean = _z_and_pct(rhr_today_val, rhr_baseline_values)

    # ---- Sleep score ----
    sleep_score = _sleep_score(sleep)

    # ---- 合成 raw score ----
    # 0.5*HRV_z - 0.2*RHR_z + 0.3*Sleep_norm
    # Sleep_score 是 0-100，先归一化到 z-like 区间（减 50 除 25 → [-2, 2] 范围）
    sleep_z = (sleep_score - 50) / 25 if sleep_score is not None else 0
    rhr_z_used = rhr_z if rhr_z is not None else 0

    raw = 0.5 * hrv_z - 0.2 * rhr_z_used + 0.3 * sleep_z
    score_0_100 = max(0, min(100, 50 + raw * 20))
    score_1_10 = max(1, min(10, round(score_0_100 / 10)))

    return RecoveryBreakdown(
        score=score_1_10,
        status="ok",
        hrv_today_ms=round(hrv_today, 1),
        hrv_30d_mean_ms=round(hrv_baseline_mean, 1) if hrv_baseline_mean else None,
        hrv_pct_vs_baseline=round(hrv_pct, 1) if hrv_pct is not None else None,
        rhr_today_bpm=round(rhr_today_val, 1) if rhr_today_val else None,
        rhr_30d_mean_bpm=round(rhr_baseline_mean, 1) if rhr_baseline_mean else None,
        rhr_pct_vs_baseline=round(rhr_pct, 1) if rhr_pct is not None else None,
        sleep_asleep_min=sleep.asleep_min,
        sleep_score_0_100=round(sleep_score, 1) if sleep_score is not None else None,
        note="ok",
    )


def _compute_cycle_status(reader: JSONLReader, target_end: datetime, local_tz: _TzInfo) -> CycleStatus:
    """通用边界 + 排卵期 estimated。

    所有 date 比较都按 local_tz 算（target_end 已是 local，sample.start 转 local 比较），
    避免和 compute_daily_summary 修了 boundary 后产生 UTC-vs-local 错位。
    """
    # 拉过去 60 天 menstrual_flow 找 last cycle start
    lookback_start = target_end - timedelta(days=60)
    samples, _, _ = reader.read_metric("menstrual_flow", lookback_start, target_end)

    # target_end 是 local "明日 00:00"，减 1 天 = 本地"今日"
    today_local_date = target_end.date() - timedelta(days=1)

    cycle_starts: list[datetime] = []
    today_has_flow = False
    for s in samples:
        if not isinstance(s.value, CategoryValue):
            continue
        if s.value.isCycleStart:
            cycle_starts.append(s.start)
        # 用 local date 判断 sample 是否落在本地"今日"
        sample_local_date = s.start.astimezone(local_tz).date()
        if sample_local_date == today_local_date and s.value.label != "none":
            today_has_flow = True

    if not cycle_starts:
        return CycleStatus(
            cycle_day=None,
            last_cycle_start=None,
            phase="unknown",
            phase_label_zh=_CYCLE_PHASE_LABELS["unknown"],
            is_phase_estimated=False,
        )

    last_start = max(cycle_starts)
    # cycle_day 用 local date 差计算，避免 cycle_start 落在跨日时刻造成 ±1 天误差
    last_start_local_date = last_start.astimezone(local_tz).date()
    cycle_day = (today_local_date - last_start_local_date).days + 1

    # 通用边界
    phase: Literal["menstrual", "follicular", "ovulation", "luteal", "unknown"]
    if cycle_day <= 5 or today_has_flow:
        phase = "menstrual"
    elif cycle_day <= 13:
        phase = "follicular"
    elif cycle_day <= 15:
        phase = "ovulation"
    else:
        phase = "luteal"

    return CycleStatus(
        cycle_day=cycle_day,
        last_cycle_start=last_start_local_date.isoformat(),
        phase=phase,
        phase_label_zh=_CYCLE_PHASE_LABELS[phase],
        is_phase_estimated=(phase == "ovulation"),
    )


def _compute_today_activity(
    reader: JSONLReader,
    target_start: datetime,
    target_end: datetime,
) -> TodayActivity:
    """当日累计 + as_of 时间戳。"""
    steps_samples, _, _ = reader.read_metric("steps", target_start, target_end)
    energy_samples, _, _ = reader.read_metric("active_energy", target_start, target_end)

    # 多 source 去重：优先选 Apple Watch（sourceBundleId 含 .health.<UUID>），否则取 max source
    # 简化：每个 source 各算 sum，取最大者（Watch 通常比 iPhone 高，因为戴一整天）
    steps_by_source = _sum_by_source(steps_samples)
    energy_by_source = _sum_by_source(energy_samples)
    steps = max(steps_by_source.values(), default=0)
    energy = max(energy_by_source.values(), default=0.0)

    return TodayActivity(
        date=target_start.date().isoformat(),
        steps=int(round(steps)),
        active_energy_kcal=round(energy, 1),
        as_of_utc=datetime.now(timezone.utc),
    )


# ---------- helpers ----------

def _safe_mean(values: list[float]) -> float | None:
    return statistics.mean(values) if values else None


def _z_and_pct(
    today: float,
    baseline: list[float],
) -> tuple[float, float | None, float | None]:
    """返回 (z_score, pct_change_vs_mean, mean)。baseline 不够 7 个时 z=0，pct=None。"""
    if len(baseline) < 7:
        return 0.0, None, _safe_mean(baseline)
    mean = statistics.mean(baseline)
    stdev = statistics.stdev(baseline) if len(baseline) >= 2 else 0
    if stdev == 0:
        return 0.0, 0.0, mean
    z = (today - mean) / stdev
    pct = (today - mean) / mean * 100 if mean else None
    return z, pct, mean


def _sleep_score(sleep: SleepSummary) -> float | None:
    """0-100. 7-9h asleep_min 区间满分，REM+Deep 占比加分。"""
    if sleep.asleep_min is None:
        return None
    asleep_h = sleep.asleep_min / 60.0
    # 7-9h 区间满分 80；区间外按距离扣分
    if 7 <= asleep_h <= 9:
        duration_score = 80.0
    else:
        gap = min(abs(asleep_h - 7), abs(asleep_h - 9))
        duration_score = max(0.0, 80.0 - gap * 15)
    # REM + Deep 占比额外 0-20 分（理想 25% asleep）
    quality_bonus = 0.0
    if sleep.deep_min is not None and sleep.rem_min is not None and sleep.asleep_min > 0:
        ratio = (sleep.deep_min + sleep.rem_min) / sleep.asleep_min
        quality_bonus = min(20.0, ratio / 0.25 * 20)
    return duration_score + quality_bonus


def _sum_by_source(samples: list[HealthSampleRecord]) -> dict[str, float]:
    result: dict[str, float] = {}
    for s in samples:
        if not isinstance(s.value, QuantityValue):
            continue
        result[s.sourceBundleId] = result.get(s.sourceBundleId, 0.0) + s.value.amount
    return result
