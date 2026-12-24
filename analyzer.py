"""结果整理：按耗时排序、按查询模式聚合、生成页面报告。"""

import json
import re

from config import Config
from log_source import read_logs
from models import QueryGroup, Report, ServerState, SlowQuery
from mongodb_source import MongoSource
from utils import is_desktop_client, ns_db, utc_now


def _mask_value(value: object, depth: int = 0) -> object:
    """保留命令结构（键名），把具体字面量替换为 ?。"""
    if depth > 8:
        return "?"
    if isinstance(value, dict):
        return {k: _mask_value(v, depth + 1) for k, v in list(value.items())[:12]}
    if isinstance(value, list):
        return [_mask_value(v, depth + 1) for v in value[:6]]
    return "?"


def normalize_command(text: str, limit: int = 180) -> str:
    """规范化命令文本，让相似查询归为同一可读模式。"""
    try:
        clean = json.dumps(_mask_value(json.loads(text)), ensure_ascii=False)
    except (json.JSONDecodeError, TypeError, ValueError):
        clean = re.sub(r"\s+", " ", text or "")
        clean = re.sub(r'"(?:[^"\\]|\\.)*"', '"?"', clean)
        clean = re.sub(r"\b\d+\b", "?", clean)
    return clean[:limit]


def query_signature(q: SlowQuery) -> str:
    """优先使用 queryHash，否则用规范化命令作为模式键。"""
    return q.query_hash or normalize_command(q.command)


def group_queries(items: list[SlowQuery], limit: int) -> list[QueryGroup]:
    """按「库.集合 + 操作 + 模式」聚合，按最大耗时降序。"""
    groups: dict[tuple[str, str, str], QueryGroup] = {}
    for q in items:
        sig = query_signature(q)
        key = (q.ns, q.op, sig)
        g = groups.get(key)
        if g is None:
            g = QueryGroup(
                key=sig,
                ns=q.ns,
                op=q.op,
                count=0,
                max_millis=0,
                avg_millis=0,
                total_millis=0,
                plan_summary=q.plan_summary,
                command=q.command[:300],
                last_ts=q.ts,
            )
            groups[key] = g
        g.count += 1
        g.max_millis = max(g.max_millis, q.millis)
        g.total_millis += q.millis
        if q.ts and (not g.last_ts or q.ts > g.last_ts):
            g.last_ts = q.ts
    for g in groups.values():
        g.avg_millis = round(g.total_millis / g.count)
    return sorted(groups.values(), key=lambda g: (g.max_millis, g.total_millis), reverse=True)[:limit]


def top_slowest(items: list[SlowQuery], limit: int) -> list[SlowQuery]:
    """取耗时最长的若干条明细。"""
    return sorted(items, key=lambda q: q.millis, reverse=True)[:limit]


def collect_report(
    cfg: Config,
    source: MongoSource,
    hours: float | None = None,
    min_millis: int | None = None,
    top_n: int | None = None,
    with_ops: bool = True,
    db: str | None = None,
    exclude_gui: bool = True,
) -> Report:
    """汇总 profile、日志与当前长操作，可按库及桌面客户端过滤并生成报告。"""
    hours = cfg.window_hours if hours is None else hours
    min_millis = cfg.min_millis if min_millis is None else min_millis
    top_n = cfg.top_n if top_n is None else top_n
    db = "" if db is None else str(db).strip()
    errors: list[str] = []
    try:
        state = source.state()
    except Exception as exc:
        state = ServerState()
        errors.append(f"MongoDB 状态读取失败：{exc}")
    items = []
    # 选定库有 profile 时只扫该库，减少无谓的探测与读取
    if not db or db in state.profile_dbs:
        try:
            targets = [db] if db else None
            items.extend(source.fetch_profiles(
                hours, min_millis, cfg.max_scan, targets, exclude_gui=exclude_gui
            ))
        except Exception as exc:
            errors.append(f"system.profile 读取失败：{exc}")
    try:
        logs, files = read_logs(cfg.log_paths, cfg.log_tail_bytes, hours, min_millis)
        items.extend(logs)
        state.log_files = files
    except Exception as exc:
        errors.append(f"日志读取失败：{exc}")
    ops = []
    if with_ops:
        try:
            ops = top_slowest(source.current_ops(), top_n)
        except Exception as exc:
            errors.append(f"currentOp 读取失败：{exc}")
    # 下拉菜单选项取自所有可见库（含当前所选库），再按所选库收窄结果
    databases = sorted(
        set(state.profile_dbs)
        | {name for q in items + ops if (name := ns_db(q.ns))}
        | ({db} if db else set())
    )
    if db:
        items = [q for q in items if ns_db(q.ns) == db]
        ops = [q for q in ops if ns_db(q.ns) == db]
    if exclude_gui:
        # 日志与 currentOp 的结果在 Python 层统一过滤桌面客户端
        items = [q for q in items if not is_desktop_client(q.app_name)]
        ops = [q for q in ops if not is_desktop_client(q.app_name)]
    return Report(
        generated_at=utc_now(),
        window_hours=hours,
        min_millis=min_millis,
        top_n=top_n,
        state=state,
        slowest=top_slowest(items, top_n),
        groups=group_queries(items, top_n),
        current_ops=ops,
        db=db,
        databases=databases,
        exclude_gui=exclude_gui,
        errors=errors,
    )
