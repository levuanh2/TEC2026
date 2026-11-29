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

Round 15 additions (still pure, still not wired; mock providers only in the tests):

* pricing: a model is priced from an owner-configured table; an unknown model is refused before any call
  (llm_pricing_unknown), and a configured price is > 0 so the ceilings stay meaningful;
* aggregate cost under concurrency: SpendLedger reserves the worst case atomically BEFORE the call (spent +
  open reservations + this call <= the daily and the monthly ceiling), then settles to the provider-reported usage,
  or charges the whole reservation when the usage is unknown (a call that may have been billed). Concurrent
  requests can never overshoot a ceiling together, which a check against spent-so-far alone allows;
* run_guarded_call: plan, reserve, provider, settle; with cancellation (client gone), provider timeout, the
  deadline re-checked after the call (a late answer has no reserve left for verification and is discarded), and
  the retry budget (max retries per request; every retry is re-planned against the deadline and re-reserved
  against the ceilings).
"""
from __future__ import annotations

import dataclasses
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import date, datetime, timezone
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


# ================================================================== pricing (fail closed on an unknown model)

@dataclass(frozen=True)
class ModelPrice:
    input_micro_usd_per_token: int
    output_micro_usd_per_token: int

    def __post_init__(self) -> None:
        if self.input_micro_usd_per_token <= 0 or self.output_micro_usd_per_token <= 0:
            raise ValueError("a configured model price is > 0 (a zero price would disable the cost ceilings)")


def priced_policy(policy: LlmBudgetPolicy, prices: Mapping[str, ModelPrice], model: str) -> LlmBudgetPolicy:
    """`policy` with the prices of `model`. An unknown model is never called (its cost cannot be bounded)."""
    price = prices.get(model)
    if price is None:
        raise LlmRefused("llm_pricing_unknown", "no configured price for this model")
    return dataclasses.replace(policy, input_price_micro_usd_per_token=price.input_micro_usd_per_token,
                               output_price_micro_usd_per_token=price.output_micro_usd_per_token)


# ================================================================== spend ledger (reserve before, settle after)

def _utc_today() -> date:
    return datetime.now(timezone.utc).date()


@dataclass(frozen=True)
class Reservation:
    id: int
    day: date
    amount_micro_usd: int


class SpendLedger:
    """Thread-safe spend accounting for one process. The production store is a database row lock with the same
    contract; this is the reference behaviour the tests pin. Amounts are integer micro-USD."""

    def __init__(self, policy: LlmBudgetPolicy, *, today: Callable[[], date] = _utc_today) -> None:
        self._policy = policy
        self._today = today
        self._lock = threading.Lock()
        self._spent: dict[date, int] = {}
        self._reserved: dict[int, Reservation] = {}
        self._next = 0
        self.overruns = 0                     # settlements above the reservation (provider ignored the output cap)

    def _period(self, day: date) -> tuple[int, int]:
        """(spent+reserved on `day`, spent+reserved in `day`'s month); the caller holds the lock."""
        def same_month(d: date) -> bool:
            return (d.year, d.month) == (day.year, day.month)

        held = list(self._reserved.values())
        day_total = self._spent.get(day, 0) + sum(r.amount_micro_usd for r in held if r.day == day)
        month_total = (sum(v for d, v in self._spent.items() if same_month(d))
                       + sum(r.amount_micro_usd for r in held if same_month(r.day)))
        return day_total, month_total

    def committed(self) -> tuple[int, int]:
        """(today, this month) including open reservations: what the next call is checked against."""
        with self._lock:
            return self._period(self._today())

    def spent(self) -> tuple[int, int]:
        """(today, this month), settled spend only."""
        with self._lock:
            day = self._today()
            month = sum(v for d, v in self._spent.items() if (d.year, d.month) == (day.year, day.month))
            return self._spent.get(day, 0), month

    def open_reservations(self) -> int:
        with self._lock:
            return len(self._reserved)

    def reserve(self, amount_micro_usd: int) -> Reservation:
        if amount_micro_usd <= 0:
            raise ValueError("a reservation is > 0")
        with self._lock:
            day = self._today()
            day_total, month_total = self._period(day)
            if day_total + amount_micro_usd > self._policy.daily_ceiling_micro_usd:
                raise LlmRefused("llm_budget_exhausted", "daily ceiling")
            if month_total + amount_micro_usd > self._policy.monthly_ceiling_micro_usd:
                raise LlmRefused("llm_budget_exhausted", "monthly ceiling")
            self._next += 1
            reservation = Reservation(self._next, day, amount_micro_usd)
            self._reserved[reservation.id] = reservation
            return reservation

    def _close(self, reservation: Reservation, charge: int) -> None:
        with self._lock:
            if self._reserved.pop(reservation.id, None) is None:
                raise ValueError("reservation already closed")
            if charge > reservation.amount_micro_usd:
                self.overruns += 1
            if charge:
                self._spent[reservation.day] = self._spent.get(reservation.day, 0) + charge

    def settle(self, reservation: Reservation, actual_micro_usd: int) -> None:
        """Provider-reported usage, recorded as reported even above the reservation (what is billed is the truth)."""
        if actual_micro_usd < 0:
            raise ValueError("cost cannot be negative")
        self._close(reservation, actual_micro_usd)

    def charge_unknown(self, reservation: Reservation) -> None:
        """The request may have been billed but its usage is unknown: charge the whole worst case."""
        self._close(reservation, reservation.amount_micro_usd)

    def release(self, reservation: Reservation) -> None:
        """Nothing reached the provider: no charge."""
        self._close(reservation, 0)


# ================================================================== the guarded call (mock providers in tests)

@dataclass(frozen=True)
class ProviderResult:
    output: str
    input_tokens: int
    output_tokens: int


class ProviderError(Exception):
    """A provider call failed. `sent` = the request may have reached the model (then it may be billed)."""

    def __init__(self, failure: ProviderFailure, *, sent: bool, tokens_received: int = 0) -> None:
        super().__init__(failure.value)
        self.failure, self.sent, self.tokens_received = failure, sent, tokens_received


@dataclass(frozen=True)
class GuardedOutcome:
    status: str                       # "ok" | "failed" | "cancelled" | "refused"
    code: str | None                  # stable client code; None when ok
    result: ProviderResult | None
    attempts: int                     # provider invocations
    charged_micro_usd: int


#: provider(prompt_tokens=..., timeout_seconds=..., max_output_tokens=..., cancel=threading.Event) -> ProviderResult
Provider = Callable[..., ProviderResult]


def run_guarded_call(policy: LlmBudgetPolicy, ledger: SpendLedger, provider: Provider, *, prompt_tokens: int,
                     cancel: threading.Event | None = None) -> GuardedOutcome:
    """One L3 generation under the budget guard. A budget or provider problem never raises: the outcome carries a
    stable client code. Every reservation is closed (settled, charged or released) before this returns."""
    cancel = cancel or threading.Event()
    attempts = charged = 0
    while True:
        if cancel.is_set():
            return GuardedOutcome("cancelled", "request_cancelled", None, attempts, charged)
        committed_day, committed_month = ledger.committed()
        try:
            plan = plan_call(policy, prompt_tokens=prompt_tokens, spent_today_micro_usd=committed_day,
                             spent_month_micro_usd=committed_month)
            reservation = ledger.reserve(plan.worst_case_cost_micro_usd)   # atomic re-check against the ceilings
        except LlmRefused as refused:
            return GuardedOutcome("refused", refused.code, None, attempts, charged)
        attempts += 1
        try:
            result = provider(prompt_tokens=prompt_tokens, timeout_seconds=plan.timeout_seconds,
                              max_output_tokens=plan.max_output_tokens, cancel=cancel)
        except ProviderError as error:
            if error.sent or error.tokens_received:
                ledger.charge_unknown(reservation)
                charged += reservation.amount_micro_usd
            else:
                ledger.release(reservation)
            if cancel.is_set():
                return GuardedOutcome("cancelled", "request_cancelled", None, attempts, charged)
            if may_retry(policy, error.failure, attempt=attempts - 1, tokens_received=error.tokens_received):
                continue
            return GuardedOutcome("failed", client_code(error.failure), None, attempts, charged)
        except BaseException:
            ledger.charge_unknown(reservation)              # unknown state: assume billed, then propagate
            raise
        cost = actual_cost(policy, result.input_tokens, result.output_tokens)
        ledger.settle(reservation, cost)
        charged += cost
        if result.output_tokens > plan.max_output_tokens:
            return GuardedOutcome("failed", "generation_unavailable", None, attempts, charged)
        if cancel.is_set():
            return GuardedOutcome("cancelled", "request_cancelled", None, attempts, charged)
        left = request_deadline.remaining()
        if left is None or left < policy.reserve_seconds:
            # too late: the trusted post-processing reserve is gone, so the (billed) answer is discarded
            return GuardedOutcome("failed", "question_timeout", None, attempts, charged)
        return GuardedOutcome("ok", None, result, attempts, charged)
