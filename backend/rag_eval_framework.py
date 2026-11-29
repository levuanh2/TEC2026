"""L2 Scientific RAG evaluation framework (docs/rag/RAG_L2_SCIENTIFIC_RAG_ROUND11.md §D4/§D6,
docs/rag/RAG_V15_SCIENTIFIC_EVAL.md) — pure computation.

Three things on top of the retrieval metrics in `rag_eval.py` (P/R/F1/nDCG@k, MRR, hit@k, latency):

1. Label provenance. A label set is either `draft_unvalidated` (machine or agent candidates, a person
   has not confirmed them) or `expert_validated` (every query names at least two validators, a
   `label_set_id`, a validation date and the panel's Cohen's kappa for its topic, at least 0.6).
   `label_status` calls a split official only when EVERY query is validated under ONE set id AND the
   SHA-256 of the label file is given, so every official score names the exact labels it used.
2. Method comparison. The same queries go through several retrievers (lexical, dense, hybrid,
   hybrid + rerank, ...). A retriever is any callable `query -> ranked chunks`; this module never loads
   a model, calls a provider or reads a database, so a method that is not configured simply is not run.
   The decision rule is the ADR's (RAG_V1_RETRIEVAL_ADR.md): a candidate replaces the baseline only if
   it improves the PREDECLARED DEV metric (mrr@10 or hit@5) by >= 0.05 absolute and no category loses
   more than one hit@5 query. Draft labels and HOLDOUT never produce a decision.
3. Answer-level metrics from judged answers. Citation provenance: the cited chunk was served as
   evidence for THAT question, from the cited source, approved, and with the cited version (a missing
   version on either side is a mismatch, not a pass). Citation accuracy additionally needs the judge
   to have accepted the chunk as support for a claim of the answer. Groundedness / unsupported-claim
   rate per claim and per answer. Abstention accuracy is NOT computed here (it needs answerability
   labels, which do not exist yet).

No number here is produced without its inputs: an empty or draft set yields `None` / "no conclusion",
never a default score.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from rag_eval import EvalQuery, EvalSetError, is_out_of_scope, judge, score

DRAFT, VALIDATED = "draft_unvalidated", "expert_validated"
LABEL_STATUSES = frozenset({DRAFT, VALIDATED})
#: §D4 panel: two named domain experts per topic (the adjudicator is a third name when used)
MIN_VALIDATORS = 2
#: §D4 agreement: a topic with Cohen's kappa below this is re-labelled, never used
MIN_KAPPA = 0.6
_SHA256 = re.compile(r"[0-9a-f]{64}")

Retriever = Callable[[EvalQuery], Sequence[Mapping[str, Any]]]


def _text(value: Any) -> str | None:
    return value.strip() if isinstance(value, str) and value.strip() else None


def file_sha256(path: Path) -> str:
    """SHA-256 of the label file's bytes, as frozen (§D4 step 5)."""
    return hashlib.sha256(path.read_bytes()).hexdigest()


# -- 1. label provenance -----------------------------------------------------------------------

@dataclass(frozen=True)
class LabelProvenance:
    status: str
    label_set_id: str | None = None
    validated_by: tuple[str, ...] = ()
    validated_at: str | None = None
    agreement_kappa: float | None = None


def load_provenance(path: Path) -> dict[str, LabelProvenance]:
    """{query id: provenance} from the same JSONL as `rag_eval.load_eval_set`. A row without
    `label_status` is a DRAFT: nothing becomes official by omission."""
    out: dict[str, LabelProvenance] = {}
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        row = json.loads(line)
        where = f"{path.name}:{number}"
        query_id = _text(row.get("id"))
        if query_id is None:
            raise EvalSetError(f"{where}: missing id")
        if query_id in out:
            raise EvalSetError(f"{where}: duplicate id {query_id}")
        status = row.get("label_status", DRAFT)
        if status not in LABEL_STATUSES:
            raise EvalSetError(f"{where}: unknown label_status {status!r}")
        raw_validators = row.get("validated_by")
        raw_validators = [] if raw_validators is None else raw_validators
        if not isinstance(raw_validators, list):
            raise EvalSetError(f"{where}: validated_by must be a list of names")
        validators = tuple(dict.fromkeys(v.strip() for v in raw_validators if _text(v)))
        set_id, validated_at = _text(row.get("label_set_id")), _text(row.get("validated_at"))
        kappa = row.get("agreement_kappa")
        if kappa is not None and (isinstance(kappa, bool) or not isinstance(kappa, (int, float))
                                  or not math.isfinite(kappa) or not -1.0 <= kappa <= 1.0):
            # NaN (e.g. zero-variance grades) compares False with everything and would pass `< MIN_KAPPA`
            raise EvalSetError(f"{where}: agreement_kappa must be a finite number in [-1, 1]")
        if status == VALIDATED:
            if len(validators) < MIN_VALIDATORS or not set_id or not validated_at:
                raise EvalSetError(f"{where}: expert_validated needs {MIN_VALIDATORS} distinct validated_by names, "
                                   "label_set_id and validated_at")
            if kappa is None or kappa < MIN_KAPPA:
                raise EvalSetError(f"{where}: expert_validated needs agreement_kappa >= {MIN_KAPPA} for its topic")
        out[query_id] = LabelProvenance(status, set_id, validators, validated_at,
                                        float(kappa) if kappa is not None else None)
    return out


