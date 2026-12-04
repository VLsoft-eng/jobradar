"""H5: трейсер + дашборд расхода — прогон виден end-to-end с токенами."""

from __future__ import annotations

import json

from platform_core.gateway.ledger import SpendLedger
from platform_core.observability.spend import format_report, spend_report, trace_tail
from platform_core.observability.tracing import Tracer, trace_run


def test_span_lifecycle_written_and_nested(tmp_path):
    tracer = Tracer(tmp_path / "trace.jsonl")
    with trace_run(tracer, "demo-scan") as run:
        with tracer.span(run["trace_id"], "llm.chat", attrs={"tier": "cheap"}) as span:
            span["attrs"]["usage"] = {"total_tokens": 42}
        with tracer.span(run["trace_id"], "tool.echo"):
            pass

    events = [json.loads(line) for line in
              (tmp_path / "trace.jsonl").read_text(encoding="utf-8").splitlines()]
    names = [e["name"] for e in events]
    assert names[0] == "trace.start:demo-scan" and names[-1] == "trace.end:demo-scan"
    spans = [e for e in events if e["name"].startswith(("llm.", "tool."))]
    assert [s["status"] for s in spans] == ["running", "ok", "running", "ok"]
    assert spans[1]["duration_ms"] >= 0
    assert spans[1]["attrs"]["usage"]["total_tokens"] == 42  # расход виден в итоговой строке спана
    assert all(e["trace_id"] == run["trace_id"] for e in events)  # end-to-end одна трасса


def test_error_span_records_failure(tmp_path):
    tracer = Tracer(tmp_path / "t.jsonl")
    try:
        with tracer.span("tr1", "llm.chat"):
            raise ValueError("boom")
    except ValueError:
        pass
    events = [json.loads(line) for line in
              (tmp_path / "t.jsonl").read_text(encoding="utf-8").splitlines()]
    last = events[-1]
    assert last["status"] == "error" and "boom" in last["attrs"]["error"]


def test_dashboard_report_from_ledger(tmp_path, capsys):
    ledger = SpendLedger(tmp_path / "l.sqlite3")
    ledger.record(tier="cheap", model="m", skill="job-radar",
                  prompt_tokens=100, completion_tokens=20, cost_usd=0.01, latency_ms=300)
    ledger.record(tier="embed", model="e", skill="memory",
                  prompt_tokens=10, completion_tokens=0, cost_usd=0.0, latency_ms=50)

    report = spend_report(ledger)
    text = format_report(report)
    assert "120" in text                       # total tokens
    assert "job-radar" in text and "memory" in text
    assert "вызовов" in text

    # trace_tail читает JSONL дашбордом (end-to-end: trace + расход в одном окне)
    tracer = Tracer(tmp_path / "t.jsonl")
    with trace_run(tracer, "run") as run:
        tracer.event(run["trace_id"], "llm.chat", attrs={"usage": {"total_tokens": 120}})
    tail = trace_tail(tmp_path / "t.jsonl", last=3)
    ok_events = [e for e in tail if e["name"] == "llm.chat" and e["status"] == "ok"]
    assert ok_events and ok_events[-1]["attrs"]["usage"]["total_tokens"] == 120
