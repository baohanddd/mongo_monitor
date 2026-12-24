"""轻量 HTTP 服务：只提供只读慢查询页面与 JSON 接口。"""

import base64
import html
import json
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlsplit

from analyzer import collect_report
from config import Config
from models import QueryGroup, Report, ServerState, SlowQuery
from mongodb_source import MongoSource
from utils import ns_db

CLIPBOARD_JS = """<script>
function legacyCopy(text) {
  const ta = document.createElement('textarea');
  ta.value = text;
  ta.setAttribute('readonly', '');
  ta.style.position = 'fixed';
  ta.style.opacity = '0';
  document.body.appendChild(ta);
  ta.select();
  ta.setSelectionRange(0, ta.value.length);
  const ok = document.execCommand('copy');
  ta.remove();
  if (!ok) throw new Error('copy failed');
}
function manualCopy(text) {
  const box = document.createElement('textarea');
  box.value = text;
  box.style.cssText = 'position:fixed;left:15%;top:20%;width:70%;height:260px;z-index:9999';
  box.title = '请按 Cmd/Ctrl+C 手动复制';
  document.body.appendChild(box);
  box.focus();
  box.select();
}
document.addEventListener('click', async (e) => {
  const btn = e.target.closest('button.copy');
  if (!btn) return;
  const bytes = Uint8Array.from(atob(btn.dataset.copy), c => c.charCodeAt(0));
  const text = new TextDecoder('utf-8').decode(bytes);
  try {
    try {
      legacyCopy(text);  // 同步执行，保留点击时的用户手势
    } catch (err) {
      if (!navigator.clipboard || !window.isSecureContext) throw err;
      await navigator.clipboard.writeText(text);
    }
    btn.textContent = '已复制';
    btn.classList.add('ok');
  } catch (err) {
    btn.textContent = '请手动复制';
    btn.classList.add('fail');
    manualCopy(text);
  }
  setTimeout(() => {
    btn.textContent = '复制';
    btn.classList.remove('ok', 'fail');
  }, 2500);
});
</script>"""


def esc(value: object) -> str:
    """HTML 转义，防止数据库内容注入页面。"""
    return html.escape(str(value or ""), quote=True)


def proxy_prefix(raw: str) -> str:
    """校验反向代理传入的 URL 前缀（如 /mongo_monitor），非法则忽略。"""
    prefix = raw.strip().rstrip("/")
    if not prefix or not re.fullmatch(r"/[A-Za-z0-9/_.-]*", prefix):
        return ""
    return prefix


def fmt_ts(ts) -> str:
    """格式化 UTC 时间。"""
    return ts.strftime("%Y-%m-%d %H:%M:%S") if ts else "-"


def fmt_num(value: int) -> str:
    """千分位数字展示。"""
    return f"{int(value):,}"


def _one_line(value: object) -> str:
    """把注释字段压成单行，避免破坏 JS 注释。"""
    return " ".join(str(value or "").split())


def repro_command(
    ns: str, command: str, ts=None, millis: int = 0,
    plan_summary: str = "", app_name: str = "",
) -> str:
    """生成可贴到本地 mongosh / Compass 执行的复现命令。"""
    db_name = ns_db(ns) or "admin"
    header = f"// {fmt_ts(ts)} UTC | {millis}ms | {_one_line(ns)} | {_one_line(plan_summary)}"
    if app_name:
        header += f" | {_one_line(app_name)}"
    try:
        doc = json.loads(command or "{}")
        if isinstance(doc, dict):
            doc.pop("$db", None)  # 目标库由 getSiblingDB 指定
        body = json.dumps(doc, ensure_ascii=False, indent=2)
    except (json.JSONDecodeError, TypeError, ValueError):
        return f"{header}\n// 命令文本可能不完整，原始摘要：\n// {_one_line(command)}"
    return f'{header}\ndb.getSiblingDB({json.dumps(db_name, ensure_ascii=False)}).runCommand({body})'


