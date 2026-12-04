"""H5: наблюдаемость — структурные логи (JSONL), трассировка прогонов, дашборд расхода.

DoD: прогон ядра виден end-to-end с расходом токенов. ``TracedRunner`` оборачивает
любой AgentRunner и пишет трассу каждого прогона (тулы + usage); расход по вызовам
LLM пишет леджер шлюза (H1). Дашборд: ``python -m platform_core.observability.dashboard``.
Данные локальные (PRD §6); формат записей совместим по смыслу с OTel — экспорт в
Langfuse/Phoenix добавляется подписчиком на тот же JSONL.
"""

from .spend import format_report, format_trace, spend_report
from .tracing import Tracer, TracedRunner, default_tracer, last_trace, trace_run

__all__ = [
    "Tracer",
    "TracedRunner",
    "default_tracer",
    "last_trace",
    "trace_run",
    "spend_report",
    "format_report",
    "format_trace",
]
