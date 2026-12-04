"""L2 eval framework (rag_eval_framework.py): label provenance, method comparison, answer metrics.
Toy rankings only — no model, database or provider. Numbers here test the arithmetic, not a method."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from rag_eval import EvalSetError, load_eval_set  # noqa: E402
from rag_eval_framework import (  # noqa: E402
    DRAFT, VALIDATED, Citation, Claim, JudgedAnswer, ServedChunk, answer_metrics, compare_methods, file_sha256,
    label_status, load_provenance,
)


def _write(tmp_path, rows):
    path = tmp_path / "set.jsonl"
    path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows), encoding="utf-8")
    return path


def _row(id, **extra):
    return {"id": id, "split": "dev", "group": id, "category": "concept", "intent": "explain", "question": f"q {id}",
            "expected": [{"source_id": "s", "document_id": "d", "section_path": "A"}], **extra}


VALID = {"label_status": VALIDATED, "validated_by": ["expert-1", "expert-2"], "label_set_id": "rice-v1",
         "validated_at": "2026-12-01", "agreement_kappa": 0.72}
SHA = "0" * 64


def _chunk(section, chunk_id="c"):
    return {"source_id": "s", "document_id": "d", "section": section, "chunk_id": chunk_id}


def good(q):
    return [_chunk("A", "a1"), _chunk("B", "b1")]


def bad(q):
    return [_chunk("B", "b1"), _chunk("C", "c1")]


# -- provenance -------------------------------------------------------------------------------------

def test_a_row_without_status_is_a_draft_and_nothing_is_official(tmp_path):
    path = _write(tmp_path, [_row("q1"), _row("q2", **VALID)])
    status = label_status(load_eval_set(path), load_provenance(path))
    assert status == {"queries": 2, "expert_validated": 1, "official": False, "label_set_id": None,
                      "label_set_sha256": None, "status": DRAFT}


def test_validated_needs_two_named_experts_a_set_id_a_date_and_agreement(tmp_path):
    for missing in ("validated_by", "label_set_id", "validated_at", "agreement_kappa"):
        row = _row("q1", **{k: v for k, v in VALID.items() if k != missing})
        with pytest.raises(EvalSetError):
            load_provenance(_write(tmp_path, [row]))
    with pytest.raises(EvalSetError):
        load_provenance(_write(tmp_path, [_row("q1", label_status="approved_by_model")]))


def test_malformed_provenance_is_refused_not_coerced(tmp_path):
    # #109 review F5: a string validated_by was iterated per character; blanks and duplicates passed.
    bad_rows = [
        {**VALID, "validated_by": "expert-1"},                  # not a list
        {**VALID, "validated_by": ["expert-1"]},                # one expert, the panel needs two
        {**VALID, "validated_by": ["expert-1", " expert-1 "]},  # the same name twice
        {**VALID, "validated_by": ["expert-1", "  "]},          # a blank name
        {**VALID, "label_set_id": "  "},
        {**VALID, "validated_at": " "},
        {**VALID, "agreement_kappa": 0.59},                     # below the §D4 threshold
        {**VALID, "agreement_kappa": "0.8"},
        {**VALID, "agreement_kappa": True},
        {**VALID, "agreement_kappa": float("nan")},             # re-review N2: NaN < 0.6 is False
        {**VALID, "agreement_kappa": 1.5},                      # outside [-1, 1]
        {"validated_by": ""},                                    # re-review N4: a falsy non-list on a draft row
        {"validated_by": 0},
    ]
    for extra in bad_rows:
        with pytest.raises(EvalSetError):
            load_provenance(_write(tmp_path, [_row("q1", **extra)]))
    with pytest.raises(EvalSetError):
        load_provenance(_write(tmp_path, [_row("q1", **VALID), _row("q1", **VALID)]))


def test_two_label_sets_in_one_split_are_not_official(tmp_path):
    path = _write(tmp_path, [_row("q1", **VALID), _row("q2", **{**VALID, "label_set_id": "rice-v2"})])
    assert label_status(load_eval_set(path), load_provenance(path), SHA)["official"] is False


def test_an_official_status_names_the_exact_label_file_hash(tmp_path):
    path = _write(tmp_path, [_row("q1", **VALID)])
    queries, prov = load_eval_set(path), load_provenance(path)
    assert label_status(queries, prov)["official"] is False            # no hash: not official
    assert label_status(queries, prov, "not-a-hash")["official"] is False
    status = label_status(queries, prov, file_sha256(path))
    assert status["official"] is True and status["label_set_sha256"] == file_sha256(path)


# -- method comparison --------------------------------------------------------------------------------

def test_draft_labels_score_every_method_but_name_no_winner(tmp_path):
    path = _write(tmp_path, [_row("q1"), _row("q2")])
    out = compare_methods(load_eval_set(path), {"lexical": good, "dense": bad, "rerank": None}, load_provenance(path))
    assert out["methods"]["lexical"]["mrr@10"] == 1.0 and out["methods"]["dense"]["mrr@10"] == 0.0
    assert out["methods"]["rerank"] == {"not_run": "retriever not configured"}
    assert out["best_by_metric"] is None and out["conclusion"].startswith("NO CONCLUSION")


def _official(tmp_path, n=2, **extra):
    path = _write(tmp_path, [_row(f"q{i}", **{**VALID, **extra}) for i in range(1, n + 1)])
    return load_eval_set(path), load_provenance(path), file_sha256(path)


def test_official_labels_apply_the_adr_rule_against_the_baseline(tmp_path):
    queries, prov, sha = _official(tmp_path)
    out = compare_methods(queries, {"lexical": bad, "dense": good}, prov, set_sha256=sha)
    assert out["label_status"]["official"] is True and out["label_status"]["label_set_sha256"] == sha
    assert out["best_by_metric"]["mrr@10"] == ["dense"] and out["best_by_metric"]["hit@5"] == ["dense"]
    assert out["decision"]["dense"]["replaces_baseline"] is True
    assert out["conclusion"].endswith("['dense']; selected 'dense'") and out["selected"] == "dense"
    assert out["methods"]["lexical"]["latency_ms"]["p50"] is not None


def test_a_better_score_below_the_adr_margin_keeps_the_baseline(tmp_path):
    # #109 review F4: strict max named a winner for any improvement; the ADR needs >= 0.05 absolute.
    queries, prov, sha = _official(tmp_path, n=1)

    def rank2(q):  # mrr 0.5
        return [_chunk("B", "b1"), _chunk("A", "a1")]

    def rank2_too(q):  # same mrr: improvement 0
        return [_chunk("C", "c1"), _chunk("A", "a1")]

    out = compare_methods(queries, {"lexical": rank2, "dense": rank2_too}, prov, set_sha256=sha)
    assert out["decision"]["dense"]["replaces_baseline"] is False
    assert out["conclusion"].startswith("keep 'lexical'")


def test_a_category_losing_two_queries_blocks_the_candidate(tmp_path):
    # protocol V2: only cells with >= 10 queries are compared (here both are)
    rows = ([_row(f"c{i}", category="concept", **VALID) for i in range(10)]
            + [_row(f"p{i}", category="procedure", **VALID) for i in range(30)])
    path = _write(tmp_path, rows)
    queries, prov, sha = load_eval_set(path), load_provenance(path), file_sha256(path)

    def dense(q):  # loses both concept queries, wins all procedure ones
        return good(q) if q.category == "procedure" else bad(q)

    def lexical(q):  # wins the concept ones only
        return good(q) if q.category == "concept" else bad(q)

    out = compare_methods(queries, {"lexical": lexical, "dense": dense}, prov, set_sha256=sha)
    assert out["decision"]["dense"]["improvement"] > 0.05
    assert out["decision"]["dense"]["category_losses"] == {"concept": 10}
    assert out["decision"]["dense"]["replaces_baseline"] is False


FROZEN = {"method": "lexical", "rpc": "match_knowledge_chunks_lexical", "top_k": 8}


def test_holdout_scores_one_frozen_configuration_and_never_selects(tmp_path):
    from rag_eval_framework import config_sha256
    queries, prov, sha = _official(tmp_path, split="holdout")
    with pytest.raises(EvalSetError):
        compare_methods(queries, {"lexical": good, "dense": bad}, prov, set_sha256=sha)
    out = compare_methods(queries, {"lexical": good, "dense": None}, prov, set_sha256=sha,
                          configs={"lexical": FROZEN}, frozen_config_sha256=config_sha256(FROZEN))
    assert out["frozen_config_sha256"] == config_sha256(FROZEN)
    assert out["decision"] is None and out["best_by_metric"] is None
    assert out["conclusion"].startswith("NO CONCLUSION: methods are chosen on DEV or VALIDATION only")


def test_validation_chooses_between_tuned_configurations_with_the_same_rule(tmp_path):
    queries, prov, sha = _official(tmp_path, split="validation")
    out = compare_methods(queries, {"lexical": bad, "dense": good}, prov, set_sha256=sha)
    assert out["decision"]["dense"]["replaces_baseline"] is True and out["selected"] == "dense"


def test_validation_labels_that_are_drafts_still_give_no_conclusion(tmp_path):
    path = _write(tmp_path, [_row("q1", split="validation"), _row("q2", split="validation")])
    out = compare_methods(load_eval_set(path), {"lexical": bad, "dense": good}, load_provenance(path),
                          set_sha256=file_sha256(path))
    assert out["decision"] is None and "not expert-validated" in out["conclusion"]


def test_too_few_methods_or_no_queries_give_no_conclusion(tmp_path):
    queries, prov, sha = _official(tmp_path)
    out = compare_methods(queries, {"lexical": good, "dense": None}, prov, set_sha256=sha)
    assert out["decision"] is None and "needs the baseline" in out["conclusion"]
    out = compare_methods(queries, {"dense": good, "hybrid": bad}, prov, set_sha256=sha)
    assert out["decision"] is None and "needs the baseline" in out["conclusion"]
    out = compare_methods([], {"lexical": good}, {})
    assert out["conclusion"] == "NO CONCLUSION: no queries" and out["methods"]["lexical"] == {"not_run": "no queries"}
    with pytest.raises(EvalSetError):
        compare_methods(queries, {"lexical": good}, prov, set_sha256=sha, primary_metric="ndcg@10")


# -- answer metrics ---------------------------------------------------------------------------------------

SERVED = {"a1": ServedChunk("s", "v1"), "b1": ServedChunk("s", "v1"), "x9": ServedChunk("s", "v1")}


def _answer(citations, claims=(), served=None, approved=("a1", "b1"), judged_by="expert-1", query_id="q1"):
    return JudgedAnswer(query_id, tuple(citations), served if served is not None else SERVED,
                        frozenset(approved), tuple(claims), judged_by)


def test_citation_provenance_counts_only_served_same_source_approved_current_chunks():
    out = answer_metrics([_answer([
        Citation("s", "a1", "v1"),      # ok
        Citation("s", "zz", "v1"),      # never served: hallucinated
        Citation("s", "x9", "v1"),      # served but not approved
        Citation("s", "b1", "v0"),      # approved, old version
        Citation("other", "a1", "v1"),  # right chunk id, wrong source (F2)
        Citation("s", "b1", None),      # no version: cannot be checked (F2)
    ])])
    assert out["citation_provenance_accuracy"] == {"count": 1, "of": 6, "rate": 1 / 6}
    assert out["hallucinated_citation_rate"]["count"] == 1
    assert out["unapproved_citation_rate"]["count"] == 1
    assert out["source_mismatch_rate"]["count"] == 1
    assert out["version_mismatch_rate"]["count"] == 2


def test_a_served_chunk_of_unknown_version_is_a_mismatch_not_a_pass():
    out = answer_metrics([_answer([Citation("s", "a1", "v0")], served={"a1": ServedChunk("s", None)})])
    assert out["citation_provenance_accuracy"]["count"] == 0 and out["version_mismatch_rate"]["count"] == 1


def test_citation_accuracy_also_needs_the_judge_to_accept_the_chunk_as_support():
    # #109 review F2 (spec (b)): an unrelated approved + served citation is not an accurate citation.
    out = answer_metrics([_answer([Citation("s", "a1", "v1"), Citation("s", "b1", "v1")],
                                  claims=[Claim("k1", ("a1",)), Claim("k2", ())])])
    assert out["citation_provenance_accuracy"]["count"] == 2
    assert out["citation_accuracy"] == {"count": 1, "of": 2, "rate": 0.5}
    assert out["groundedness"] == {"count": 1, "of": 2, "rate": 0.5}
    assert out["answers_with_unsupported_claim"] == {"count": 1, "of": 1, "rate": 1.0}


def test_a_claim_is_supported_only_by_a_valid_citation_the_judge_accepted():
    out = answer_metrics([_answer(
        [Citation("s", "a1", "v1"), Citation("s", "x9", "v1")],
        claims=[Claim("k1", ("a1",)),      # supported by a valid citation
                Claim("k2", ("x9",)),      # "supported" only by an unapproved chunk
                Claim("k3", ()),           # judge found no support
                Claim("k4", ("b1",))])])   # b1 supports it but was not cited
    assert out["unsupported_claim_rate"] == {"count": 3, "of": 4, "rate": 0.75}


def test_unjudged_answers_are_refused_and_empty_inputs_give_no_rate():
    for judge_name in (None, "", "   "):
        with pytest.raises(EvalSetError):
            answer_metrics([_answer([], judged_by=judge_name)])
    with pytest.raises(EvalSetError):  # one judged answer per question (F5)
        answer_metrics([_answer([]), _answer([])])
    out = answer_metrics([_answer([])])
    assert out["citation_accuracy"]["rate"] is None and out["unsupported_claim_rate"]["rate"] is None
    assert out["answers_without_citation"] == ["q1"]


def test_holdout_needs_the_configuration_frozen_on_validation(tmp_path):
    """Round 16 D: a holdout run names the frozen configuration by hash; another configuration is refused."""
    from rag_eval_framework import config_sha256
    queries, prov, sha = _official(tmp_path, split="holdout")
    for kwargs in ({}, {"configs": {"lexical": FROZEN}}, {"frozen_config_sha256": config_sha256(FROZEN)},
                   {"configs": {"lexical": {**FROZEN, "top_k": 10}}, "frozen_config_sha256": config_sha256(FROZEN)}):
        with pytest.raises(EvalSetError, match="frozen on VALIDATION"):
            compare_methods(queries, {"lexical": good}, prov, set_sha256=sha, **kwargs)
    assert config_sha256({"b": 1, "a": 2}) == config_sha256({"a": 2, "b": 1})


# -- Round 16 (agy review of #113) ------------------------------------------------------------------

def _official_rows(tmp_path, rows):
    path = _write(tmp_path, rows)
    return load_eval_set(path), load_provenance(path), file_sha256(path)


def test_a_cell_below_ten_queries_is_shown_but_never_compared(tmp_path):
    rows = ([_row(f"c{i}", category="concept", **VALID) for i in range(2)]
            + [_row(f"p{i}", category="procedure", **VALID) for i in range(30)])
    queries, prov, sha = _official_rows(tmp_path, rows)
    dense = lambda q: good(q) if q.category == "procedure" else bad(q)    # noqa: E731
    lexical = lambda q: good(q) if q.category == "concept" else bad(q)    # noqa: E731
    d = compare_methods(queries, {"lexical": lexical, "dense": dense}, prov, set_sha256=sha)["decision"]["dense"]
    assert d["small_cells_not_compared"] == ["concept"] and d["category_losses"] == {}
    assert d["replaces_baseline"] is True


def test_an_improvement_whose_paired_interval_includes_zero_keeps_the_baseline(tmp_path):
    queries, prov, sha = _official_rows(tmp_path, [_row(f"q{i:02d}", **VALID) for i in range(20)])
    lexical = lambda q: good(q) if q.id < "q10" else bad(q)                # noqa: E731
    dense = lambda q: good(q) if q.id < "q12" else bad(q)                  # noqa: E731  (+2 of 20 = +0.10)
    d = compare_methods(queries, {"lexical": lexical, "dense": dense}, prov, set_sha256=sha)["decision"]["dense"]
    assert d["improvement"] >= 0.05 and d["ci95"][0] <= 0 and d["replaces_baseline"] is False
    assert "interval" in d["reason"]


def test_several_winners_give_one_deterministic_selection(tmp_path):
    from rag_eval_framework import config_sha256
    queries, prov, sha = _official_rows(tmp_path, [_row(f"q{i:02d}", **VALID) for i in range(20)])
    medium = lambda q: [_chunk("B", "b1"), _chunk("A", "a1")]               # noqa: E731  (rr 0.5)
    configs = {"lexical": {"m": "lexical"}, "dense": {"m": "dense"}, "hybrid": {"m": "hybrid"}}
    out = compare_methods(queries, {"lexical": bad, "hybrid": medium, "dense": good}, prov, set_sha256=sha,
                          configs=configs)
    assert sorted(n for n, d in out["decision"].items() if d["replaces_baseline"]) == ["dense", "hybrid"]
    assert out["selected"] == "dense" and out["selected_config_sha256"] == config_sha256(configs["dense"])


def test_an_out_of_scope_set_never_chooses_a_retrieval_method(tmp_path):
    rows = [_row(f"o{i}", category="out_of_scope", negative=True, expected=[], **VALID) for i in range(3)]
    queries, prov, sha = _official_rows(tmp_path, rows)
    with pytest.raises(EvalSetError, match="out-of-scope"):
        compare_methods(queries, {"lexical": bad, "dense": good}, prov, set_sha256=sha)
