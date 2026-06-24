"""HealthMirror - 本地 Apple Health 数据库 + MCP 查询接口。

Library + MCP tool 双形态：
- `from health_bridge_mcp import compute_daily_summary, get_sleep, ...` 拿到 pure library function（不依赖 mcp 包）
- 跑 MCP server：`uv run health-bridge-mcp` → 启动 server.py:main()

两边共享 single source of truth：trusted Python 程序直接 import library；
AI 通过 MCP 协议调 server。
"""

from __future__ import annotations

from .daily_summary import DailySummary, compute_daily_summary
from .metric import Aggregation, MetricQueryResult, get_metric
from .models import (
    CategoryValue,
    HealthSampleRecord,
    QuantityValue,
    SampleValue,
    SleepQueryResult,
    TombstoneRecord,
    WorkoutValue,
)
from .sleep import get_sleep
from .store import JSONLReader, TombstoneIndex
from .workout import WorkoutsQueryResult, get_workouts

__all__ = [
    # Pure library functions (work without mcp installed)
    "compute_daily_summary",
    "get_sleep",
    "get_metric",
    "get_workouts",
    # Data classes
    "DailySummary",
    "HealthSampleRecord",
    "TombstoneRecord",
    "SampleValue",
    "QuantityValue",
    "CategoryValue",
    "WorkoutValue",
    "SleepQueryResult",
    "MetricQueryResult",
    "WorkoutsQueryResult",
    "Aggregation",
    # Plumbing
    "JSONLReader",
    "TombstoneIndex",
]
