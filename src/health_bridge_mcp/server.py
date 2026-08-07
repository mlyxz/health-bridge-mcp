"""HealthMirror MCP server – FastMCP entry point + tool registrations.

This file is only the MCP-protocol wrapper: validate_date_range + log_tool_call,
then call into the library functions. Library and server are split so that
trusted Python programs can `from health_bridge_mcp import compute_daily_summary`
without importing the FastMCP / mcp SDK (avoids ModuleNotFoundError when mcp is
not installed); the mcp package is imported only when running the MCP server
(the `health-bridge-mcp` console script).
"""

from __future__ import annotations

import logging
from datetime import timedelta
from typing import Literal, Optional

from mcp.server.fastmcp import FastMCP

from . import config
from .daily_summary import compute_daily_summary as _compute_daily_summary
from .metric import (
    DEFAULT_AGGREGATION,
    FALLBACK_AGGREGATION,
    KNOWN_QUANTITY_METRICS,
    METRIC_UNIT,
    NON_QUANTITY_METRICS,
    Aggregation,
    available_metrics,
    get_metric as _get_metric_impl,
)
from .security import DateRangeError, log_tool_call, validate_date_range
from .sleep import get_sleep as _get_sleep_impl
from .store import JSONLReader, TombstoneIndex
from .workout import get_workouts as _get_workouts_impl

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
log = logging.getLogger(__name__)

mcp = FastMCP("health-bridge")

# Build the tombstone index at startup (amortized once over the long-lived process).
_tombstones = TombstoneIndex()
_tombstones.build()
_reader = JSONLReader(tombstones=_tombstones)


@mcp.tool()
def ping() -> str:
    """Return server liveness status. Use to verify the MCP connection."""
    return f"HealthMirror MCP server alive. Data root: {config.ICLOUD_DOCUMENTS_ROOT}"


@mcp.tool()
def get_sleep(
    start_date: str,
    end_date: str,
    include_raw: bool = False,
    allow_historical: bool = False,
) -> dict:
    """Query sleep data from the local HealthMirror JSONL files.

    Args:
        start_date: "YYYY-MM-DD" (inclusive)
        end_date: "YYYY-MM-DD" (inclusive)
        include_raw: include raw HealthKit stage samples in response (default False).
            Set True only when you need per-stage debugging; raw samples can be hundreds per night.
        allow_historical: by default queries are limited to the last 30 days to prevent
            accidentally pulling large history into the AI context. Pass True for older data.

    Returns:
        JSON object with:
        - episodes: list of {kind: "main"|"nap", sleepDay (only main), bedtime_utc, wakeTime_utc,
                              inBed_min, asleep_min, stages: per-stage minutes, sample_count}
        - coverage: {samples_total, samples_deleted_via_tombstone, samples_used}
        - raw_samples (optional): list of HealthSampleRecord
    """
    try:
        validate_date_range(start_date, end_date, allow_historical)
    except DateRangeError as e:
        log_tool_call(
            tool="get_sleep",
            params={"start_date": start_date, "end_date": end_date,
                    "include_raw": include_raw, "allow_historical": allow_historical},
            result_summary={"error": str(e)},
        )
        return {"error": str(e)}

    result = _get_sleep_impl(_reader, start_date, end_date, include_raw=include_raw)
    log_tool_call(
        tool="get_sleep",
        params={"start_date": start_date, "end_date": end_date,
                "include_raw": include_raw, "allow_historical": allow_historical},
        result_summary={
            "episodes_count": len(result.episodes),
            "samples_total": result.coverage.samples_total,
            "samples_deleted_via_tombstone": result.coverage.samples_deleted_via_tombstone,
            "samples_used": result.coverage.samples_used,
        },
    )
    return result.model_dump(mode="json")


@mcp.tool()
def get_metric(
    metric: str,
    start_date: str,
    end_date: str,
    aggregation: Optional[str] = None,
    bucket: str = "none",
    allow_historical: bool = False,
) -> dict:
    """Query a quantity health metric with aggregation.

    Args:
        metric: Any quantity metric present on disk. Call list_metrics() to see
            what this Mac actually has. Common ones: 'heart_rate', 'hrv_sdnn',
            'resting_heart_rate', 'active_energy', 'basal_energy', 'steps',
            'weight', 'vo2_max', 'respiratory_rate', 'oxygen_saturation'.
        start_date: "YYYY-MM-DD" inclusive
        end_date: "YYYY-MM-DD" inclusive
        aggregation: 'sum' | 'mean' | 'min' | 'max' | 'count' | 'latest'.
        bucket: 'none' | 'day'.
        allow_historical: bypass 30-day default range limit.

    Returns dict with aggregation, unit, by_source, all_sources, coverage.
    """
    try:
        start_dt, end_dt_inclusive = validate_date_range(start_date, end_date, allow_historical)
        end_dt = end_dt_inclusive + timedelta(days=1)
        if metric in NON_QUANTITY_METRICS:
            raise ValueError(
                f"Metric '{metric}' is not a quantity metric. "
                f"Use get_sleep for sleep_analysis and get_workouts for workout."
            )
        avail = available_metrics(_reader.documents_root)
        if metric not in avail:
            raise ValueError(
                f"Metric '{metric}' has no synced data on this Mac. "
                f"Available: {avail or '(none - has HealthMirror synced yet?)'}"
            )
        if aggregation is not None and aggregation not in ("sum", "mean", "min", "max", "count", "latest"):
            raise ValueError(f"Invalid aggregation '{aggregation}'.")
        if bucket not in ("none", "day"):
            raise ValueError(f"Invalid bucket '{bucket}'.")
    except (DateRangeError, ValueError) as e:
        log_tool_call(
            tool="get_metric",
            params={"metric": metric, "start_date": start_date, "end_date": end_date,
                    "aggregation": aggregation, "bucket": bucket, "allow_historical": allow_historical},
            result_summary={"error": str(e)},
        )
        return {"error": str(e)}

    typed_agg: Optional[Aggregation] = aggregation  # type: ignore[assignment]
    typed_bucket: Literal["none", "day"] = bucket   # type: ignore[assignment]
    result = _get_metric_impl(_reader, metric, start_dt, end_dt,
                              aggregation=typed_agg, bucket=typed_bucket)
    log_tool_call(
        tool="get_metric",
        params={"metric": metric, "start_date": start_date, "end_date": end_date,
                "aggregation": aggregation, "bucket": bucket, "allow_historical": allow_historical},
        result_summary={
            "aggregation_used": result.aggregation,
            "sources_count": len(result.by_source),
            "buckets_count": len(result.all_sources),
            "samples_total": result.coverage["samples_total"],
            "samples_used": result.coverage["samples_used"],
        },
    )
    return result.model_dump(mode="json")


