"""L3 LLM-stage budget guard: deadline, token budget, cost ceiling and provider-failure policy (DESIGN CODE).

Pure and NOT wired into any route: no provider is called, nothing reads a network or a database here. It is the
contract the future L3 recommendation path must pass through BEFORE any provider call, so that the gaps #103 left
open for the action tier (the LLM stage is not bounded) are closed by construction:

* deadline: an L3 call runs only under a request deadline (`infrastructure.request_deadline`); its timeout is
  `min(max_call_seconds, remaining - reserve_seconds)` so trusted post-processing (safety + citation verification)
  always has its reserve; too little time left -> refused before the call, never "try and see";
* tokens: the prompt is counted locally; over `max_prompt_tokens` -> refused; the output is capped at
  `max_output_tokens`, which is also what the worst-case cost assumes;
* cost: worst case (prompt x input price + max output x output price) is checked against the remaining daily AND
  monthly ceilings BEFORE the call; unknown spend (store unavailable) -> refused (fail closed);
* failures: at most one retry, only for a connection error before any token arrived and only with enough time left;
  never after the deadline, never after tokens were streamed (already billed), never on provider rate limiting.

Money is integer micro-USD so sums are exact.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from infrastructure import request_deadline


class LlmRefused(Exception):
    """The call must not start. `code` is the stable, client-safe reason."""

    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code


@dataclass(frozen=True)
class LlmBudgetPolicy:
    max_call_seconds: float = 15.0
    #: kept free after the call for safety validation + citation verification (trusted, never skipped)
    reserve_seconds: float = 3.0
    #: a call with less time than this is refused rather than started
    min_call_seconds: float = 2.0
    #: a retry is considered only with at least this much left
    retry_min_remaining_seconds: float = 8.0
    max_retries: int = 1
    max_prompt_tokens: int = 6000
    max_output_tokens: int = 800
    #: prices in micro-USD per token (provider list price / 1e6 tokens, converted when configured)
    input_price_micro_usd_per_token: int = 1
    output_price_micro_usd_per_token: int = 4
    daily_ceiling_micro_usd: int = 2_000_000       # 2 USD
    monthly_ceiling_micro_usd: int = 30_000_000    # 30 USD

    def __post_init__(self) -> None:
        if not (0 < self.min_call_seconds <= self.max_call_seconds) or self.reserve_seconds < 0:
            raise ValueError("invalid LLM time budget")
        if self.max_retries < 0 or self.max_prompt_tokens <= 0 or self.max_output_tokens <= 0:
            raise ValueError("invalid LLM token budget")
        if min(self.input_price_micro_usd_per_token, self.output_price_micro_usd_per_token) < 0:
            raise ValueError("prices cannot be negative")
        if self.daily_ceiling_micro_usd < 0 or self.monthly_ceiling_micro_usd < self.daily_ceiling_micro_usd:
            raise ValueError("monthly ceiling must be >= the daily ceiling >= 0")


@dataclass(frozen=True)
class LlmCallPlan:
    timeout_seconds: float
    max_output_tokens: int
    worst_case_cost_micro_usd: int


def worst_case_cost(policy: LlmBudgetPolicy, prompt_tokens: int) -> int:
    return (prompt_tokens * policy.input_price_micro_usd_per_token
            + policy.max_output_tokens * policy.output_price_micro_usd_per_token)


def actual_cost(policy: LlmBudgetPolicy, input_tokens: int, output_tokens: int) -> int:
    """What to record after the call (provider-reported usage), in micro-USD."""
    if input_tokens < 0 or output_tokens < 0:
        raise ValueError("token counts cannot be negative")
    return input_tokens * policy.input_price_micro_usd_per_token + output_tokens * policy.output_price_micro_usd_per_token


def plan_call(policy: LlmBudgetPolicy, *, prompt_tokens: int, spent_today_micro_usd: int | None,
              spent_month_micro_usd: int | None) -> LlmCallPlan:
    """Decide whether a provider call may start, and with which timeout / output cap. Raises LlmRefused."""
    left = request_deadline.remaining()
    if left is None:
        raise LlmRefused("llm_no_deadline", "an L3 call runs only under a request deadline")
    timeout = min(policy.max_call_seconds, left - policy.reserve_seconds)
    if timeout < policy.min_call_seconds:
        raise LlmRefused("question_timeout", f"{max(0.0, left):.1f}s left, call needs "
                                             f"{policy.min_call_seconds + policy.reserve_seconds:.1f}s")
    if prompt_tokens <= 0 or prompt_tokens > policy.max_prompt_tokens:
        raise LlmRefused("llm_prompt_too_large" if prompt_tokens > 0 else "llm_prompt_empty",
                         f"{prompt_tokens} tokens (max {policy.max_prompt_tokens})")
    if spent_today_micro_usd is None or spent_month_micro_usd is None:
        raise LlmRefused("llm_budget_unavailable", "spend store unavailable: fail closed")
    if spent_today_micro_usd < 0 or spent_month_micro_usd < 0:
        raise LlmRefused("llm_budget_unavailable", "negative spend reported")
    cost = worst_case_cost(policy, prompt_tokens)
    if spent_today_micro_usd + cost > policy.daily_ceiling_micro_usd:
        raise LlmRefused("llm_budget_exhausted", "daily ceiling")
    if spent_month_micro_usd + cost > policy.monthly_ceiling_micro_usd:
        raise LlmRefused("llm_budget_exhausted", "monthly ceiling")
    return LlmCallPlan(timeout_seconds=timeout, max_output_tokens=policy.max_output_tokens,
                       worst_case_cost_micro_usd=cost)


class ProviderFailure(str, Enum):
    CONNECT_ERROR = "connect_error"            # no connection / TLS / DNS: nothing was sent to the model
    TIMEOUT = "timeout"                        # our timeout fired (deadline-derived)
    RATE_LIMITED = "rate_limited"              # provider 429 / quota
    SERVER_ERROR = "server_error"              # provider 5xx
    STREAM_INTERRUPTED = "stream_interrupted"  # tokens arrived, then the stream broke
    INVALID_RESPONSE = "invalid_response"      # schema / safety validation rejected the output
    CONTENT_FILTERED = "content_filtered"      # provider refused the content


def may_retry(policy: LlmBudgetPolicy, failure: ProviderFailure, *, attempt: int, tokens_received: int) -> bool:
    """`attempt` = retries already made. Only a connection error before any token, with time left, is retried."""
    if attempt >= policy.max_retries or tokens_received > 0:
        return False
    if failure is not ProviderFailure.CONNECT_ERROR:
        return False
    left = request_deadline.remaining()
    return left is not None and left >= policy.retry_min_remaining_seconds


def client_code(failure: ProviderFailure) -> str:
    """The stable code the API returns. Never the provider's own message (it may echo prompt content)."""
    return "question_timeout" if failure is ProviderFailure.TIMEOUT else "generation_unavailable"
