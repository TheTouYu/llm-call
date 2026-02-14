from __future__ import annotations

from prometheus_client import Counter, Histogram, generate_latest
from prometheus_client.registry import CollectorRegistry


registry = CollectorRegistry()

task_total = Counter(
    "llm_call_task_total",
    "Total number of processed tasks by final status",
    labelnames=("status",),
    registry=registry,
)

task_cost_ms = Histogram(
    "llm_call_task_cost_ms",
    "Task processing duration in milliseconds",
    buckets=(50, 100, 200, 500, 1000, 2000, 5000, 10000),
    registry=registry,
)

pdf_pages_total = Counter(
    "llm_call_pdf_pages_total",
    "Total number of PDF pages rendered for model processing",
    registry=registry,
)


def record_task_result(status: str, cost_ms: int) -> None:
    task_total.labels(status=status).inc()
    task_cost_ms.observe(max(cost_ms, 0))


def add_pdf_pages(count: int) -> None:
    if count > 0:
        pdf_pages_total.inc(count)


def export_metrics() -> bytes:
    return generate_latest(registry)