def copy_button(text: str, title: str = "复制可在本地 mongosh 执行的命令") -> str:
    """用 base64 承载复制内容，避免命令里的引号或脚本标签破坏页面。"""
    encoded = base64.b64encode(text.encode("utf-8")).decode("ascii")
    return f'<button type="button" class="copy" data-copy="{encoded}" title="{esc(title)}">复制</button>'


def status_html(state: ServerState, errors: list[str]) -> str:
    """渲染连接与权限状态栏。"""
    cards = [
        ("MongoDB", esc(state.version or "未连接")),
        ("监控角色", esc(", ".join(state.roles) or "未知")),
        ("Profiling", esc(state.profiling) + f" / slowms={state.slowms}"),
        ("profile 库", esc(", ".join(state.profile_dbs) or "无")),
        ("日志文件", esc(", ".join(Path(p).name for p in state.log_files) or "未配置")),
    ]
    out = "".join(f'<div class="card"><b>{k}</b><span>{v}</span></div>' for k, v in cards)
    if errors:
        out += '<div class="err">' + esc("；".join(errors)) + "</div>"
    return out


def filter_html(
    hours: float, min_millis: int, top_n: int, refresh: int,
    db: str = "", databases: list[str] | tuple[str, ...] = (),
    exclude_gui: bool = True, prefix: str = "",
) -> str:
    """渲染时间窗口、数据库、阈值与桌面客户端筛选表单。"""
    options = [(1, "最近 1 小时"), (6, "最近 6 小时"), (24, "最近 24 小时"),
               (72, "最近 3 天"), (168, "最近 7 天"), (720, "最近 30 天"), (0, "全部历史")]
    sel = "".join(
        f'<option value="{h}"{" selected" if abs(hours - h) < 0.01 else ""}>{label}</option>'
        for h, label in options
    )
    db_sel = '<option value="">全部数据库</option>' + "".join(
        f'<option value="{esc(name)}"{" selected" if name == db else ""}>{esc(name)}</option>'
        for name in databases
    )
    gui_flag = 1 if exclude_gui else 0
    base = esc(prefix)
    api_url = (f"{base}/api/slow?hours={hours}&db={quote(db, safe='')}&min_millis={min_millis}"
               f"&top={top_n}&exclude_gui={gui_flag}")
    return f"""<form class="filters" method="get" action="{base}/">
      <label>时间范围 <select name="hours">{sel}</select></label>
      <label>数据库 <select name="db">{db_sel}</select></label>
      <label>最小耗时(ms) <input type="number" name="min_millis" min="0" value="{min_millis}"></label>
      <label>Top N <input type="number" name="top" min="1" max="200" value="{top_n}"></label>
      <label><input type="checkbox" name="ops" value="1" checked> 当前长操作</label>
      <label><input type="hidden" name="exclude_gui" value="0"><input type="checkbox" name="exclude_gui" value="1"{" checked" if exclude_gui else ""}> 排除桌面客户端(Compass等)</label>
      <button type="submit">查询</button>
      <span class="meta">页面每 {refresh}s 自动刷新 · <a href="{api_url}">JSON</a></span>
    </form>"""


def slowest_table(items: list[SlowQuery]) -> str:
    """渲染最慢单条查询明细表，每行带一键复制命令。"""
    head = "<tr><th>复制</th><th>时间(UTC)</th><th>耗时(ms)</th><th>来源</th><th>命名空间</th><th>操作</th><th>执行计划</th><th>扫描/返回</th><th>用户 / 客户端</th><th>命令摘要</th></tr>"
    rows = []
    for q in items:
        scan = f"{fmt_num(q.docs_examined)} / {fmt_num(q.keys_examined)} / {fmt_num(q.nreturned)}"
        who = f"{esc(q.user)}<br>{esc(q.client)} {esc(q.app_name)}"
        cmd = repro_command(q.ns, q.command, q.ts, q.millis, q.plan_summary, q.app_name)
        rows.append(
            "<tr>" + "".join(f"<td>{c}</td>" for c in [
                copy_button(cmd), fmt_ts(q.ts), f'<b class="ms">{fmt_num(q.millis)}</b>',
                esc(q.source), esc(q.ns), esc(q.op), esc(q.plan_summary), scan, who,
                f'<code title="{esc(q.command)}">{esc(q.command[:180])}</code>',
            ]) + "</tr>"
        )
    return f'<table>{head}{"".join(rows) or "<tr><td colspan=10>暂无数据</td></tr>"}</table>'


