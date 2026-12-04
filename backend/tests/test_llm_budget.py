"""L3 LLM-stage budget guard (infrastructure/llm_budget.py): pure, no provider, no network."""
from __future__ import annotations

import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from infrastructure import request_deadline  # noqa: E402
from infrastructure.llm_budget import (  # noqa: E402
    LlmBudgetPolicy, LlmRefused, ProviderFailure, actual_cost, client_code, may_retry, plan_call, worst_case_cost,
)

P = LlmBudgetPolicy()


def _plan(seconds_left, **kw):
    args = {"prompt_tokens": 1000, "spent_today_micro_usd": 0, "spent_month_micro_usd": 0, **kw}
    with request_deadline.bound(time.monotonic() + seconds_left):
        return plan_call(P, **args)


def test_timeout_is_capped_and_keeps_the_post_processing_reserve():
    assert _plan(30).timeout_seconds == pytest.approx(P.max_call_seconds)
    assert _plan(10).timeout_seconds == pytest.approx(10 - P.reserve_seconds, abs=0.05)


def test_too_little_time_is_refused_before_the_call():
    with pytest.raises(LlmRefused) as e:
        _plan(P.reserve_seconds + P.min_call_seconds - 0.5)
    assert e.value.code == "question_timeout"
    with pytest.raises(LlmRefused):
        _plan(-1)  # deadline already passed


def test_no_deadline_means_no_call():
    with pytest.raises(LlmRefused) as e:
        plan_call(P, prompt_tokens=10, spent_today_micro_usd=0, spent_month_micro_usd=0)
    assert e.value.code == "llm_no_deadline"


def test_prompt_size_is_bounded():
    for tokens, code in ((P.max_prompt_tokens + 1, "llm_prompt_too_large"), (0, "llm_prompt_empty")):
        with pytest.raises(LlmRefused) as e:
            _plan(30, prompt_tokens=tokens)
        assert e.value.code == code
    assert _plan(30, prompt_tokens=P.max_prompt_tokens).max_output_tokens == P.max_output_tokens


def test_worst_case_cost_is_checked_against_daily_and_monthly_ceilings():
    cost = worst_case_cost(P, 1000)
    assert cost == 1000 * P.input_price_micro_usd_per_token + P.max_output_tokens * P.output_price_micro_usd_per_token
    assert _plan(30, spent_today_micro_usd=P.daily_ceiling_micro_usd - cost).worst_case_cost_micro_usd == cost
    for kw in ({"spent_today_micro_usd": P.daily_ceiling_micro_usd - cost + 1},
               {"spent_month_micro_usd": P.monthly_ceiling_micro_usd - cost + 1}):
        with pytest.raises(LlmRefused) as e:
            _plan(30, **kw)
        assert e.value.code == "llm_budget_exhausted"


def test_unknown_spend_fails_closed():
    for kw in ({"spent_today_micro_usd": None}, {"spent_month_micro_usd": None}, {"spent_today_micro_usd": -1}):
        with pytest.raises(LlmRefused) as e:
            _plan(30, **kw)
        assert e.value.code == "llm_budget_unavailable"


def test_only_a_connection_error_before_any_token_is_retried_once_with_time_left():
    with request_deadline.bound(time.monotonic() + 15):
        assert may_retry(P, ProviderFailure.CONNECT_ERROR, attempt=0, tokens_received=0) is True
        assert may_retry(P, ProviderFailure.CONNECT_ERROR, attempt=1, tokens_received=0) is False  # max 1 retry
        assert may_retry(P, ProviderFailure.CONNECT_ERROR, attempt=0, tokens_received=3) is False  # already billed
        for f in (ProviderFailure.TIMEOUT, ProviderFailure.RATE_LIMITED, ProviderFailure.SERVER_ERROR,
                  ProviderFailure.STREAM_INTERRUPTED, ProviderFailure.INVALID_RESPONSE, ProviderFailure.CONTENT_FILTERED):
            assert may_retry(P, f, attempt=0, tokens_received=0) is False
    with request_deadline.bound(time.monotonic() + P.retry_min_remaining_seconds - 1):
        assert may_retry(P, ProviderFailure.CONNECT_ERROR, attempt=0, tokens_received=0) is False
    assert may_retry(P, ProviderFailure.CONNECT_ERROR, attempt=0, tokens_received=0) is False  # no deadline


def test_client_codes_never_carry_provider_text():
    assert client_code(ProviderFailure.TIMEOUT) == "question_timeout"
    assert {client_code(f) for f in ProviderFailure if f is not ProviderFailure.TIMEOUT} == {"generation_unavailable"}


def test_policy_validation_and_actual_cost():
    for bad in ({"min_call_seconds": 0}, {"min_call_seconds": 20}, {"reserve_seconds": -1}, {"max_retries": -1},
                {"max_output_tokens": 0}, {"daily_ceiling_micro_usd": 10, "monthly_ceiling_micro_usd": 5},
                {"input_price_micro_usd_per_token": -1}):
        with pytest.raises(ValueError):
            LlmBudgetPolicy(**bad)
    assert actual_cost(P, 100, 10) == 100 * P.input_price_micro_usd_per_token + 10 * P.output_price_micro_usd_per_token
    with pytest.raises(ValueError):
        actual_cost(P, -1, 0)
