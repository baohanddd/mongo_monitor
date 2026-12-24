"""配置加载：敏感信息只来自环境变量或本地 .env，不写入代码。"""

import os
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote_plus

BASE_DIR = Path(__file__).resolve().parent


@dataclass(frozen=True)
class Config:
    """项目运行配置。"""

    host: str = "127.0.0.1"
    port: int = 8080
    mongo_uri: str = ""
    mongo_host: str = "127.0.0.1"
    mongo_port: int = 27017
    mongo_user: str = "mongo_monitor"
    mongo_password: str = ""
    auth_db: str = "admin"
    direct_connection: bool = True
    tls: bool = False
    tls_ca_file: str = ""
    dbs: tuple[str, ...] = ()
    log_paths: tuple[str, ...] = ()
    log_tail_bytes: int = 8 * 1024 * 1024
    window_hours: float = 24.0
    min_millis: int = 100
    top_n: int = 20
    max_scan: int = 2000
    refresh_seconds: int = 60


def load_dotenv(path: Path | None = None) -> None:
    """读取项目根目录下的 .env（已存在的环境变量优先）。"""
    env_file = path or BASE_DIR / ".env"
    if not env_file.exists():
        return
    for raw in env_file.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip("\"'"))


def _env_list(name: str) -> tuple[str, ...]:
    """把逗号分隔的环境变量解析成元组。"""
    return tuple(x.strip() for x in os.environ.get(name, "").split(",") if x.strip())


def _env_bool(name: str, default: bool) -> bool:
    """解析布尔型环境变量。"""
    return os.environ.get(name, str(default)).lower() in ("1", "true", "yes")


def load_config() -> Config:
    """从环境变量构建配置对象。"""
    load_dotenv()
    return Config(
        host=os.environ.get("HTTP_HOST", "127.0.0.1"),
        port=int(os.environ.get("HTTP_PORT", "8080")),
        mongo_uri=os.environ.get("MONGO_URI", ""),
        mongo_host=os.environ.get("MONGO_HOST", "127.0.0.1"),
        mongo_port=int(os.environ.get("MONGO_PORT", "27017")),
        mongo_user=os.environ.get("MONGO_USER", "mongo_monitor"),
        mongo_password=os.environ.get("MONGO_PASSWORD", ""),
        auth_db=os.environ.get("MONGO_AUTH_DB", "admin"),
        direct_connection=_env_bool("MONGO_DIRECT_CONNECTION", True),
        tls=_env_bool("MONGO_TLS", False),
        tls_ca_file=os.environ.get("MONGO_TLS_CA_FILE", ""),
        dbs=_env_list("MONGO_DBS"),
        log_paths=_env_list("MONGO_LOG_PATHS"),
        log_tail_bytes=int(os.environ.get("MONGO_LOG_TAIL_BYTES", 8 * 1024 * 1024)),
        window_hours=float(os.environ.get("WINDOW_HOURS", "24")),
        min_millis=int(os.environ.get("MIN_MILLIS", "100")),
        top_n=int(os.environ.get("TOP_N", "20")),
        max_scan=int(os.environ.get("MAX_SCAN", "2000")),
        refresh_seconds=int(os.environ.get("REFRESH_SECONDS", "60")),
    )


def build_uri(cfg: Config) -> str:
    """按配置拼出 MongoDB 连接串；显式 MONGO_URI 优先。"""
    if cfg.mongo_uri:
        return cfg.mongo_uri
    user = quote_plus(cfg.mongo_user)
    pwd = quote_plus(cfg.mongo_password)
    auth = f"{user}:{pwd}@" if cfg.mongo_user else ""
    options = [f"authSource={cfg.auth_db}", f"directConnection={str(cfg.direct_connection).lower()}"]
    if cfg.tls:
        options.append("tls=true")
    if cfg.tls_ca_file:
        options.append(f"tlsCAFile={quote_plus(cfg.tls_ca_file)}")
    return f"mongodb://{auth}{cfg.mongo_host}:{cfg.mongo_port}/?{'&'.join(options)}"
