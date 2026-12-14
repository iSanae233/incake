"""Shared text protocol for worker debug logs."""

#: 日志调试行的行首标记（见模块文档串「日志两级」；契约 GET /api/runs/<id>）
LOG_DEBUG_PREFIX = "[debug] "


def debug_lines(text):
    """一段（可多行）调试信息 → 逐行带 `LOG_DEBUG_PREFIX` 的文本（无结尾换行）。"""
    lines = str(text).splitlines() or [""]
    return "\n".join(LOG_DEBUG_PREFIX + ln for ln in lines)
