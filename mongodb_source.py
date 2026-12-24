"""MongoDB 只读采集：system.profile、currentOp 与服务器监控状态。"""

import json
from datetime import datetime, timedelta

from pymongo import MongoClient
from pymongo.errors import PyMongoError

from config import Config, build_uri
from models import ServerState, SlowQuery
from utils import desktop_client_regex, is_desktop_client, utc_now


def _text(doc: dict, key: str, limit: int = 16000) -> str:
    """把 command 等字典或值压缩成文本，保留完整命令供复制复现。"""
    value = doc.get(key, "")
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, default=str)[:limit]
    return str(value or "")[:limit]


class MongoSource:
    """封装 mongo_monitor 账号的全部只读查询。"""

    def __init__(self, cfg: Config):
        self.cfg = cfg
        self._db_cache: tuple[list[str], datetime] | None = None
        self.client = MongoClient(
            build_uri(cfg),
            serverSelectionTimeoutMS=3000,
            connectTimeoutMS=3000,
            directConnection=cfg.direct_connection,
            tls=cfg.tls,
            tlsCAFile=cfg.tls_ca_file or None,
            retryWrites=False,
        )

    def close(self) -> None:
        """关闭 MongoDB 连接池。"""
        self.client.close()

    def state(self) -> ServerState:
        """读取版本、角色、profiling 状态与可用 profile 库。"""
        info = self.client.server_info()
        status = self.client.admin.command("connectionStatus")["authInfo"]
        try:
            prof = self.client.admin.command("profile", -1)
            profiling, slowms = str(prof["was"]), int(prof.get("slowms", 0))
        except Exception:
            profiling, slowms = "未知", 0
        dbs = self.profile_dbs()
        roles = [f"{r['role']}@{r['db']}" for r in status.get("authenticatedUserRoles", [])]
        return ServerState(
            version=str(info.get("version", "")),
            roles=roles,
            profiling=profiling,
            slowms=slowms,
            profile_dbs=dbs,
        )

    def profile_dbs(self) -> list[str]:
        """探测可读的 system.profile 库（clusterMonitor 无 listCollections 权限）。"""
        now = utc_now()
        if self._db_cache and (now - self._db_cache[1]) < timedelta(seconds=60):
            return self._db_cache[0]
        names = self.client.list_database_names()
        if self.cfg.dbs:
            names = [n for n in names if n in self.cfg.dbs]
        else:
            names = [n for n in names if n not in ("admin", "local", "config")]
        found = [n for n in names if self._has_profile(n)]
        self._db_cache = (found, now)
        return found

    def _has_profile(self, db_name: str) -> bool:
        """发一次极小的 find 探测该库的 system.profile 是否可读。"""
        try:
            next(self.client[db_name].system.profile.find({}, {"_id": 1}).limit(1), None)
            return True
        except PyMongoError:
            return False

    def fetch_profiles(
        self, hours: float, min_millis: int, max_scan: int,
        dbs: list[str] | None = None, exclude_gui: bool = True,
    ) -> list[SlowQuery]:
        """按时间窗与耗时阈值读取指定库（默认全部）的 system.profile。"""
        since = utc_now() - timedelta(hours=hours) if hours > 0 else None
        query: dict = {"millis": {"$gte": min_millis}}
        if since:
            query["ts"] = {"$gte": since}
        if exclude_gui:
            # 在数据库层先排除桌面客户端，避免占用 max_scan 名额
            query["appName"] = {"$not": desktop_client_regex()}
        result = []
        for db in self.profile_dbs() if dbs is None else dbs:
            cur = self.client[db].system.profile.find(
                query, sort=[("millis", -1)], limit=max_scan
            )
            for doc in cur:
                q = profile_to_slow_query(doc)
                if exclude_gui and is_desktop_client(q.app_name):
                    continue
                result.append(q)
        return result

    def current_ops(self, min_seconds: int = 1) -> list[SlowQuery]:
        """读取当前运行超过阈值的操作（只读）。"""
        cmd = {
            "currentOp": True,
            "secs_running": {"$gte": min_seconds},
            "op": {"$ne": "none"},
        }
        ops = self.client.admin.command(cmd).get("inprog", [])
        return [current_op_to_slow_query(op) for op in ops]


def profile_to_slow_query(doc: dict) -> SlowQuery:
    """把 system.profile 文档转换成统一的慢查询结构。"""
    return SlowQuery(
        ts=doc.get("ts"),
        ns=str(doc.get("ns", "")),
        op=str(doc.get("op", "")),
        millis=int(doc.get("millis", 0)),
        plan_summary=str(doc.get("planSummary", ""))[:160],
        docs_examined=int(doc.get("docsExamined", 0)),
        keys_examined=int(doc.get("keysExamined", 0)),
        nreturned=int(doc.get("nreturned", 0)),
        user=str(doc.get("user", "")),
        client=str(doc.get("client", "")),
        app_name=str(doc.get("appName", "")),
        query_hash=str(doc.get("queryHash", "")),
        command=_text(doc, "command"),
        source="profile",
    )


def current_op_to_slow_query(op: dict) -> SlowQuery:
    """把 currentOp 结果转换成统一的慢查询结构。"""
    cmd = op.get("command", {})
    db = cmd.get("$db", "") if isinstance(cmd, dict) else ""
    ns = str(op.get("ns", ""))
    return SlowQuery(
        ts=None,
        ns=ns or str(db),
        op=str(op.get("op", "")),
        millis=int(float(op.get("secs_running", 0)) * 1000),
        plan_summary="(运行中)",
        user=str(op.get("effectiveUser", op.get("user", ""))),
        client=str(op.get("client", "")),
        app_name=str(op.get("appName", "")),
        command=_text(op, "command"),
        source="currentOp",
    )
