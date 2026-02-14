# API 契约（V1）

更新时间：2026-02-13  
服务版本：`0.1.0`

## 通用约定

- Base URL：`http://{host}:8000`
- 所有 `/api/v1/*` 接口返回 JSON。
- 成功响应：
  - 200（同步成功、查询成功）
  - 200（异步受理，`status=processing`）
- 错误响应格式：

```json
{
  "detail": {
    "error_code": "XXX",
    "error_message": "..."
  }
}
```

- 追踪头：
  - 请求可传：`X-Trace-Id`（可选）
  - 响应返回：`X-Trace-Id`

## 鉴权与限流

- 全局 API Key（可选）：
  - 开启条件：`APP_API_KEY_ENABLED=true`
  - Header：`X-API-Key: <value>`
  - 失败返回：`401 UNAUTHORIZED`
- 配置管理写操作管理密钥（可选）：
  - 开启条件：`APP_CONFIG_ADMIN_KEY` 非空
  - 生效接口：`PUT /api/v1/configs/{config_name}`、`DELETE /api/v1/configs/{config_name}`
  - Header：`X-Config-Admin-Key: <value>`
  - 失败返回：`403 CONFIG_ADMIN_FORBIDDEN`
- 速率限制（可选）：
  - 配置：`APP_API_RATE_LIMIT_PER_MINUTE`
  - 命中返回：`429 RATE_LIMITED`

## 系统接口

### `GET /health`
- 响应：`200`
- 字段：`status/service/version/timestamp`

### `GET /info`
- 响应：`200`
- 字段：`service/version/environment/api_version/supported_endpoints/loaded_configs/config_last_error/timestamp`

### `GET /metrics`
- 响应：`200`
- 类型：`text/plain`

## 任务接口

### `POST /api/v1/process`
- Content-Type：`multipart/form-data`
- 必须 Header：
  - `X-Api-Key: <model_api_key>`（用于本次请求转发到上游模型）
- 表单字段：
  - `file`（必填）
  - `config_name`（可选）
  - `sync`（可选，默认 `true`）
- 同步成功（`sync=true`）：
  - 响应：`ProcessSuccessResponse`
  - 关键字段：`task_id/status/result/raw_output/usage/subtask_details/cost_ms`
- 异步受理（`sync=false`）：
  - 响应：`ProcessAsyncAcceptedResponse`
  - 关键字段：`task_id/status/message`
- 错误码：
  - `INVALID_FILE_TYPE`（400）
  - `EMPTY_FILE`（400）
  - `FILE_TOO_LARGE`（400）
  - `CONFIG_NOT_FOUND`（400）
  - `MISSING_MODEL_API_KEY`（400）
  - `MODEL_CIRCUIT_OPEN`（503）
  - `MODEL_CALL_FAILED`（502）

#### 两段式结构化（新增配置场景）

当配置启用“末层结构化”时，处理链路变为：
1. 第一阶段模型（可单模型或 route 多模型）先做识别提取。
2. 服务自动汇总本任务全部识别结果。
3. 第二阶段使用**当前任务内配置的最终 LLM 模型**做 JSON 结构化。
4. 按 `response_format` 对最终输出做必填字段与类型校验。

返回约定：
- `result.output`：最终结构化 JSON（来自第二阶段）。
- `result.output_text`：第一阶段主输出（便于排障）。
- `subtask_details`：包含识别阶段与末层结构化阶段调用详情（建议包含 `stage=extract/final_structure`）。
- `raw_output`：可包含两段原始响应（建议按 `extract/structure` 分段存储）。

### `GET /api/v1/tasks/{task_id}`
- 响应：`TaskQueryResponse`
- 状态：`pending | processing | success | failed`
- 错误码：
  - `TASK_NOT_FOUND`（404）

### `GET /api/v1/models?prefer_multimodal={bool}`
- 必须 Header：
  - `X-Api-Key: <model_api_key>`
- 响应字段：
  - `base_url`
  - `selected_free_model`
  - `models`
- 错误码：
  - `MISSING_MODEL_API_KEY`（400）
  - `MODEL_LIST_FAILED`（502）

## 配置管理接口

### `GET /api/v1/configs`
- 响应字段：
  - `loaded_count`
  - `configs`

### `GET /api/v1/configs/{config_name}`
- 响应字段：
  - `name`
  - `config`
- 错误码：
  - `CONFIG_NOT_FOUND`（404）

### `PUT /api/v1/configs/{config_name}`
- 请求体：配置 JSON（顶层需满足 `ModelConfig`）
- 响应字段：
  - `name`
  - `message`
  - `config`
- 错误码：
  - `INVALID_CONFIG`（400）
  - `CONFIG_ADMIN_FORBIDDEN`（403，可选开启）

说明：
- 支持普通单模型配置，也支持“两段式结构化”配置（见 `doc/config-schema.md`）。
- 两段式结构化为“任务内自包含配置”，不要求额外创建结构化子配置。

### `DELETE /api/v1/configs/{config_name}`
- 响应字段：
  - `name`
  - `message`
- 错误码：
  - `CONFIG_NOT_FOUND`（404）
  - `INVALID_CONFIG`（400，删除会破坏 route 引用时）
  - `CONFIG_ADMIN_FORBIDDEN`（403，可选开启）

## 错误码总表

- `UNAUTHORIZED`
- `RATE_LIMITED`
- `CONFIG_ADMIN_FORBIDDEN`
- `INVALID_FILE_TYPE`
- `EMPTY_FILE`
- `FILE_TOO_LARGE`
- `CONFIG_NOT_FOUND`
- `TASK_NOT_FOUND`
- `MODEL_CIRCUIT_OPEN`
- `MODEL_CALL_FAILED`
- `MODEL_LIST_FAILED`
- `MISSING_MODEL_API_KEY`
- `INVALID_CONFIG`
