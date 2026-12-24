"""不依赖 MongoDB 的单元测试：日志解析、模式聚合与配置。"""

import base64
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from analyzer import collect_report, group_queries, normalize_command, top_slowest
from config import Config, build_uri
from log_source import parse_slow_line, read_logs
from models import ServerState, SlowQuery
from utils import is_desktop_client, ns_db
from web import copy_button, filter_html, proxy_prefix, repro_command, slowest_table


SLOW_LINE = json.dumps({
    "t": {"$date": "2026-12-24T02:37:17.140Z"},
    "s": "I", "msg": "Slow query",
    "attr": {
        "type": "command", "ns": "fu.logs", "durationMillis": 5009,
        "planSummary": "COUNT_SCAN { _id: 1 }", "docsExamined": 0,
        "keysExamined": 32880000, "nreturned": 1,
        "user": "root@admin", "client": "172.18.144.15",
        "command": {"aggregate": "logs", "pipeline": [{"$count": "count"}]},
    },
})


class MonitorTest(unittest.TestCase):
    """核心纯函数测试。"""

    def test_parse_slow_line(self):
        """正确解析 Slow query 行，非慢查询行忽略。"""
        q = parse_slow_line(SLOW_LINE)
        self.assertIsNotNone(q)
        self.assertEqual(q.ns, "fu.logs")
        self.assertEqual(q.millis, 5009)
        self.assertEqual(q.source, "log")
        self.assertIsNone(parse_slow_line('{"msg":"Listening"}'))

    def test_read_logs_with_filter(self):
        """按时间窗与阈值过滤日志尾部。"""
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "mongod.log"
            p.write_text(SLOW_LINE + "\n", encoding="utf-8")
            rows, files = read_logs((str(p),), 1024, 0, 100)
            self.assertEqual(len(rows), 1)
            self.assertEqual(len(files), 1)
            self.assertEqual(read_logs((str(p),), 1024, 0, 6000)[0], [])

    def test_group_and_top(self):
        """按模式聚合与按耗时排序正确。"""
        items = [
            SlowQuery(None, "fu.users", "query", 300, command='{"find":"users","filter":{"number":665626}}'),
            SlowQuery(None, "fu.users", "query", 600, command='{"find":"users","filter":{"number":123456}}'),
            SlowQuery(None, "fu.logs", "command", 1200, command='{"count":"logs"}'),
        ]
        self.assertEqual(top_slowest(items, 2)[0].millis, 1200)
        groups = group_queries(items, 10)
        self.assertEqual(len(groups), 2)
        users = next(g for g in groups if g.ns == "fu.users")
        self.assertEqual(users.count, 2)
        self.assertEqual(users.max_millis, 600)
        self.assertIn('"?"', normalize_command('{"find":"users","n":1}'))

    def test_build_uri(self):
        """连接串正确转义密码并优先使用显式 URI。"""
        cfg = Config(mongo_host="127.0.0.1", mongo_user="mongo_monitor", mongo_password="a@b")
        self.assertIn("mongo_monitor:a%40b@127.0.0.1:27017", build_uri(cfg))
        self.assertEqual(build_uri(Config(mongo_uri="mongodb://x/y")), "mongodb://x/y")

    def test_db_filter_and_dropdown(self):
        """选定数据库后只返回该库记录，选项仍保留全部可见库。"""
        class StubSource:
            def state(self):
                return ServerState(version="4.4.6", profile_dbs=["fu", "vote"])

            def fetch_profiles(self, hours, min_millis, max_scan, dbs=None, exclude_gui=True):
                targets = dbs if dbs is not None else ["fu", "vote"]
                return [SlowQuery(None, f"{db}.logs", "query", 200, source="profile") for db in targets]

            def current_ops(self):
                return [SlowQuery(None, "fu.users", "query", 1200, source="currentOp")]

        cfg = Config()
        all_report = collect_report(cfg, StubSource(), with_ops=True)
        self.assertEqual(all_report.databases, ["fu", "vote"])
        self.assertEqual(len(all_report.slowest), 2)
        fu_report = collect_report(cfg, StubSource(), with_ops=True, db="fu")
        self.assertEqual(fu_report.db, "fu")
        self.assertEqual(fu_report.databases, ["fu", "vote"])
        self.assertTrue(all(q.ns.startswith("fu.") for q in fu_report.slowest + fu_report.current_ops))
        self.assertEqual(len(fu_report.current_ops), 1)
        form = filter_html(0, 100, 20, 60, fu_report.db, fu_report.databases)
        self.assertIn('<select name="db">', form)
        self.assertIn('<option value="fu" selected>fu</option>', form)
        self.assertIn("db=fu", form)
        self.assertIn('name="exclude_gui" value="1" checked', form)
        self.assertIn("exclude_gui=1", form)
        self.assertEqual(ns_db("fu20250805.logs"), "fu20250805")

    def test_proxy_prefix(self):
        """反向代理前缀校验与页面链接拼接正确。"""
        self.assertEqual(proxy_prefix("/mongo_monitor/"), "/mongo_monitor")
        self.assertEqual(proxy_prefix(""), "")
        self.assertEqual(proxy_prefix("/mongo_monitor\"/><script>"), "")
        self.assertEqual(proxy_prefix("mongo_monitor"), "")
        form = filter_html(24, 100, 20, 60, prefix="/mongo_monitor")
        self.assertIn('action="/mongo_monitor/"', form)
        self.assertIn('href="/mongo_monitor/api/slow?', form)

    def test_desktop_client_filter(self):
        """默认排除 Compass 等桌面客户端，可显式关闭过滤。"""
        self.assertTrue(is_desktop_client("MongoDB Compass"))
        self.assertTrue(is_desktop_client("Studio 3T"))
        self.assertFalse(is_desktop_client(""))
        self.assertFalse(is_desktop_client("my-python-service"))

        class StubSource:
            def state(self):
                return ServerState(version="4.4.6", profile_dbs=["fu"])

            def fetch_profiles(self, hours, min_millis, max_scan, dbs=None, exclude_gui=True):
                rows = [
                    SlowQuery(None, "fu.logs", "command", 22000, app_name="MongoDB Compass",
                              command='{"aggregate":"logs","$db":"fu"}'),
                    SlowQuery(None, "fu.users", "query", 466, app_name="",
                              command='{"find":"users","filter":{"a":1},"$db":"fu"}'),
                ]
                return [q for q in rows if not (exclude_gui and is_desktop_client(q.app_name))]

            def current_ops(self):
                return [SlowQuery(None, "fu.logs", "command", 3000, app_name="MongoDB Compass")]

        cfg = Config()
        default_report = collect_report(cfg, StubSource(), with_ops=True)
        self.assertEqual([q.millis for q in default_report.slowest], [466])
        self.assertEqual(len(default_report.groups), 1)
        self.assertEqual(default_report.current_ops, [])
        self.assertTrue(default_report.exclude_gui)

        all_report = collect_report(cfg, StubSource(), with_ops=True, exclude_gui=False)
        self.assertEqual(len(all_report.slowest), 2)
        self.assertEqual(len(all_report.current_ops), 1)
        self.assertFalse(all_report.exclude_gui)
        self.assertIn("exclude_gui=0", filter_html(0, 100, 20, 60, exclude_gui=False))

    def test_repro_command_and_copy_button(self):
        """每行复制内容是可执行的 mongosh 命令，并经过安全编码。"""
        q = SlowQuery(
            None, "fu20250805.logs", "command", 22988,
            plan_summary="IXSCAN { type: 1 }", app_name="MongoDB Compass",
            command='{"aggregate":"logs","pipeline":[{"$match":{"type":"_view"}}],"$db":"fu20250805"}',
        )
        text = repro_command(q.ns, q.command, q.ts, q.millis, q.plan_summary, q.app_name)
        self.assertIn('db.getSiblingDB("fu20250805").runCommand({', text)
        self.assertNotIn('"$db"', text)
        self.assertIn('"$match"', text)
        self.assertIn("MongoDB Compass", text)

        btn = copy_button(text)
        self.assertIn('class="copy"', btn)
        self.assertIn('data-copy="', btn)
        self.assertNotIn("<script", btn)
        decoded = base64.b64decode(btn.split('data-copy="')[1].split('"')[0]).decode("utf-8")
        self.assertEqual(decoded, text)
        self.assertIn("data-copy=", slowest_table([q]))


if __name__ == "__main__":
    unittest.main()
