"""L3 budget guard, Round 15: spend ledger, pricing and the guarded call (infrastructure/llm_budget.py).

MOCK PROVIDERS ONLY: every "provider" here is a local function. No network, no real LLM, no money.
"""
from __future__ import annotations

import sys
import threading
import time
from datetime import date
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from infrastructure import request_deadline  # noqa: E402
from infrastructure.llm_budget import (  # noqa: E402
    LlmBudgetPolicy, LlmRefused, ModelPrice, ProviderError, ProviderFailure, ProviderResult, SpendLedger,
    priced_policy, run_guarded_call, worst_case_cost,
)

P = LlmBudgetPolicy()
PROMPT = 1000
WORST = worst_case_cost(P, PROMPT)


class MockProvider:
    """Scripted outcomes, one per call: a ProviderResult, a ProviderError, or a callable(cancel) -> result."""

    def __init__(self, *script):
        self.script, self.calls, self.lock = list(script), [], threading.Lock()

    def __call__(self, *, prompt_tokens, timeout_seconds, max_output_tokens, cancel):
        with self.lock:
            self.calls.append({"prompt_tokens": prompt_tokens, "timeout": timeout_seconds, "cap": max_output_tokens})
            step = self.script.pop(0) if len(self.script) > 1 else self.script[0]
        if callable(step) and not isinstance(step, ProviderResult):
            step = step(cancel)
        if isinstance(step, BaseException):
            raise step
        return step


def ok(output_tokens=200, input_tokens=PROMPT):
    return ProviderResult("TEST FIXTURE answer", input_tokens, output_tokens)


def run(provider, *, seconds=20.0, ledger=None, policy=P, cancel=None):
    ledger = ledger or SpendLedger(policy)
    with request_deadline.bound(time.monotonic() + seconds):
        return run_guarded_call(policy, ledger, provider, prompt_tokens=PROMPT, cancel=cancel), ledger


def cost(i, o):
    return i * P.input_price_micro_usd_per_token + o * P.output_price_micro_usd_per_token


# ================================================================== happy path + aggregate cost

def test_a_call_settles_to_the_reported_usage_and_closes_its_reservation():
    outcome, ledger = run(MockProvider(ok(200)))
    assert (outcome.status, outcome.code, outcome.attempts) == ("ok", None, 1)
    assert outcome.charged_micro_usd == cost(PROMPT, 200) < WORST
    assert ledger.spent() == (cost(PROMPT, 200),) * 2 and ledger.open_reservations() == 0


def test_aggregate_cost_over_many_calls_is_the_sum_of_actual_usage_and_stops_at_the_ceiling():
    policy = LlmBudgetPolicy(daily_ceiling_micro_usd=10 * WORST, monthly_ceiling_micro_usd=10 * WORST)
    ledger = SpendLedger(policy)
    outcomes = [run(MockProvider(ok(P.max_output_tokens)), ledger=ledger, policy=policy)[0] for _ in range(12)]
    assert [o.status for o in outcomes] == ["ok"] * 10 + ["refused"] * 2
    assert {o.code for o in outcomes[10:]} == {"llm_budget_exhausted"}
    assert ledger.spent()[0] == 10 * WORST == sum(o.charged_micro_usd for o in outcomes)


def test_the_monthly_ceiling_binds_across_days():
    policy = LlmBudgetPolicy(daily_ceiling_micro_usd=2 * WORST, monthly_ceiling_micro_usd=3 * WORST)
    today = {"d": date(2026, 11, 28)}
    ledger = SpendLedger(policy, today=lambda: today["d"])
    full = MockProvider(ok(P.max_output_tokens))
    assert [run(full, ledger=ledger, policy=policy)[0].status for _ in range(3)] == ["ok", "ok", "refused"]
    today["d"] = date(2026, 11, 29)                                  # new day: one call left this month
    assert [run(full, ledger=ledger, policy=policy)[0].code for _ in range(2)] == [None, "llm_budget_exhausted"]
    today["d"] = date(2026, 12, 1)                                   # new month
    assert run(full, ledger=ledger, policy=policy)[0].status == "ok"


def test_a_provider_that_ignores_the_output_cap_is_billed_truthfully_and_its_answer_is_dropped():
    outcome, ledger = run(MockProvider(ok(P.max_output_tokens + 50)))
    assert (outcome.status, outcome.code) == ("failed", "generation_unavailable")
    assert outcome.charged_micro_usd == cost(PROMPT, P.max_output_tokens + 50) > WORST
    assert ledger.overruns == 1 and ledger.open_reservations() == 0


# ================================================================== concurrency

