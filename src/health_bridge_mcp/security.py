"""Hardening A + B：日期范围限制 + 查询审计日志。

设计：
- A：默认拒绝超过 30 天前的查询，要 `allow_historical=True` 才允许
- B：每个 tool call 写一行 JSON 到 audit.log，方便用户审计 AI 调用了什么
- C（月经默认隐藏）：不做（按用户偏好）
- D（sandbox-exec）：单独做，见 sandbox.sb
- E（per-query 弹窗）：不做，UX 摩擦大
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import config

log = logging.getLogger(__name__)


# ---------- A: 日期范围限制 ----------

DEFAULT_HISTORY_DAYS = 30


class DateRangeError(ValueError):
    """Caller 传了不合理 / 超出默认范围的日期。返回到 MCP client 作为 tool error。"""


def validate_date_range(
    start_date: str,
    end_date: str,
    allow_historical: bool,
) -> tuple[datetime, datetime]:
    """Hardening A：默认拒绝超过 30 天前的查询。

    返回解析后的 [start_dt, end_dt]（UTC，end_date 当天 00:00；caller 再加 1 day 转成 half-open）。
    """
    try:
        start_dt = datetime.fromisoformat(f"{start_date}T00:00:00+00:00")
        end_dt = datetime.fromisoformat(f"{end_date}T00:00:00+00:00")
    except ValueError as e:
        raise DateRangeError(f"Invalid date format (expected YYYY-MM-DD): {e}") from e

    if end_dt < start_dt:
        raise DateRangeError(
            f"end_date ({end_date}) must be on or after start_date ({start_date})"
        )

    if not allow_historical:
        cutoff = datetime.now(timezone.utc) - timedelta(days=DEFAULT_HISTORY_DAYS)
        if start_dt < cutoff:
            raise DateRangeError(
                f"start_date ({start_date}) is older than {DEFAULT_HISTORY_DAYS} days. "
                f"Pass allow_historical=True to query older data explicitly. "
                f"This default protects against accidentally pulling large history into the AI context."
            )

    return start_dt, end_dt


# ---------- B: 查询审计日志 ----------

AUDIT_LOG: Path = config.MAC_APP_LOCAL_ROOT / "audit.log"


def log_tool_call(tool: str, params: dict, result_summary: dict) -> None:
    """每个 tool call 写一行 JSON 到 audit.log。

    写 metadata（tool 名、params、result summary：sample 计数 + 少量派生值，
    如 daily summary 的 recovery score）——**不写原始 sample 值**。
    可以定期 `tail -f audit.log` 看 AI 调用了什么。
    """
    try:
        AUDIT_LOG.parent.mkdir(parents=True, exist_ok=True)
        entry = {
            "timestamp": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
            "tool": tool,
            "params": params,
            "result_summary": result_summary,
        }
        with AUDIT_LOG.open("a") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except OSError as e:
        # 审计失败不该阻塞 query，但要 log 出来
        log.error("Failed to write audit log: %s", e)
