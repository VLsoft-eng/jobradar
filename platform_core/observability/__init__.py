"""H5: наблюдаемость — структурные логи (JSONL), трассировка прогонов, дашборд расхода.

DoD: прогон ядра виден end-to-end с расходом токенов. Самописный JSONL-трейсер
(данные локально, PRD §6); экспорт в Langfuse/Phoenix — точка расширения
(callback-формат совместим: spans с trace_id/parent/usage).
"""

from .tracing import Tracer, trace_run, current_trace_id
from .spend import spend_report, format_report
