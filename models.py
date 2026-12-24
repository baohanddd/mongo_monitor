"""数据载体：慢查询明细、模式聚合、服务器状态与页面报告。"""

from dataclasses import dataclass, field
from datetime import datetime


@dataclass
class SlowQuery:
    """单条慢查询记录。"""

    ts: datetime | None
    ns: str
    op: str
    millis: int
    plan_summary: str = ""
    docs_examined: int = 0
    keys_examined: int = 0
    nreturned: int = 0
    user: str = ""
    client: str = ""
    app_name: str = ""
    query_hash: str = ""
    command: str = ""
    source: str = "profile"

    def to_dict(self) -> dict:
        """转成可 JSON 序列化的字典。"""
        return {
            "ts": self.ts.isoformat() if self.ts else "",
            "ns": self.ns,
            "op": self.op,
            "millis": self.millis,
            "plan_summary": self.plan_summary,
            "docs_examined": self.docs_examined,
            "keys_examined": self.keys_examined,
            "nreturned": self.nreturned,
            "user": self.user,
            "client": self.client,
            "app_name": self.app_name,
            "query_hash": self.query_hash,
            "command": self.command,
            "source": self.source,
        }


@dataclass
class QueryGroup:
    """同一查询模式的聚合统计。"""

    key: str
    ns: str
    op: str
    count: int
    max_millis: int
    avg_millis: int
    total_millis: int
    plan_summary: str = ""
    command: str = ""
    last_ts: datetime | None = None

    def to_dict(self) -> dict:
        """转成可 JSON 序列化的字典。"""
        return {
            "key": self.key,
            "ns": self.ns,
            "op": self.op,
            "count": self.count,
            "max_millis": self.max_millis,
            "avg_millis": self.avg_millis,
            "total_millis": self.total_millis,
            "plan_summary": self.plan_summary,
            "command": self.command,
            "last_ts": self.last_ts.isoformat() if self.last_ts else "",
        }


@dataclass
class ServerState:
    """MongoDB 连接与监控权限状态。"""

    version: str = ""
    roles: list[str] = field(default_factory=list)
    profiling: str = ""
    slowms: int = 0
    profile_dbs: list[str] = field(default_factory=list)
    log_files: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        """转成可 JSON 序列化的字典。"""
        return {
            "version": self.version,
            "roles": self.roles,
            "profiling": self.profiling,
            "slowms": self.slowms,
            "profile_dbs": self.profile_dbs,
            "log_files": self.log_files,
        }


@dataclass
class Report:
    """一次页面渲染所需的全部结果。"""

    generated_at: datetime
    window_hours: float
    min_millis: int
    top_n: int
    state: ServerState
    slowest: list[SlowQuery]
    groups: list[QueryGroup]
    current_ops: list[SlowQuery]
    db: str = ""
    databases: list[str] = field(default_factory=list)
    exclude_gui: bool = True
    errors: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        """转成可 JSON 序列化的字典。"""
        return {
            "generated_at": self.generated_at.isoformat(),
            "window_hours": self.window_hours,
            "min_millis": self.min_millis,
            "top_n": self.top_n,
            "db": self.db,
            "databases": self.databases,
            "exclude_gui": self.exclude_gui,
            "state": self.state.to_dict(),
            "slowest": [q.to_dict() for q in self.slowest],
            "groups": [g.to_dict() for g in self.groups],
            "current_ops": [q.to_dict() for q in self.current_ops],
            "errors": self.errors,
        }