def test_concurrent_requests_cannot_overshoot_the_ceiling_together():
    """A check against spent-so-far alone lets N parallel calls all pass; the atomic reservation does not."""
    allowed = 5
    policy = LlmBudgetPolicy(daily_ceiling_micro_usd=allowed * WORST, monthly_ceiling_micro_usd=allowed * WORST)
    ledger = SpendLedger(policy)
    gate = threading.Barrier(20)

    def slow(cancel):
        time.sleep(0.05)                                             # every call is in flight at once
        return ok(P.max_output_tokens)

    provider = MockProvider(slow)
    outcomes = []

    def worker():
        gate.wait()
        outcomes.append(run(provider, ledger=ledger, policy=policy)[0])

    threads = [threading.Thread(target=worker) for _ in range(20)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(10)
    assert len(outcomes) == 20 and len(provider.calls) == allowed
    assert sorted(o.status for o in outcomes) == ["ok"] * allowed + ["refused"] * (20 - allowed)
    assert ledger.spent()[0] == allowed * WORST <= policy.daily_ceiling_micro_usd
    assert ledger.open_reservations() == 0


def test_a_settled_cheap_call_returns_its_headroom_to_waiting_requests():
    policy = LlmBudgetPolicy(daily_ceiling_micro_usd=WORST + cost(PROMPT, 10), monthly_ceiling_micro_usd=10 * WORST)
    ledger = SpendLedger(policy)
    assert run(MockProvider(ok(10)), ledger=ledger, policy=policy)[0].status == "ok"
    assert run(MockProvider(ok(10)), ledger=ledger, policy=policy)[0].status == "ok"   # fits: worst case reserved
    assert run(MockProvider(ok(10)), ledger=ledger, policy=policy)[0].code == "llm_budget_exhausted"


# ================================================================== cancellation

def test_a_request_cancelled_before_the_call_never_reaches_the_provider():
    cancel = threading.Event()
    cancel.set()
    provider = MockProvider(ok())
    outcome, ledger = run(provider, cancel=cancel)
    assert (outcome.status, outcome.code, outcome.attempts, provider.calls) == ("cancelled", "request_cancelled", 0, [])
    assert ledger.spent() == (0, 0)


def test_a_cancellation_during_the_call_charges_the_worst_case_and_does_not_retry():
    cancel = threading.Event()

    def client_gone(c):
        c.set()
        raise ProviderError(ProviderFailure.CONNECT_ERROR, sent=True)

    provider = MockProvider(client_gone)
    outcome, ledger = run(provider, cancel=cancel)
    assert (outcome.status, outcome.attempts, outcome.charged_micro_usd) == ("cancelled", 1, WORST)
    assert ledger.spent()[0] == WORST and ledger.open_reservations() == 0


def test_an_answer_that_arrives_after_cancellation_is_billed_and_discarded():
    cancel = threading.Event()

    def late(c):
        c.set()
        return ok(100)

    outcome, ledger = run(MockProvider(late), cancel=cancel)
    assert (outcome.status, outcome.result, outcome.charged_micro_usd) == ("cancelled", None, cost(PROMPT, 100))


# ================================================================== timeout

def test_a_provider_timeout_is_charged_as_unknown_usage_and_never_retried():
    provider = MockProvider(ProviderError(ProviderFailure.TIMEOUT, sent=True), ok())
    outcome, ledger = run(provider)
    assert (outcome.status, outcome.code, outcome.attempts) == ("failed", "question_timeout", 1)
    assert ledger.spent()[0] == WORST and len(provider.calls) == 1


def test_the_call_timeout_keeps_the_verification_reserve():
    provider = MockProvider(ok())
    run(provider, seconds=10)
    assert provider.calls[0]["timeout"] == pytest.approx(10 - P.reserve_seconds, abs=0.1)
    assert provider.calls[0]["cap"] == P.max_output_tokens


def test_an_answer_that_eats_the_verification_reserve_is_discarded_as_a_timeout():
    def slow(c):
        time.sleep(0.4)
        return ok(100)

    policy = LlmBudgetPolicy(reserve_seconds=3.0, min_call_seconds=0.1)
    outcome, ledger = run(MockProvider(slow), seconds=3.3, policy=policy)
    assert (outcome.status, outcome.code, outcome.result) == ("failed", "question_timeout", None)
    assert ledger.spent()[0] == outcome.charged_micro_usd > 0           # billed, so recorded


def test_too_little_time_is_refused_without_a_reservation():
    provider = MockProvider(ok())
    outcome, ledger = run(provider, seconds=P.reserve_seconds + P.min_call_seconds - 0.5)
    assert (outcome.status, outcome.code, provider.calls) == ("refused", "question_timeout", [])
    assert ledger.open_reservations() == 0 and ledger.spent() == (0, 0)


# ================================================================== retry budget

def test_a_connection_error_before_sending_is_released_and_retried_once():
    provider = MockProvider(ProviderError(ProviderFailure.CONNECT_ERROR, sent=False), ok(100))
    outcome, ledger = run(provider)
    assert (outcome.status, outcome.attempts) == ("ok", 2)
    assert outcome.charged_micro_usd == ledger.spent()[0] == cost(PROMPT, 100)    # the failed attempt cost nothing


def test_the_retry_budget_is_one_per_request():
    provider = MockProvider(ProviderError(ProviderFailure.CONNECT_ERROR, sent=False))
    outcome, ledger = run(provider)
    assert (outcome.status, outcome.code, outcome.attempts) == ("failed", "generation_unavailable", 2)
    assert ledger.spent() == (0, 0) and ledger.open_reservations() == 0
    no_retry = LlmBudgetPolicy(max_retries=0)
    assert run(MockProvider(ProviderError(ProviderFailure.CONNECT_ERROR, sent=False)), policy=no_retry)[0].attempts == 1


def test_a_retry_is_re_reserved_against_the_ceiling_and_refused_when_it_does_not_fit():
    policy = LlmBudgetPolicy(daily_ceiling_micro_usd=WORST, monthly_ceiling_micro_usd=WORST)
    ledger = SpendLedger(policy)
    # the first attempt may have been billed (sent=True): its worst case is charged, so no room is left to retry
    provider = MockProvider(ProviderError(ProviderFailure.CONNECT_ERROR, sent=True), ok())
    outcome, _ = run(provider, ledger=ledger, policy=policy)
    assert (outcome.attempts, outcome.status, outcome.code) == (1, "refused", "llm_budget_exhausted")
    assert ledger.spent()[0] == WORST and len(provider.calls) == 1


def test_a_retry_needs_time_left_and_failures_after_tokens_are_never_retried():
    provider = MockProvider(ProviderError(ProviderFailure.CONNECT_ERROR, sent=False), ok())
    outcome, _ = run(provider, seconds=P.retry_min_remaining_seconds - 1)
    assert (outcome.attempts, outcome.status) == (1, "failed")
    for failure in (ProviderFailure.STREAM_INTERRUPTED, ProviderFailure.RATE_LIMITED, ProviderFailure.SERVER_ERROR,
                    ProviderFailure.INVALID_RESPONSE, ProviderFailure.CONTENT_FILTERED):
        provider = MockProvider(ProviderError(failure, sent=True, tokens_received=5), ok())
        outcome, ledger = run(provider)
        assert (outcome.attempts, outcome.status, outcome.code) == (1, "failed", "generation_unavailable"), failure
        assert ledger.spent()[0] == WORST


def test_an_unexpected_provider_exception_is_charged_and_propagated():
    provider = MockProvider(RuntimeError("TEST FIXTURE: driver bug"))
    ledger = SpendLedger(P)
    with request_deadline.bound(time.monotonic() + 20), pytest.raises(RuntimeError):
        run_guarded_call(P, ledger, provider, prompt_tokens=PROMPT)
    assert ledger.spent()[0] == WORST and ledger.open_reservations() == 0


# ================================================================== unknown pricing

def test_an_unknown_model_is_never_called():
    prices = {"model-a": ModelPrice(2, 8)}
    with pytest.raises(LlmRefused) as exc:
        priced_policy(P, prices, "model-b")
    assert exc.value.code == "llm_pricing_unknown"
    priced = priced_policy(P, prices, "model-a")
    assert (priced.input_price_micro_usd_per_token, priced.output_price_micro_usd_per_token) == (2, 8)
    assert worst_case_cost(priced, PROMPT) == PROMPT * 2 + P.max_output_tokens * 8


@pytest.mark.parametrize("price", [(0, 1), (1, 0), (-1, 4), (0, 0)])
def test_a_zero_or_negative_price_cannot_be_configured(price):
    with pytest.raises(ValueError):
        ModelPrice(*price)


# ================================================================== ledger contract

def test_a_reservation_closes_exactly_once_and_rejects_bad_amounts():
    ledger = SpendLedger(P)
    r = ledger.reserve(10)
    ledger.release(r)
    for close in (ledger.release, ledger.charge_unknown, lambda x: ledger.settle(x, 1)):
        with pytest.raises(ValueError):
            close(r)
    with pytest.raises(ValueError):
        ledger.reserve(0)
    with pytest.raises(ValueError):
        ledger.settle(ledger.reserve(5), -1)