def groups_table(items: list[QueryGroup]) -> str:
    """渲染按查询模式聚合的榜单，每行可复制一条样本命令。"""
    head = "<tr><th>复制</th><th>最大耗时(ms)</th><th>平均(ms)</th><th>累计(ms)</th><th>次数</th><th>命名空间</th><th>执行计划</th><th>查询模式 / 命令</th></tr>"
    rows = []
    for g in items:
        cmd = repro_command(g.ns, g.command, g.last_ts, g.max_millis, g.plan_summary)
        rows.append(
            "<tr>" + "".join(f"<td>{c}</td>" for c in [
                copy_button(cmd), f'<b class="ms">{fmt_num(g.max_millis)}</b>',
                fmt_num(g.avg_millis), fmt_num(g.total_millis), fmt_num(g.count),
                esc(g.ns), esc(g.plan_summary),
                f'<code title="{esc(g.command)}">{esc(g.key[:180])}</code>',
            ]) + "</tr>"
        )
    return f'<table>{head}{"".join(rows) or "<tr><td colspan=8>暂无数据</td></tr>"}</table>'


def render_page(report: Report, cfg: Config, prefix: str = "") -> str:
    """拼出完整 HTML 页面（无外部依赖）。"""
    total = sum(q.millis for q in report.slowest)
    avg = round(total / len(report.slowest)) if report.slowest else 0
    return f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta http-equiv="refresh" content="{cfg.refresh_seconds}">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>MongoDB 慢查询监控</title><style>
