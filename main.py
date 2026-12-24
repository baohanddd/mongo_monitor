"""入口：启动只读 HTTP 页面，或用 --check 在终端快速查看。"""

import argparse
import json
import sys

from analyzer import collect_report
from config import Config, load_config
from mongodb_source import MongoSource
from web import create_server


def print_check(report) -> None:
    """终端输出状态与 Top 慢查询。"""
    s = report.state
    print(f"MongoDB {s.version} | 角色 {', '.join(s.roles) or '未知'} | profiling={s.profiling} slowms={s.slowms}")
    print(f"profile 库: {', '.join(s.profile_dbs) or '无'} | 日志文件: {', '.join(s.log_files) or '未配置'}")
    for err in report.errors:
        print("警告:", err)
    print(f"\nTop {len(report.slowest)} 慢查询 (窗口 {report.window_hours or '全部'}h, ≥{report.min_millis}ms):")
    for i, q in enumerate(report.slowest, 1):
        print(f"{i:2}. {q.millis:>7}ms  {q.ns:<35} {q.plan_summary:<30} {q.ts}  {q.command[:100]}")
    print(f"\nTop {len(report.groups)} 查询模式:")
    for i, g in enumerate(report.groups, 1):
        print(f"{i:2}. max={g.max_millis}ms avg={g.avg_millis}ms 次数={g.count}  {g.ns}  {g.key[:100]}")


def parse_args() -> argparse.Namespace:
    """解析命令行参数。"""
    parser = argparse.ArgumentParser(description="MongoDB 慢查询只读监控")
    parser.add_argument("--check", action="store_true", help="只查一次并打印到终端")
    parser.add_argument("--json", action="store_true", help="配合 --check 输出 JSON")
    parser.add_argument("--hours", type=float, default=None, help="时间窗口（小时，0 表示全部）")
    parser.add_argument("--min-millis", type=int, default=None, help="最小耗时(ms)")
    parser.add_argument("--db", default=None, help="只查看指定数据库")
    parser.add_argument("--include-gui", action="store_true", help="包含 Compass 等桌面客户端记录")
    return parser.parse_args()


def main() -> None:
    """加载配置、连接 MongoDB 并运行。"""
    cfg: Config = load_config()
    args = parse_args()
    source = MongoSource(cfg)
    try:
        if args.check:
            report = collect_report(
                cfg, source, hours=args.hours, min_millis=args.min_millis,
                db=args.db, exclude_gui=not args.include_gui,
            )
            if args.json:
                print(json.dumps(report.to_dict(), ensure_ascii=False, indent=2))
            else:
                print_check(report)
            return
        server = create_server(cfg, source)
        print(f"HTTP 已启动：http://{cfg.host}:{cfg.port}/ （MongoDB {cfg.mongo_host}:{cfg.mongo_port}，账号 {cfg.mongo_user}）")
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止")
    finally:
        source.close()


if __name__ == "__main__":
    sys.exit(main())
