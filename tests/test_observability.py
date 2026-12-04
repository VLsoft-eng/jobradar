"""H5: трейсер, TracedRunner и дашборд — прогон виден end-to-end с токенами."""

from __future__ import annotations

from platform_core.gateway.ledger import SpendLedger
from platform_core.observability.spend import format_report, format_trace, spend_report
from platform_core.observability.tracing import (Tracer, TracedRunner, last_trace,
                                                 read_events, trace_run)


def test_trace_run_start_end_and_outcome(tmp_path):
    tracer = Tracer(tmp_path / "trace.jsonl")
    with trace_run(tracer, "demo-scan") as run:
        run["usage"] = {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}
        tracer.event(run["trace_id"], "custom.mark")

    events = read_events(tmp_path / "trace.jsonl")
    assert events[0]["name"] == "trace.start:demo-scan"
    assert events[-1]["name"] == "trace.end:demo-scan"
    assert events[-1]["duration_ms"] >= 0
    assert events[-1]["attrs"]["usage"]["total_tokens"] == 15  # итог прогона в событии
    assert all(e["trace_id"] == run["trace_id"] for e in events)


def test_trace_error_point_on_exception(tmp_path):
    tracer = Tracer(tmp_path / "t.jsonl")
    try:
        with trace_run(tracer, "broken"):
            raise ValueError("boom")
    except ValueError:
        pass
    events = read_events(tmp_path / "t.jsonl")
    assert events[-1]["name"] == "trace.error:broken"
    assert events[-1]["status"] == "error"
    assert "boom" in events[-1]["attrs"]["error"]


class FakeRunner:
    """Скриптовый inner-runner для TracedRunner (события контракта v1.2)."""

    def __init__(self, events, exc: Exception | None = None) -> None:
        self._events = events
        self._exc = exc

    def run(self, session_id: str, user_input: str):
        yield from self._events
        if self._exc is not None:
            raise self._exc


def _tool_events() -> list[dict]:
    return [
        {"type": "tool_call_started", "call_id": "c1", "name": "read_file",
         "arguments": '{"path": "note.txt"}'},
        {"type": "tool_call_finished", "call_id": "c1", "name": "read_file",
         "result_preview": "текст", "ok": True},
        {"type": "text_delta", "text": "готово"},
        {"type": "run_finished", "usage": {"prompt_tokens": 10, "completion_tokens": 5,
                                           "total_tokens": 15}, "iterations": 2},
    ]


def test_traced_runner_records_tools_usage_and_duration(tmp_path):
    path = tmp_path / "trace.jsonl"
    runner = TracedRunner(FakeRunner(_tool_events()), Tracer(path), channel="local")
    out_events = list(runner.run("s1", "прочитай файл"))
    assert [e["type"] for e in out_events] == [e["type"] for e in _tool_events()]  # проксирует всё

    trace = last_trace(path)
    names = [e["name"] for e in trace]
    assert names[0] == "trace.start:agent.run"
    started = [e for e in trace if e["name"] == "tool:read_file" and e["status"] == "running"]
    finished = [e for e in trace if e["name"] == "tool:read_file" and e["status"] == "ok"]
    assert started and finished  # старт и итог тула — отдельные события
    assert finished[0]["duration_ms"] >= 0
    assert finished[0]["attrs"]["result"] == "текст"
    end = trace[-1]
    assert end["name"] == "trace.end:agent.run"
    assert end["attrs"]["usage"]["total_tokens"] == 15
    assert end["attrs"]["iterations"] == 2


def test_traced_runner_error_recorded_and_reraised(tmp_path):
    path = tmp_path / "trace.jsonl"
    runner = TracedRunner(FakeRunner([], exc=RuntimeError("шлюз упал")), Tracer(path))
    try:
        list(runner.run("s1", "x"))
        raised = False
    except RuntimeError:
        raised = True
    assert raised
    trace = last_trace(path)
    assert trace[-1]["status"] == "error"
    assert "шлюз упал" in trace[-1]["attrs"]["error"]


def test_last_trace_returns_only_last_run(tmp_path):
    path = tmp_path / "trace.jsonl"
    list(TracedRunner(FakeRunner(_tool_events()), Tracer(path)).run("s1", "раз"))
    list(TracedRunner(FakeRunner([]), Tracer(path)).run("s1", "два"))
    trace = last_trace(path)
    starts = [e for e in trace if e["name"] == "trace.start:agent.run"]
    assert len(starts) == 1  # события только последнего прогона


def test_dashboard_report_and_trace_view(tmp_path):
    ledger = SpendLedger(tmp_path / "l.sqlite3")
    ledger.record(tier="cheap", model="m", skill="job-radar",
                  prompt_tokens=100, completion_tokens=20, cost_usd=0.01, latency_ms=300)
    report = spend_report(ledger)
    text = format_report(report)
    assert "120" in text and "job-radar" in text

    path = tmp_path / "t.jsonl"
    list(TracedRunner(FakeRunner(_tool_events()), Tracer(path)).run("s1", "x"))
    view = format_trace(last_trace(path))
    assert "trace.start:agent.run" in view
    assert "токены: 10+5 = 15" in view
    assert format_trace([])  # пустая трасса — человекочитаемое сообщение
