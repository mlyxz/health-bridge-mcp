"""路径常量 + 配置。对齐 docs/schema-v1.md §6。"""

from pathlib import Path

# §6.1 — iCloud 容器（同步过来的 raw + tombstones + logs）
#
# Apple 路径转换规则：所有 `.` 换 `~`。
# container ID `iCloud.com.mlyz.HealthBridge` → 目录名 `iCloud~com~mlyz~HealthBridge`
ICLOUD_DOCUMENTS_ROOT: Path = (
    Path.home()
    / "Library/Mobile Documents/iCloud~com~mlyz~HealthBridge/Documents"
)

# §6.3 — Mac app local（MCP server 单写者）
MAC_APP_LOCAL_ROOT: Path = Path.home() / "Library/Application Support/HealthBridge"
SUMMARY_ROOT: Path = MAC_APP_LOCAL_ROOT / "summary"

# raw / tombstone 路径
RAW_ROOT: Path = ICLOUD_DOCUMENTS_ROOT / "raw"
TOMBSTONES_ROOT: Path = RAW_ROOT / "_tombstones"

# 睡眠 episode 切分阈值（schema-v1.md §9 推荐 ≤ 30 分钟的 awake 视为同一 episode）
SLEEP_EPISODE_GAP_THRESHOLD_MIN: int = 30
