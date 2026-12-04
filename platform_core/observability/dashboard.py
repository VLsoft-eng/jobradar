"""Дашборд наблюдаемости (CLI): ``python -m platform_core.observability.dashboard [days]``.

Показывает расход LLM из леджера шлюза и последний прогон агента end-to-end
(какие тулы вызывались, сколько длились, сколько токенов ушло).
"""

from __future__ import annotations

import argparse
import sys

from .spend import format_report, format_trace, spend_report
from .tracing import last_trace


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="JobRadar: расход + последний прогон (H5)")
    parser.add_argument("days", nargs="?", type=float, default=None,
                        help="окно в сутках (по умолчанию — всё время)")
    args = parser.parse_args(argv)

    print("=== Расход LLM (через шлюз) ===")
    print(format_report(spend_report(days=args.days)))
    print("\n=== Последний прогон агента ===")
    print(format_trace(last_trace()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