def label_status(queries: Iterable[EvalQuery], provenance: Mapping[str, LabelProvenance],
                 set_sha256: str | None = None) -> dict[str, Any]:
    queries = list(queries)
    validated = [q.id for q in queries if provenance.get(q.id, LabelProvenance(DRAFT)).status == VALIDATED]
    set_ids = sorted({provenance[q].label_set_id for q in validated if provenance[q].label_set_id})
    hashed = bool(set_sha256 and _SHA256.fullmatch(set_sha256))
    official = bool(queries) and len(validated) == len(queries) and len(set_ids) == 1 and hashed
    return {"queries": len(queries), "expert_validated": len(validated), "official": official,
            "label_set_id": set_ids[0] if official else None,
            "label_set_sha256": set_sha256 if official else None,
            "status": VALIDATED if official else DRAFT}


# -- 2. method comparison ---------------------------------------------------------------------------

def run_method(queries: Sequence[EvalQuery], retriever: Retriever) -> dict[str, Any]:
    """Score one retriever on one split. Latency is measured here, around the retriever call only. Also keeps the
    per-query primary-metric values for the paired bootstrap (protocol V2 section 3)."""
    outcomes = []
    for query in queries:
        started = time.perf_counter()
        ranked = list(retriever(query))
        outcomes.append(judge(query, ranked, (time.perf_counter() - started) * 1000))
    result = score(queries, outcomes)
    result["per_query"] = {o.id: {"mrr@10": (1 / o.first_rank if o.first_rank and o.first_rank <= 10 else 0.0),
                                  "hit@5": (1.0 if o.first_rank and o.first_rank <= 5 else 0.0)}
                           for o in outcomes if not o.negative}
    return result


#: informational per-metric view; the DECISION uses only the predeclared primary metric
COMPARED = ("ndcg@10", "recall@10", "precision@5", "f1@5", "mrr@10", "hit@5")
PRIMARY_METRICS = ("mrr@10", "hit@5")
MIN_IMPROVEMENT = 0.05
MAX_CATEGORY_LOSS = 1
#: protocol V2: a crop-topic cell with fewer queries is shown but never compared
MIN_CELL_QUERIES = 10
BOOTSTRAP_RESAMPLES = 2000
BOOTSTRAP_SEED = 20261129


def paired_bootstrap_ci(diffs: Sequence[float], *, resamples: int = BOOTSTRAP_RESAMPLES,
                        seed: int = BOOTSTRAP_SEED) -> tuple[float, float] | None:
    """95% percentile interval of the mean paired difference over queries (deterministic seed)."""
    import random
    if not diffs:
        return None
    rng = random.Random(seed)
    n = len(diffs)
    means = sorted(sum(diffs[rng.randrange(n)] for _ in range(n)) / n for _ in range(resamples))
    return means[int(0.025 * (resamples - 1))], means[int(0.975 * (resamples - 1))]


def _metric(result: Mapping[str, Any], name: str) -> float | None:
    value = result.get(name)
    return value.get("rate") if isinstance(value, dict) else value


def _decide(baseline: Mapping[str, Any], candidate: Mapping[str, Any], primary: str) -> dict[str, Any]:
    base, cand = _metric(baseline, primary), _metric(candidate, primary)
    if base is None or cand is None:
        return {"replaces_baseline": False, "reason": f"{primary} not available"}
    losses, small = {}, []
    for name, cat in baseline["categories"].items():
        if cat["queries"] < MIN_CELL_QUERIES:
            small.append(name)                     # shown, never compared (protocol V2)
            continue
        lost = cat["hit@5"] - candidate["categories"].get(name, {}).get("hit@5", 0)
        if lost > MAX_CATEGORY_LOSS:
            losses[name] = lost
    improvement = cand - base
    bq, cq = baseline.get("per_query", {}), candidate.get("per_query", {})
    diffs = [cq[q][primary] - bq[q][primary] for q in sorted(bq) if q in cq]
    ci = paired_bootstrap_ci(diffs)
    significant = ci is not None and ci[0] > 0
    ok = improvement >= MIN_IMPROVEMENT - 1e-12 and not losses and significant
    return {"replaces_baseline": ok, "improvement": improvement, "category_losses": losses,
            "small_cells_not_compared": sorted(small), "ci95": ci,
            "reason": ("meets the ADR rule" if ok else
                       f"category hit@5 losses > {MAX_CATEGORY_LOSS}: {losses}" if losses else
                       f"improvement {improvement:+.4f} < {MIN_IMPROVEMENT}" if improvement < MIN_IMPROVEMENT - 1e-12
                       else f"95% interval of the paired difference {ci} does not exclude 0")}


