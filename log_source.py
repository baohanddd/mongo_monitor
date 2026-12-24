"""mongod.log 慢查询解析：profiling 关闭时的主要数据来源。"""

import glob
import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

from models import SlowQuery
from utils import utc_now


def expand_paths(patterns: tuple[str, ...]) -> list[Path]:
    """展开日志路径或通配符，去重后返回文件列表。"""
    files: set[Path] = set()
    for pattern in patterns:
        for path in glob.glob(pattern):
            p = Path(path)
            if p.is_file():
                files.add(p)
    return sorted(files)


def tail_lines(path: Path, max_bytes: int) -> list[str]:
    """只读取文件末尾指定字节，避免扫描 GB 级历史日志。"""
    with path.open("rb") as fh:
        fh.seek(0, 2)
        size = fh.tell()
        fh.seek(max(0, size - max_bytes))
        data = fh.read()
    lines = data.decode("utf-8", errors="replace").splitlines()
    return lines[1:] if size > max_bytes and lines else lines


def parse_ts(raw: object) -> datetime | None:
    """把日志中的 $date 字符串转成 naive UTC 时间。"""
    if not isinstance(raw, str):
        return None
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        return dt.astimezone(timezone.utc).replace(tzinfo=None)
    except ValueError:
        return None


def mask_command(value: object) -> str:
    """压缩命令为单行文本，保留完整内容供页面复制复现。"""
    if isinstance(value, (dict, list)):
        text = json.dumps(value, ensure_ascii=False, default=str)
    else:
        text = str(value or "")
    return re.sub(r"\s+", " ", text)[:16000]


def parse_slow_line(line: str) -> SlowQuery | None:
    """解析一行 JSON 格式的 mongod Slow query 日志。"""
    if '"Slow query"' not in line:
        return None
    try:
        entry = json.loads(line)
    except json.JSONDecodeError:
        return None
    if entry.get("msg") != "Slow query":
        return None
    attr = entry.get("attr") or {}
    # 4.4 日志用 durationMillis，较新版本 / profile 用 millis
    millis = int(attr.get("durationMillis", attr.get("millis", 0)))
    if millis <= 0:
        return None
    return SlowQuery(
        ts=parse_ts((entry.get("t") or {}).get("$date")),
        ns=str(attr.get("ns", "")),
        op=str(attr.get("type", "command")),
        millis=millis,
        plan_summary=str(attr.get("planSummary", ""))[:160],
        docs_examined=int(attr.get("docsExamined", 0)),
        keys_examined=int(attr.get("keysExamined", 0)),
        nreturned=int(attr.get("nreturned", 0)),
        user=str(attr.get("user", entry.get("user", ""))),
        client=str(attr.get("client", entry.get("client", ""))),
        app_name=str(attr.get("appName", entry.get("appName", ""))),
        query_hash=str(attr.get("queryHash", "")),
        command=mask_command(attr.get("command")),
        source="log",
    )


def read_logs(
    patterns: tuple[str, ...], max_bytes: int, hours: float, min_millis: int
) -> tuple[list[SlowQuery], list[str]]:
    """读取全部配置日志的尾部慢查询，返回明细与文件名。"""
    if not patterns:
        return [], []
    since = utc_now() - timedelta(hours=hours) if hours > 0 else None
    result: list[SlowQuery] = []
    files = expand_paths(patterns)
    for path in files:
        for line in tail_lines(path, max_bytes):
            item = parse_slow_line(line)
            if not item or item.millis < min_millis:
                continue
            if since and item.ts and item.ts < since:
                continue
            result.append(item)
    return result, [str(p) for p in files]
