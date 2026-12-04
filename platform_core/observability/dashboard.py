"""Дашборд наблюдаемости (CLI): `python -m platform_core.observability.dashboard [days]`."""

from __future__ import annotations

import argparse
import sys

from .spend import format_report, spend_report, trace_tail
from platform_core.observability.tracing import default_log_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="JobRadar: расход + хвост трейса (H5)")
    parser.add_argument("days", nargs="?", type=float, default=None,
                        help="окно в сутках (по умолчанию — всё время)")
    parser.add_argument("--tail", type=int, default=5, help="последние события трейса")
    args = parser.parse_args(argv)

    print("=== Расход LLM (через шлюз) ===")
    print(format_report(spend_report(days=args.days)))
    events = trace_tail(default_log_path(), last=args.tail)
    if events:
        print(f"\n=== Трейс ({len(events)} последних событий) ===")
        for event in events:
            duration = f" {event['duration_ms']}ms" if event.get("duration_ms") is not None else ""
            usage = event["attrs"].get("usage") or ""
            print(f"  {event['name']} [{event['status']}]{duration}"
                  f" trace={str(event.get('trace_id'))[:8]}"
                  + (f" usage={usage}" if usage else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
