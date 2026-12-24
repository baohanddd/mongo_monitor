# 只读 MongoDB 慢查询监控页（Python 3.11）
FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    HTTP_HOST=0.0.0.0 \
    HTTP_PORT=8080

WORKDIR /app

# 仅安装运行依赖
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# 以非 root 用户运行
RUN groupadd --system app && useradd --system --gid app app
COPY --chown=app:app . .
USER app

EXPOSE 8080
CMD ["python", "main.py"]