@mcp.tool()
def list_metrics() -> dict:
    """List the quantity metrics actually synced to this Mac, with units.

    Use this before get_metric instead of guessing. What is available depends on
    which metrics the HealthMirror iOS app is configured to export, so it varies
    per user and can change over time.

    Returns {"metrics": [{"metric", "unit", "default_aggregation", "known"}], "count"}.
    `known: false` means the server has no curated unit/default for it - it is
    still queryable, defaulting to mean aggregation, and get_metric will report
    the unit recorded in the data itself (this listing stays a cheap directory
    scan and does not open the JSONL files, so `unit` is null for those here).
    """
    avail = available_metrics(_reader.documents_root)
    out = [{
        "metric": m,
        "unit": METRIC_UNIT.get(m),
        "default_aggregation": DEFAULT_AGGREGATION.get(m, FALLBACK_AGGREGATION),
        "known": m in KNOWN_QUANTITY_METRICS,
    } for m in avail]
    log_tool_call(tool="list_metrics", params={}, result_summary={"count": len(out)})
    return {"metrics": out, "count": len(out)}


@mcp.tool()
def get_workouts(
    start_date: str,
    end_date: str,
    workout_type: Optional[str] = None,
    allow_historical: bool = False,
) -> dict:
    """Query workout records (with multi-source dedup).

    Args:
        start_date: "YYYY-MM-DD" inclusive
        end_date: "YYYY-MM-DD" inclusive
        workout_type: optional filter (e.g. 'running', 'yoga')
        allow_historical: bypass 30-day default range limit.
    """
    try:
        start_dt, end_dt_inclusive = validate_date_range(start_date, end_date, allow_historical)
        end_dt = end_dt_inclusive + timedelta(days=1)
    except DateRangeError as e:
        log_tool_call(
            tool="get_workouts",
            params={"start_date": start_date, "end_date": end_date,
                    "workout_type": workout_type, "allow_historical": allow_historical},
            result_summary={"error": str(e)},
        )
        return {"error": str(e)}

    result = _get_workouts_impl(_reader, start_dt, end_dt, workout_type=workout_type)
    log_tool_call(
        tool="get_workouts",
        params={"start_date": start_date, "end_date": end_date,
                "workout_type": workout_type, "allow_historical": allow_historical},
        result_summary={
            "workouts_count": len(result.workouts),
            "types_seen": [s.workoutType for s in result.summary_by_type],
            "samples_total": result.coverage["samples_total"],
        },
    )
    return result.model_dump(mode="json")


@mcp.tool()
def get_daily_summary(date: str, allow_historical: bool = False, tz: str | None = None) -> dict:
    """Compute one-shot health summary: recovery / cycle / today activity / last night sleep.

    Used by both local dashboards and AI conversations.

    Args:
        date: "YYYY-MM-DD"
        allow_historical: must be True to query data older than 30 days.
        tz: IANA timezone name (e.g. "Asia/Shanghai", "America/New_York", "Asia/Tokyo").
            None → use the Mac's current local timezone. Pass explicitly when
            querying a past date for a day spent in a different timezone: e.g.
            querying "2026-05-18" from New York for a day spent in Shanghai must
            use tz="Asia/Shanghai", otherwise the day window is offset.
    """
    try:
        validate_date_range(date, date, allow_historical)
        result = _compute_daily_summary(_reader, date, tz=tz)
    except (DateRangeError, ValueError) as e:
        log_tool_call(
            tool="get_daily_summary",
            params={"date": date, "allow_historical": allow_historical, "tz": tz},
            result_summary={"error": str(e)},
        )
        return {"error": str(e)}
    log_tool_call(
        tool="get_daily_summary",
        params={"date": date, "allow_historical": allow_historical, "tz": tz},
        result_summary={
            "recovery_score": result.recovery.score,
            "recovery_status": result.recovery.status,
            "cycle_phase": result.cycle.phase,
            "today_steps": result.today_activity.steps,
        },
    )
    return result.model_dump(mode="json")


def main() -> None:
    log.info("Starting HealthMirror MCP server")
    mcp.run()
