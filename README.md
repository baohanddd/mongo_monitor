# mongo_monitor — MongoDB 慢查询只读监控页

一个不改动线上数据的 Python 小项目：用 `mongo_monitor`（`clusterMonitor` 只读角色）采集慢查询，提供简单的 HTTP 页面和 JSON 接口，展示「最近一段时间最慢的查询」。

## 功能

- **数据来源 1：`system.profile`** —— 通过 `mongo_monitor` 自动发现所有含 `system.profile` 的库，按时间窗和耗时阈值读取。
- **数据来源 2：`mongod.log`** —— 当 profiling 关闭时（生产当前 `was: 0`），可选配置 `MONGO_LOG_PATHS` 读取本地 `mongod.log*` 尾部 JSON 慢查询日志，零额外性能开销。
- **当前长操作**：`currentOp` 查看正在运行 ≥1s 的操作。
- **两种视角**：单条最慢明细 + 按查询模式（`queryHash` 或规范化命令）聚合的榜单（次数、最大/平均/累计耗时、执行计划、扫描/返回数）。
- **数据库下拉筛选**：页面提供「数据库」下拉菜单，默认全部，选定后只展示该库的慢查询与当前长操作。
- **排除桌面客户端**：默认勾选「排除桌面客户端(Compass等)」，按 `appName` 过滤 MongoDB Compass、Studio 3T、Robo 3T、NoSQLBooster、DBeaver、TablePlus 的记录；取消勾选即可查看全部。
- **每行一键复制**：单条明细、聚合模式与当前长操作表格每行都有「复制」按钮，复制内容为带上下文注释的 `db.getSiblingDB("<库>").runCommand({...})`，可直接贴到本地 `mongosh` / Compass Shell 复现慢查询，便于定位对应业务代码。
- **严格只读**：只用 `find` / `currentOp` / `profile -1` / `connectionStatus`，不含 `killOp`、`setProfilingLevel`、索引或数据写操作。

## 本地开发

```bash
cd mongo_monitor
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp .env.example .env   # 按实际环境填写 MONGO_HOST / MONGO_PASSWORD 等连接信息
.venv/bin/python main.py
# 浏览器打开 http://127.0.0.1:8080/
```

终端快速检查（不启 HTTP）：

```bash
.venv/bin/python main.py --check
.venv/bin/python main.py --check --hours 0 --min-millis 100 --json
```

页面参数：`?hours=24&db=your_db&min_millis=100&top=20&ops=1&exclude_gui=1`（`hours=0` 表示全部历史，`db` 留空表示全部数据库，下拉选项来自自动发现的 profile 库与日志/当前操作中的库，`exclude_gui=0` 表示包含 Compass 等桌面客户端）；JSON 接口：`/api/slow?...`；健康检查：`/healthz`。终端 `--check` 加 `--include-gui` 可包含桌面客户端记录。

## 文件结构

| 文件 | 职责 |
|---|---|
| `config.py` | 环境变量 / `.env` 配置与连接串拼装 |
| `models.py` | `SlowQuery`、`QueryGroup`、`ServerState`、`Report` 数据结构 |
| `mongodb_source.py` | `mongo_monitor` 的只读采集（profile / currentOp / 状态） |
| `log_source.py` | 本地 `mongod.log` 慢查询 JSON 行解析（只读尾部） |
| `analyzer.py` | 排序、查询模式聚合、报告汇总 |
| `web.py` | 标准库 `http.server` 页面与 JSON 接口 |
| `main.py` | 启动入口与 `--check` 命令 |
| `Dockerfile` | Python 3.11-slim 镜像，非 root 运行 |
| `.dockerignore` | 排除 `.env`、虚拟环境等，避免敏感信息打入镜像 |

## Docker 部署（Python 3.11）

```bash
cd mongo_monitor
docker build -t mongo-monitor .
docker run -d --name mongo-monitor --restart unless-stopped \
  -p 127.0.0.1:8080:8080 \
  -e MONGO_HOST=127.0.0.1 -e MONGO_PORT=27017 \
  -e MONGO_USER=你的只读监控用户名 -e MONGO_PASSWORD=你的密码 \
  -e WINDOW_HOURS=24 -e MIN_MILLIS=100 \
  mongo-monitor
```

若需要读取 `mongod.log` 慢查询（profiling 关闭时推荐），把日志目录只读挂载进容器并指定路径：

```bash
docker run -d --name mongo-monitor --restart unless-stopped \
  -p 127.0.0.1:8080:8080 \
  -v /var/log/mongodb:/var/log/mongodb:ro \
  -e MONGO_LOG_PATHS='/var/log/mongodb/mongod.log*' \
  -e MONGO_URI='mongodb://用户名:密码@127.0.0.1:27017/admin?authSource=admin' \
  mongo-monitor
```

镜像默认 `HTTP_HOST=0.0.0.0`（容器内需对外监听），发布到宿主机时建议绑定 `127.0.0.1` 并配合 SSH 隧道或 nginx 认证；`.env` 已被 `.dockerignore` 排除，不会打进镜像。

## 生产部署建议

1. **账号**：使用具备 `clusterMonitor` 角色的只读监控账号即可；账号与密码只放在本地 `.env`（已在 `.gitignore` 中），不写入仓库或镜像。
2. **连接方式**：按实际网络环境配置 `MONGO_HOST` / `MONGO_PORT`；若监控程序与副本集不在同一内网，请自行建立隧道连接本地端口，并设置 `MONGO_DIRECT_CONNECTION=true`，避免驱动直连内网成员地址。
3. **日志来源（推荐）**：把程序部署在任一 DB 节点或能读日志的机器上，设置
   `MONGO_LOG_PATHS=/var/log/mongodb/mongod.log*`，即可在 profiling 关闭时持续看到慢查询；
   只读取每个文件末尾 `MONGO_LOG_TAIL_BYTES`（默认 8MB），不会扫历史大文件。
4. **安全**：默认只监听 `127.0.0.1`，需要远程查看时请用 SSH 隧道或 nginx + 认证，不要把服务直接暴露公网；密码只放 `.env`（已在 `.gitignore` 中）。
5. **systemd 示例**（`/etc/systemd/system/mongo-monitor.service`）：
   ```ini
   [Unit]
   Description=Mongo slow query monitor
   After=network-online.target
   [Service]
   WorkingDirectory=/opt/mongo_monitor
   ExecStart=/opt/mongo_monitor/.venv/bin/python main.py
   Restart=always
   User=monitor
   [Install]
   WantedBy=multi-user.target
   ```
6. 若仅靠 `system.profile`，需管理员临时开启 profiling（`db.setProfilingLevel(1, 100)`）；`clusterMonitor` 本身不能开启 profiling，长期开启会有额外写入开销。
