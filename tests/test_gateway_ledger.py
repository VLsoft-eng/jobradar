"""H1: unit-тесты SpendLedger."""

from __future__ import annotations

from platform_core.gateway.ledger import SpendLedger, default_ledger_path


def test_record_and_summary(tmp_path):
    ledger = SpendLedger(tmp_path / "l.sqlite3")
    ledger.record(tier="cheap", model="jobradar-cheap", skill="scoring",
                  prompt_tokens=100, completion_tokens=10, cost_usd=0.01, latency_ms=120)
    ledger.record(tier="smart", model="jobradar-smart", skill="letter",
                  prompt_tokens=200, completion_tokens=400, cost_usd=0.20, latency_ms=900)
    ledger.record(tier="mock", model="jobradar-mock", status="error", error="429", latency_ms=5)

    s = ledger.summary()
    assert s["calls"] == 3
    assert s["prompt_tokens"] == 300
    assert s["completion_tokens"] == 410
    assert s["total_tokens"] == 710
    assert abs(s["cost_usd"] - 0.21) < 1e-9
    assert s["by_tier"]["cheap"]["calls"] == 1
    assert s["by_tier"]["smart"]["total_tokens"] == 600
    assert s["by_skill"]["scoring"]["calls"] == 1
    assert s["by_skill"]["unlabeled"]["calls"] == 1  # вызов без skill


def test_summary_days_filter(tmp_path):
    import time

    ledger = SpendLedger(tmp_path / "l.sqlite3")
    now = time.time()
    ledger.record(tier="cheap", model="m", prompt_tokens=1, ts=now - 10 * 86400)  # 10 дней назад
    ledger.record(tier="cheap", model="m", prompt_tokens=2, ts=now - 86400)       # вчера

    assert ledger.summary(days=7)["prompt_tokens"] == 2
    assert ledger.summary()["prompt_tokens"] == 3


def test_persistence_across_instances(tmp_path):
    path = tmp_path / "l.sqlite3"
    SpendLedger(path).record(tier="cheap", model="m", prompt_tokens=5)
    assert SpendLedger(path).summary()["prompt_tokens"] == 5


def test_default_path_points_to_data_dir():
    path = default_ledger_path()
    assert path.name == "ledger.sqlite3"
    assert path.parent.name == "data"
