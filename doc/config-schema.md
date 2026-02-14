# 配置 Schema 与默认值规范（V1.1）

更新时间：2026-02-14

## 1. 顶层结构

```json
{
  "_args": {},
  "response_format": {}
}
```

- `_args`：模型调用参数（必填，且需至少包含 `model`）。
- `response_format`：结构化输出约束（可选）。

## 2. 基础字段（`_args`）

- `model`：`string`，必填。
- `apikey`：`string`，可选。
- `url`：`string`，可选。
- `prompt`：`string`，可选。
- `use_system_prompt_content`：`string`，可选。
- `use_prompt_content`：`bool`，默认 `false`；为 `false` 时将忽略 `prompt`，改用内置元数据提示。
- `prefer_free_fallback`：`bool`，默认 `true`；为 `false` 时仅使用 `model` 指定模型，不自动回退到 free 候选。
- `temperature`：`number`，默认 `0.0`。
- `max_tokens`：`number`，可选。
- `use_pdf_mode`：`merge | route`，默认 `merge`。
- `use_pdf_pages`：`list[int|string]`，可选。
- `route_rules`：路由规则列表，`route` 模式下可选。
- `_type`：模型类型标记，可选（如 `dashscope-ocr`）。

## 3. 新增：末层结构化（任务内自包含）

为解决部分 OCR 模型“不能稳定输出 JSON”的问题，新增 `_args.final_llm_structuring`。  
该模式**不依赖额外配置文件**，所有参数都在当前任务配置内声明。

```json
{
  "_args": {
    "model": "deepseek/deepseek-ocr-2",
    "prompt": "请尽可能完整识别图片文本。",
    "final_llm_structuring": {
      "enabled": true,
      "model": "openai/gpt-4o-mini",
      "prompt": "将以下OCR结果结构化为严格JSON，只返回JSON。",
      "on_failure": "fail_task"
    }
  },
  "response_format": {
    "invoice_number": "",
    "invoice_date": "2026-01-01",
    "total_amount": 0.0
  }
}
```

字段定义：
- `enabled`：`bool`，默认 `false`。
- `model`：`string`，末层结构化 LLM 模型名（每个任务可单独配置）。
- `prompt`：`string`，可选；用于末层结构化提示词。
- `on_failure`：`fail_task | fallback_raw`，默认 `fail_task`。

处理逻辑：
1. 先执行 OCR/识别阶段（单模型或 route 多模型）；
2. 收集“本任务全部识别结果”（route 下为各子任务输出）；
3. 把汇总结果交给 `final_llm_structuring.model`；
4. 要求末层输出严格 JSON，并按 `response_format` 做最终校验；
5. 最终 JSON 写入 `result.output`。

## 4. 默认值矩阵（关键项）

- `use_pdf_mode`：`merge`
- `temperature`：`0.0`
- `final_llm_structuring.enabled`：`false`
- `final_llm_structuring.on_failure`：`fail_task`

## 5. 校验规则

- `_args.model` 必填。
- `final_llm_structuring.enabled=true` 时：
  - `final_llm_structuring.model` 必填；
  - 顶层必须提供 `response_format`（用于最终结构化目标）；
  - 最终输出必须满足 `response_format`。
- `route_rules` 中引用的配置必须存在，且不得形成循环依赖。