def config_sha256(config: Mapping[str, Any]) -> str:
    """Canonical hash of a retriever configuration (model revision, chunker, top-k, fusion, thresholds ...)."""
    return hashlib.sha256(json.dumps(config, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
                          .encode("utf-8")).hexdigest()


def compare_methods(queries: Sequence[EvalQuery], retrievers: Mapping[str, Retriever | None],
                    provenance: Mapping[str, LabelProvenance], *, set_sha256: str | None = None,
                    baseline: str = "lexical", primary_metric: str = "mrr@10",
                    configs: Mapping[str, Mapping[str, Any]] | None = None,
                    frozen_config_sha256: str | None = None) -> dict[str, Any]:
    """Every configured method on the same queries. `None` = not configured (e.g. dense without an
    approved embedding model): reported as `not_run`, never scored. A decision is made only on an
    official DEV label set with the baseline and at least one candidate scored; VALIDATION (protocol V2) chooses between
    configurations tuned on DEV, with the same rule; HOLDOUT scores the one frozen configuration and nothing else."""
    if primary_metric not in PRIMARY_METRICS:
        raise EvalSetError(f"primary_metric must be predeclared as one of {PRIMARY_METRICS}")
    queries = list(queries)
    if any(is_out_of_scope(q.category) for q in queries):
        raise EvalSetError("an out-of-scope (abstention) set is never used to choose a retrieval method")
    status = label_status(queries, provenance, set_sha256)
    no_decision = {"label_status": status, "best_by_metric": None, "decision": None}
    if not queries:
        return {**no_decision, "methods": {n: {"not_run": "no queries"} for n in retrievers},
                "conclusion": "NO CONCLUSION: no queries"}
    splits = {q.split for q in queries}
    configured = [n for n, r in retrievers.items() if r is not None]
    if splits == {"holdout"} and len(configured) > 1:
        raise EvalSetError("HOLDOUT scores the single frozen configuration once; pass one retriever")
    frozen = None
    if splits == {"holdout"} and configured:
        # protocol V2: the holdout configuration is the one frozen on VALIDATION, named by its hash before the run
        config = (configs or {}).get(configured[0])
        if config is None or frozen_config_sha256 is None or config_sha256(config) != frozen_config_sha256:
            raise EvalSetError("HOLDOUT needs the configuration frozen on VALIDATION: pass configs and its"
                               " frozen_config_sha256 (they must match)")
        frozen = frozen_config_sha256
    results: dict[str, Any] = {}
    for name, retriever in retrievers.items():
        results[name] = {"not_run": "retriever not configured"} if retriever is None else run_method(queries, retriever)
    scored = {n: r for n, r in results.items() if "not_run" not in r}
    out = {**no_decision, "methods": results, "primary_metric": primary_metric, "frozen_config_sha256": frozen}
    if not status["official"]:
        return {**out, "conclusion": "NO CONCLUSION: labels are not expert-validated (pipeline check only)"}
    if splits not in ({"dev"}, {"validation"}):
        return {**out, "conclusion": "NO CONCLUSION: methods are chosen on DEV or VALIDATION only"
                                     f" (split {sorted(splits)})"}
    if baseline not in scored or len(scored) < 2:
        return {**out, "conclusion": f"NO CONCLUSION: needs the baseline {baseline!r} and >= 1 candidate scored"}
    best: dict[str, list[str]] = {}
    for metric in COMPARED:
        values = {n: _metric(r, metric) for n, r in scored.items() if _metric(r, metric) is not None}
        if values:
            top = max(values.values())
            best[metric] = sorted(n for n, v in values.items() if v == top)
    decision = {n: _decide(scored[baseline], r, primary_metric) for n, r in scored.items() if n != baseline}
    winners = sorted(n for n, d in decision.items() if d["replaces_baseline"])
    # one deterministic selection: the best primary metric, then hit@5, then the name (protocol V2 section 3)
    selected = (sorted(winners, key=lambda n: (-(_metric(scored[n], primary_metric) or 0.0),
                                               -(_metric(scored[n], "hit@5") or 0.0), n))[0] if winners else baseline)
    selected_sha = config_sha256(configs[selected]) if configs and selected in configs else None
    return {**out, "best_by_metric": best, "decision": decision, "selected": selected,
            "selected_config_sha256": selected_sha,
            "conclusion": (f"candidates meeting the ADR rule over {baseline!r} on {primary_metric}: {winners};"
                           f" selected {selected!r}" if winners else
                           f"keep {baseline!r}: no candidate meets the ADR rule")}


# -- 3. answer-level metrics --------------------------------------------------------------------------

@dataclass(frozen=True)
class Citation:
    source_id: str
    chunk_id: str
    version_id: str | None = None


@dataclass(frozen=True)
class ServedChunk:
    source_id: str
    version_id: str | None = None


@dataclass(frozen=True)
class Claim:
    claim_id: str
    #: chunk ids the JUDGE found support the claim (empty = unsupported); set by a person, not a model
    supported_by: tuple[str, ...] = ()


@dataclass
class JudgedAnswer:
    query_id: str
    citations: tuple[Citation, ...]
    #: chunk id -> source and version of every chunk the retriever served as evidence for this question
    served: Mapping[str, ServedChunk]
    #: chunk ids that were approved (and current) at answer time
    approved: frozenset[str]
    claims: tuple[Claim, ...] = ()
    judged_by: str | None = None
    notes: dict[str, Any] = field(default_factory=dict)


def _provenance_ok(c: Citation, a: JudgedAnswer) -> bool:
    served = a.served.get(c.chunk_id)
    if served is None or c.chunk_id not in a.approved or served.source_id != c.source_id:
        return False
    # an unknown version on either side cannot be checked: it is a mismatch, not a pass
    return c.version_id is not None and served.version_id is not None and c.version_id == served.version_id


def answer_metrics(answers: Iterable[JudgedAnswer]) -> dict[str, Any]:
    answers = list(answers)
    unjudged = [a.query_id for a in answers if not _text(a.judged_by)]
    if unjudged:
        raise EvalSetError(f"answers without a judge: {unjudged[:5]}")
    ids = [a.query_id for a in answers]
    duplicates = sorted({i for i in ids if ids.count(i) > 1})
    if duplicates:
        raise EvalSetError(f"one judged answer per question, duplicates: {duplicates[:5]}")
    citations = [(c, a) for a in answers for c in a.citations]

    def rate(n: int, d: int) -> dict[str, Any]:
        return {"count": n, "of": d, "rate": (n / d) if d else None}

    def bucket(c: Citation, a: JudgedAnswer) -> str:
        served = a.served.get(c.chunk_id)
        if served is None:
            return "hallucinated"
        if served.source_id != c.source_id:
            return "source_mismatch"
        if c.chunk_id not in a.approved:
            return "unapproved"
        return "ok" if _provenance_ok(c, a) else "version_mismatch"

    buckets = [bucket(c, a) for c, a in citations]

    def supported_by_valid(a: JudgedAnswer) -> set[str]:
        return {c.chunk_id for c in a.citations if _provenance_ok(c, a)}

    def judged_support(a: JudgedAnswer) -> set[str]:
        return {chunk for cl in a.claims for chunk in cl.supported_by}

    accurate = sum(1 for c, a in citations if _provenance_ok(c, a) and c.chunk_id in judged_support(a))
    claim_rows = [(cl, a) for a in answers for cl in a.claims]
    unsupported = [(cl, a) for cl, a in claim_rows if not set(cl.supported_by) & supported_by_valid(a)]
    answers_with_claims = [a for a in answers if a.claims]
    answers_unsupported = {a.query_id for _, a in unsupported}
    return {
        "answers": len(answers),
        # (a) only: served for this question, same source, approved, same version
        "citation_provenance_accuracy": rate(buckets.count("ok"), len(citations)),
        # (a) and (b): the judge also accepted the chunk as support for a claim of this answer
        "citation_accuracy": rate(accurate, len(citations)),
        "hallucinated_citation_rate": rate(buckets.count("hallucinated"), len(citations)),
        "source_mismatch_rate": rate(buckets.count("source_mismatch"), len(citations)),
        "unapproved_citation_rate": rate(buckets.count("unapproved"), len(citations)),
        "version_mismatch_rate": rate(buckets.count("version_mismatch"), len(citations)),
        "groundedness": rate(len(claim_rows) - len(unsupported), len(claim_rows)),
        "unsupported_claim_rate": rate(len(unsupported), len(claim_rows)),
        "answers_with_unsupported_claim": rate(len(answers_unsupported), len(answers_with_claims)),
        "answers_without_citation": [a.query_id for a in answers if not a.citations],
    }
