"""通用小工具。"""

import re
from datetime import datetime, timezone

# 常见桌面数据库客户端的 appName 关键字（不区分大小写）
DESKTOP_CLIENT_PATTERNS = (
    "compass",
    "studio3t", "studio 3t",
    "robo3t", "robo 3t", "robomongo",
    "nosqlbooster",
    "dbeaver",
    "tableplus",
)


def desktop_client_regex() -> re.Pattern:
    """返回匹配桌面客户端 appName 的正则，供服务端查询与 Python 过滤共用。"""
    return re.compile("|".join(DESKTOP_CLIENT_PATTERNS), re.I)


def is_desktop_client(app_name: str) -> bool:
    """判断 appName 是否来自桌面客户端（如 MongoDB Compass）。"""
    return bool(desktop_client_regex().search(str(app_name or "")))


def utc_now() -> datetime:
    """返回 naive UTC 时间，与 pymongo 读取的 BSON Date 一致。"""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def ns_db(ns: str) -> str:
    """从 'db.collection' 命名空间中取出库名。"""
    return str(ns or "").split(".", 1)[0]