body{{font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;margin:0;background:#f6f8fa;color:#24292f;font-size:13px}}
header{{background:#24292f;color:#fff;padding:14px 24px;display:flex;justify-content:space-between;align-items:center}}
h1{{font-size:18px;margin:0}} h2{{font-size:15px;margin:22px 0 10px}}
main{{padding:16px 24px 40px}} .cards{{display:flex;flex-wrap:wrap;gap:10px;margin-bottom:14px}}
.card{{background:#fff;border:1px solid #d0d7de;border-radius:6px;padding:8px 12px;display:flex;flex-direction:column;min-width:150px}}
.card b{{font-size:11px;color:#57606a;font-weight:600}} .card span{{margin-top:3px;word-break:break-all}}
.filters{{background:#fff;border:1px solid #d0d7de;border-radius:6px;padding:10px 12px;display:flex;flex-wrap:wrap;gap:14px;align-items:center}}
label{{display:flex;gap:6px;align-items:center}} input,select,button{{padding:4px 8px;border:1px solid #d0d7de;border-radius:4px;background:#fff}}
button{{background:#1f883d;color:#fff;border-color:#1f883d;cursor:pointer}} .meta{{margin-left:auto;color:#57606a}}
button.copy{{background:#f6f8fa;color:#0969da;border-color:#d0d7de;font-size:11px;padding:3px 8px;white-space:nowrap}}
button.copy:hover{{background:#eef4fc}} button.copy.ok{{background:#dafbe1;color:#1a7f37;border-color:#4ac26b}}
button.copy.fail{{background:#ffebe9;color:#cf222e;border-color:#ff8182}}
.summary{{margin:12px 0;color:#57606a}} .err{{background:#ffebe9;border:1px solid #ff8182;color:#82071e;padding:8px 12px;border-radius:6px;margin-top:10px}}
table{{width:100%;border-collapse:collapse;background:#fff;border:1px solid #d0d7de;border-radius:6px;overflow:hidden}}
th,td{{text-align:left;padding:7px 9px;border-bottom:1px solid #d8dee4;vertical-align:top}}
th{{background:#f6f8fa;white-space:nowrap}} tr:hover td{{background:#f6f8fa}}
code{{font-size:11px;word-break:break-all;color:#57606a}} .ms{{color:#cf222e}}
</style></head><body>
<header><h1>MongoDB 慢查询监控</h1><span>生成时间 {fmt_ts(report.generated_at)} UTC · 窗口 {report.window_hours or "全部"}h · ≥{report.min_millis}ms{f' · 库 {esc(report.db)}' if report.db else ''}{' · 已排除桌面客户端' if report.exclude_gui else ''}</span></header>
<main>{status_html(report.state, report.errors)}
{filter_html(report.window_hours, report.min_millis, report.top_n, cfg.refresh_seconds, report.db, report.databases, report.exclude_gui, prefix)}
<div class="summary">Top {len(report.slowest)} 条最大耗时 {fmt_num(report.slowest[0].millis) if report.slowest else 0}ms · 平均 {fmt_num(avg)}ms · 当前长操作 {len(report.current_ops)} 条 · 点「复制」可在本地 mongosh 复现</div>
<h2>最慢的查询（单条明细）</h2>{slowest_table(report.slowest)}
<h2>最慢的查询模式（按次数 / 累计耗时聚合）</h2>{groups_table(report.groups)}
<h2>当前运行中的长操作（≥1s）</h2>{slowest_table(report.current_ops)}
</main>{CLIPBOARD_JS}</body></html>"""


class MonitorHandler(BaseHTTPRequestHandler):
    """处理页面、JSON 接口与健康检查。"""

    cfg: Config
    source: MongoSource

    def log_message(self, fmt: str, *args) -> None:
        """精简访问日志。"""
        print(f"[{self.log_date_time_string()}] {self.address_string()} {fmt % args}")

    def _send(self, code: int, body: str, content_type: str) -> None:
        """输出响应。"""
        raw = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def _params(self) -> dict:
        """解析并校验查询参数。"""
        qs = parse_qs(urlsplit(self.path).query)
        def num(name: str, default: float, lo: float, hi: float) -> float:
            try:
                return min(hi, max(lo, float(qs.get(name, [default])[0])))
            except (ValueError, IndexError):
                return default
        return {
            "hours": num("hours", self.cfg.window_hours, 0, 87600),
            "min_millis": int(num("min_millis", self.cfg.min_millis, 0, 600000)),
            "top": int(num("top", self.cfg.top_n, 1, 200)),
            "ops": qs.get("ops", ["1"])[-1] != "0",
            "db": qs.get("db", [""])[0].strip(),
            "exclude_gui": qs.get("exclude_gui", ["1"])[-1] not in ("0", "false", "no"),
        }

    def do_GET(self) -> None:
        """路由：/、/api/slow、/healthz；兼容反向代理挂载在子路径下。"""
        prefix = proxy_prefix(self.headers.get("X-Forwarded-Prefix", ""))
        path = urlsplit(self.path).path
        if prefix:
            if path == prefix:
                path = "/"
            elif path.startswith(prefix + "/"):
                path = path[len(prefix):]
        if path == "/healthz":
            return self._send(200, "ok\n", "text/plain; charset=utf-8")
        if path not in ("/", "/api/slow"):
            return self._send(404, "Not Found\n", "text/plain; charset=utf-8")
        p = self._params()
        report = collect_report(
            self.cfg, self.source,
            hours=p["hours"], min_millis=p["min_millis"],
            top_n=p["top"], with_ops=p["ops"], db=p["db"],
            exclude_gui=p["exclude_gui"],
        )
        if path == "/api/slow":
            return self._send(200, json.dumps(report.to_dict(), ensure_ascii=False, indent=2),
                              "application/json; charset=utf-8")
        self._send(200, render_page(report, self.cfg, prefix), "text/html; charset=utf-8")


def create_server(cfg: Config, source: MongoSource) -> ThreadingHTTPServer:
    """创建 HTTP 服务实例。"""
    handler = type("BoundMonitorHandler", (MonitorHandler,), {"cfg": cfg, "source": source})
    return ThreadingHTTPServer((cfg.host, cfg.port), handler)
