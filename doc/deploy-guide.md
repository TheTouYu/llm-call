# 部署指南（Docker + uv）

更新时间：2026-02-13

## 1. 前置条件

- Docker / Docker Compose 可用
- 模型网关可访问（默认：`http://localhost:3000`）
- 已准备 API Key

## 2. 环境变量

1. 复制模板：

```bash
cp .env.example .env
```

2. 修改关键项：
- `APP_MODEL_BASE_URL`
- `APP_TASK_STORE_BACKEND`（建议生产为 `sqlite` 或后续切到 PostgreSQL）
- 可选：
  - `APP_MODEL_API_KEY`（若不配置，则调用方必须在每次请求携带 `X-Api-Key`）
  - 如果使用本地 uv 启动，建议 `APP_MODEL_BASE_URL=http://localhost:3000`。
- 可选安全项：
  - `APP_API_KEY_ENABLED`
  - `APP_API_KEY_VALUE`
  - `APP_CONFIG_ADMIN_KEY`
  - `APP_API_RATE_LIMIT_PER_MINUTE`
  - `APP_MODEL_DOMAIN_WHITELIST`

3. 校验 `.env`：

```bash
./scripts/check_env.sh .env
```

## 3. 本地 uv 启动（非容器）

```bash
./scripts/deploy.sh local-up
```

说明：
- `local-up` 会在检测到 `host.docker.internal` 时自动覆盖为 `http://localhost:3000`（仅当前进程）。

健康检查：

```bash
curl -s http://127.0.0.1:8000/health
```

## 4. Docker Compose 启动

```bash
./scripts/deploy.sh docker-up
```

查看状态：

```bash
docker compose ps
./scripts/deploy.sh docker-logs
```

停止服务：

```bash
./scripts/deploy.sh docker-down
```

## 5. 运行后验证

1. 健康检查：

```bash
./scripts/deploy.sh health
```

2. 服务信息：

```bash
curl -s http://127.0.0.1:8000/info
```

3. 指标：

```bash
curl -s http://127.0.0.1:8000/metrics | head
```

4. 调用任务接口（必须带 `X-Api-Key`）：

```bash
curl -sS -X POST "http://127.0.0.1:8000/api/v1/process" \
  -H "X-Api-Key: <model_api_key>" \
  -F "file=@/absolute/path/to/demo.png" \
  -F "sync=true"
```

## 6. 常见问题

- `401 UNAUTHORIZED`：
  - 检查 `APP_API_KEY_ENABLED` 与请求头 `X-API-Key`
- `403 CONFIG_ADMIN_FORBIDDEN`：
  - 配置写接口需携带 `X-Config-Admin-Key`
- `502 MODEL_CALL_FAILED`：
  - 检查模型网关地址、`X-Api-Key` 是否正确、白名单配置
- `MODEL_CIRCUIT_OPEN`：
  - 上游连续失败触发熔断，等待 reset 时间后重试
