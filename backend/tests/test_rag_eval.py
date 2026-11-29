"""Retrieval-eval metrics (rag_eval.py) on hand-built rankings — no database."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from rag_eval import EvalSetError, judge, load_eval_set, score  # noqa: E402


def _write(tmp_path, rows):
    path = tmp_path / "set.jsonl"
    path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows), encoding="utf-8")
    return path


def _q(id, *, group=None, split="dev", negative=False, expected=None, category="concept"):
    return {"id": id, "split": split, "group": group or id, "category": category, "intent": "explain",
            "question": f"q {id}", "negative": negative,
            "expected": [] if negative else (expected or [{"source_id": "s", "document_id": "d", "section_path": "A"}])}


def _chunk(section="A", source="s", doc="d", chunk="c"):
    return {"source_id": source, "document_id": doc, "section": section, "chunk_id": chunk}


def test_loader_rejects_leakage_duplicates_and_bad_labels(tmp_path):
    with pytest.raises(EvalSetError, match="two splits"):
        load_eval_set(_write(tmp_path, [_q("a", group="g"), _q("b", group="g", split="holdout")]))
    with pytest.raises(EvalSetError, match="duplicate"):
        load_eval_set(_write(tmp_path, [_q("a"), _q("a", group="x")]))
    with pytest.raises(EvalSetError, match="negative"):
        load_eval_set(_write(tmp_path, [{**_q("n", negative=True), "expected": [{"source_id": "s", "document_id": "d"}]}]))
    with pytest.raises(EvalSetError, match="positive"):
        load_eval_set(_write(tmp_path, [{**_q("p"), "expected": []}]))
    with pytest.raises(EvalSetError, match="split"):
        load_eval_set(_write(tmp_path, [_q("a", split="train")]))


def test_section_labels_match_the_section_and_its_subsections():
    rows = [_chunk("B"), _chunk("A > A.1")]
    from rag_eval import EvalQuery, Label
    query = EvalQuery("x", "dev", "g", "concept", "explain", "q", False, (Label("s", "d", "A"),))
    outcome = judge(query, rows, 5.0)
    assert outcome.first_rank == 2 and outcome.expected_found == 1


def test_chunk_id_labels_are_exact():
    from rag_eval import EvalQuery, Label
    query = EvalQuery("x", "dev", "g", "concept", "explain", "q", False, (Label("s", "d", None, ("c2",)),))
    assert judge(query, [_chunk(chunk="c1"), _chunk(chunk="c2")], 1.0).first_rank == 2


def test_metrics_hit_mrr_fpr_and_empty_rate(tmp_path):
    queries = load_eval_set(_write(tmp_path, [_q("p1"), _q("p2"), _q("p3"), _q("n1", negative=True, category="negative"),
                                              _q("n2", negative=True, category="negative")]))
    rankings = {"p1": [_chunk()], "p2": [_chunk("Z"), _chunk("Z"), _chunk()], "p3": [],
                "n1": [], "n2": [_chunk("Z")]}
    outcomes = [judge(q, rankings[q.id], float(i)) for i, q in enumerate(queries)]
    report = score(queries, outcomes)
    assert report["hit@1"] == {"count": 1, "of": 3, "rate": 1 / 3}
    assert report["hit@3"]["count"] == 2 and report["hit@5"]["count"] == 2
    assert report["mrr@10"] == pytest.approx((1 + 1 / 3) / 3)
    assert report["negative_fpr"] == {"count": 1, "of": 2, "rate": 0.5}
    assert report["empty_result_rate"]["count"] == 1
    assert sorted(report["failed_queries"]) == ["n2", "p3"]
    assert report["categories"]["negative"]["negative_false_positive"] == 1


def test_one_split_per_score(tmp_path):
    queries = load_eval_set(_write(tmp_path, [_q("a", split="dev"), _q("b", split="holdout")]))
    with pytest.raises(EvalSetError, match="one split"):
        score(queries, [judge(q, [], 0.0) for q in queries])


# -- precision@k, recall@k, f1@k, ndcg@k (L2 evaluation, 2026-11-27) ------------------------------

import math  # noqa: E402

from rag_eval import EvalQuery, Label, f1_at, ndcg_at, precision_at, recall_at  # noqa: E402

A, B, C = Label("s", "d", "A"), Label("s", "d", "B"), Label("s", "d", "C")


def _graded():
    # expected A and B, acceptable C; ranking: Z, A, A > A.1, C, B
    query = EvalQuery("g", "dev", "g", "concept", "explain", "q", False, (A, B), (C,))
    return judge(query, [_chunk("Z"), _chunk("A"), _chunk("A > A.1"), _chunk("C"), _chunk("B")], 1.0)


def test_precision_counts_relevant_chunks_over_k_and_never_rewards_a_short_list():
    o = _graded()
    assert o.relevant_ranks == (2, 3, 4, 5)
    assert [precision_at(o, k) for k in (1, 3, 5, 10)] == [0.0, 2 / 3, 4 / 5, 4 / 10]


def test_recall_counts_expected_labels_found_within_k():
    o = _graded()
    assert [recall_at(o, k) for k in (1, 3, 5, 10)] == [0.0, 0.5, 1.0, 1.0]


def test_f1_is_the_per_query_harmonic_mean():
    o = _graded()
    assert f1_at(o, 1) == 0.0
    assert f1_at(o, 3) == pytest.approx(4 / 7)
    assert f1_at(o, 5) == pytest.approx(8 / 9)


def test_ndcg_credits_each_label_once_with_graded_gains():
    o = _graded()
    ideal = 2 / math.log2(2) + 2 / math.log2(3) + 1 / math.log2(4)
    dcg5 = 2 / math.log2(3) + 1 / math.log2(5) + 2 / math.log2(6)  # A@2, C@4, B@5 (A > A.1 is not a 2nd credit)
    assert ndcg_at(o, 5) == pytest.approx(dcg5 / ideal)
    assert ndcg_at(o, 1) == 0.0
    perfect = judge(EvalQuery("p", "dev", "p", "concept", "explain", "q", False, (A, B), (C,)),
                    [_chunk("A"), _chunk("B"), _chunk("C")], 1.0)
    assert ndcg_at(perfect, 3) == pytest.approx(1.0)


def test_recall_at_5_no_longer_counts_a_label_found_at_rank_7():
    # Before: expected_found was measured in the top 8 and reused for every k, so recall@5 == recall@8.
    query = EvalQuery("r", "dev", "r", "concept", "explain", "q", False, (A,))
    o = judge(query, [_chunk("Z", chunk=f"z{i}") for i in range(6)] + [_chunk("A")], 1.0)
    report = score([query], [o])
    assert report["recall@5"] == 0.0 and report["recall@8"] == 1.0 and report["recall@10"] == 1.0


def test_score_reports_every_requested_cutoff_over_positives_only(tmp_path):
    queries = load_eval_set(_write(tmp_path, [_q("p1"), _q("n1", negative=True, category="negative")]))
    outcomes = [judge(queries[0], [_chunk()], 1.0), judge(queries[1], [_chunk("Z")], 1.0)]
    report = score(queries, outcomes)
    for k in (1, 3, 5, 10):
        assert f"precision@{k}" in report and f"f1@{k}" in report and f"ndcg@{k}" in report and f"recall@{k}" in report
    assert report["precision@1"] == 1.0 and report["precision@3"] == pytest.approx(1 / 3)
    assert report["ndcg@1"] == 1.0  # the negative query's false positive is not averaged in


def test_ndcg_never_exceeds_one_when_two_labels_match_the_same_chunk():
    # #109 review F1: a section label and its subsection label (or an acceptable label) can match one chunk;
    # before, both were credited at rank 1 and ndcg@1 was 2.0.
    sub = Label("s", "d", "A > A.1")
    both = judge(EvalQuery("o", "dev", "o", "concept", "explain", "q", False, (A, sub)), [_chunk("A > A.1")], 1.0)
    assert both.expected_first_ranks == (1, 1)  # recall keeps the per-label definition
    assert recall_at(both, 1) == 1.0
    for k in (1, 2, 3, 10):
        assert ndcg_at(both, k) <= 1.0 + 1e-12
    assert ndcg_at(both, 1) == pytest.approx(1.0)
    mixed = judge(EvalQuery("m", "dev", "m", "concept", "explain", "q", False, (A,), (sub,)), [_chunk("A > A.1")], 1.0)
    assert ndcg_at(mixed, 2) == pytest.approx(2 / (2 + 1 / math.log2(3)))
    # a second chunk lets the other label be credited at its own rank
    two = judge(EvalQuery("t", "dev", "t", "concept", "explain", "q", False, (A, sub)),
                [_chunk("A > A.1", chunk="c1"), _chunk("A > A.1", chunk="c2")], 1.0)
    assert ndcg_at(two, 2) == pytest.approx(1.0)  # two DISTINCT chunks of the subsection


def test_runner_default_top_k_covers_every_metric_cutoff():
    # #109 review F3: a default of 8 silently capped precision@10 at 0.8 and made recall@10 == recall@8.
    # (re-review N5: checked through the real argument parser, not the source text)
    from rag_eval import METRIC_KS, MRR_K, RECALL_KS
    from scripts.eval_retrieval import build_parser
    args = build_parser().parse_args(["--set", "x.jsonl", "--season-id", "s"])
    assert args.top_k >= max(METRIC_KS) and args.top_k >= max(RECALL_KS) and args.top_k >= MRR_K
    assert build_parser().parse_args(["--set", "x", "--season-id", "s", "--top-k", "8"]).top_k == 8


def test_a_run_limited_to_top_k_reports_no_cutoff_above_it(tmp_path):
    # re-review F3 (partial): an explicit --top-k 8 still emitted precision@10 / recall@10 as numbers.
    from rag_eval import cap_to_top_k
    queries = load_eval_set(_write(tmp_path, [_q("p1")]))
    report = cap_to_top_k(score(queries, [judge(queries[0], [_chunk(chunk=f"c{i}") for i in range(8)], 1.0)]), 8)
    for key in ("precision@10", "recall@10", "f1@10", "ndcg@10", "mrr@10"):
        assert report[key] is None and key in report["capped_by_top_k"]
    assert report["precision@5"] == 1.0 and report["recall@8"] == 1.0 and report["hit@8"]["count"] == 1
    assert cap_to_top_k(score(queries, [judge(queries[0], [_chunk()], 1.0)]), 10)["capped_by_top_k"] == []


def test_out_of_scope_questions_are_a_separate_abstention_set(tmp_path):
    # Round 14 protocol: OUT_OF_SCOPE belongs to the abstention benchmark, not to a positive retrieval set.
    oos = _q("o1", negative=True, category="out_of_scope")
    with pytest.raises(EvalSetError):
        load_eval_set(_write(tmp_path, [_q("p1"), oos]))
    with pytest.raises(EvalSetError):  # an out-of-scope question is always a negative
        load_eval_set(_write(tmp_path, [_q("o2", category="out_of_scope")]))
    abstention = load_eval_set(_write(tmp_path, [oos, _q("o3", negative=True, category="out_of_scope")]))
    report = score(abstention, [judge(abstention[0], [], 1.0), judge(abstention[1], [_chunk()], 1.0)])
    assert report["positives"] == 0 and report["negative_fpr"] == {"count": 1, "of": 2, "rate": 0.5}
    # no retrieval score from refusal probes (re-review F4: every retrieval metric, not two of them)
    for k in (1, 3, 5, 10):
        assert report[f"precision@{k}"] is None and report[f"f1@{k}"] is None and report[f"ndcg@{k}"] is None
    assert all(report[f"recall@{k}"] is None for k in (1, 3, 5, 8, 10)) and report["mrr@10"] is None
    assert report["hit@5"]["rate"] is None and report["empty_result_rate"]["rate"] is None
    assert report["failed_queries"] == ["o3"]  # the probe that returned a chunk
    # an in-corpus negative may still sit with positives (V1 plan)
    assert len(load_eval_set(_write(tmp_path, [_q("p2"), _q("n1", negative=True, category="negative")]))) == 2


def test_out_of_scope_spelling_variants_and_mixing_are_refused_everywhere(tmp_path):
    # re-review F1: case / space / hyphen variants are the same category
    for variant in ("OUT_OF_SCOPE", " out_of_scope ", "Out-Of-Scope", "out of scope"):
        with pytest.raises(EvalSetError):
            load_eval_set(_write(tmp_path, [_q("p1"), _q("o1", negative=True, category=variant)]))
    # re-review F2: an in-corpus negative does not belong to the abstention set either
    with pytest.raises(EvalSetError):
        load_eval_set(_write(tmp_path, [_q("o1", negative=True, category="out_of_scope"),
                                        _q("n1", negative=True, category="negative")]))
    # re-review F3: score() refuses a mix built by combining two loaded files
    pos = load_eval_set(_write(tmp_path, [_q("p1")]))
    oos = load_eval_set(_write(tmp_path, [_q("o1", negative=True, category="OUT-OF-SCOPE")]))
    with pytest.raises(EvalSetError):
        score(pos + oos, [judge(pos[0], [_chunk()], 1.0), judge(oos[0], [], 1.0)])


def test_a_duplicated_chunk_counts_once():
    # Round 13 edge case: the same chunk_id twice must not double precision or fill a second label's rank.
    sub = Label("s", "d", "A > A.1")
    o = judge(EvalQuery("dup", "dev", "dup", "concept", "explain", "q", False, (A, sub)),
              [_chunk("A > A.1", chunk="c1"), _chunk("A > A.1", chunk="c1"), _chunk("Z", chunk="z1")], 1.0)
    assert o.duplicate_ranks == (2,) and o.relevant_ranks == (1,) and o.returned == 3
    assert precision_at(o, 3) == pytest.approx(1 / 3)
    assert ndcg_at(o, 3) < 1.0  # the repeat cannot be credited to the second label
    assert recall_at(o, 3) == 1.0  # both labels do match the one distinct chunk


def test_a_versioned_label_does_not_match_another_version():
    # Round 13 edge case: a superseded (or newer) version of the same document is not the labelled evidence.
    v2 = Label("s", "d", "A", document_version="v2")
    query = EvalQuery("ver", "dev", "ver", "concept", "explain", "q", False, (v2,))
    old = {**_chunk("A", chunk="a-v1"), "document_version": "v1"}
    new = {**_chunk("A", chunk="a-v2"), "document_version": "v2"}
    o = judge(query, [old, new], 1.0)
    assert o.first_rank == 2 and o.relevant_ranks == (2,) and precision_at(o, 1) == 0.0
    assert judge(query, [old], 1.0).first_rank is None
    unversioned = judge(EvalQuery("u", "dev", "u", "concept", "explain", "q", False, (A,)), [old], 1.0)
    assert unversioned.first_rank == 1  # a label without a version keeps the old behaviour


def test_no_relevant_result_and_a_short_list_score_zero_not_none(tmp_path):
    queries = load_eval_set(_write(tmp_path, [_q("p1")]))
    nothing = score(queries, [judge(queries[0], [_chunk("Z")], 1.0)])
    assert nothing["precision@5"] == 0.0 and nothing["recall@5"] == 0.0 and nothing["ndcg@5"] == 0.0
    assert nothing["mrr@10"] == 0.0 and nothing["hit@1"]["count"] == 0 and nothing["failed_queries"] == ["p1"]
    empty = score(queries, [judge(queries[0], [], 1.0)])
    assert empty["empty_result_rate"]["count"] == 1 and empty["precision@1"] == 0.0


def test_ndcg_assignment_is_optimal_not_greedy():
    # re-review N3: greedily, label A took rank 1 (A > A.1) and A > A.1 then had nothing left: ndcg@2 < 1.
    sub = Label("s", "d", "A > A.1")
    o = judge(EvalQuery("n3", "dev", "n3", "concept", "explain", "q", False, (A, sub)),
              [_chunk("A > A.1"), _chunk("A")], 1.0)
    assert ndcg_at(o, 2) == pytest.approx(1.0)
    assert ndcg_at(o, 1) == pytest.approx(1.0)  # one label at rank 1 is the ideal for k = 1
    # an acceptable label must not take the only rank an expected label can use
    o2 = judge(EvalQuery("n3b", "dev", "n3b", "concept", "explain", "q", False, (sub,), (A,)),
               [_chunk("A > A.1"), _chunk("Z")], 1.0)
    assert ndcg_at(o2, 2) == pytest.approx(2 / (2 + 1 / math.log2(3)))


def test_validation_is_a_split_of_its_own_and_cannot_share_a_group_with_dev(tmp_path):
    queries = load_eval_set(_write(tmp_path, [_q("a", split="validation"), _q("b", split="validation")]))
    assert {q.split for q in queries} == {"validation"}
    with pytest.raises(EvalSetError):
        load_eval_set(_write(tmp_path, [_q("a", group="g"), _q("b", group="g", split="validation")]))
    with pytest.raises(EvalSetError):
        load_eval_set(_write(tmp_path, [_q("a", split="valid")]))


def test_the_same_question_cannot_appear_twice_under_another_id_or_group(tmp_path):
    """Round 16 D: question leakage (case, whitespace and Unicode form ignored), across or within splits."""
    dup = _q("b", group="g2", split="holdout")
    dup["question"] = "  Q   A "                                     # _q("a") asks "q a"
    with pytest.raises(EvalSetError, match="duplicates"):
        load_eval_set(_write(tmp_path, [_q("a"), dup]))


def test_unjudged_passages_are_reported_and_condensed_precision_drops_them(tmp_path):
    row = _q("a")
    row["judged_irrelevant"] = [{"source_id": "s", "document_id": "x"}]
    query = load_eval_set(_write(tmp_path, [row]))[0]
    ranked = [_chunk("A", chunk="c1"), _chunk(doc="x", chunk="c2"), _chunk(doc="never-judged", chunk="c3")]
    outcome = judge(query, ranked, 1.0)
    assert outcome.unjudged_ranks == (3,)
    from rag_eval import condensed_precision_at, unjudged_at
    assert unjudged_at(outcome, 3) == pytest.approx(1 / 3)
    assert condensed_precision_at(outcome, 3) == pytest.approx(1 / 3)  # judged list (c1, c2): 1 relevant / k
    assert condensed_precision_at(outcome, 1) == 1.0
    report = score([query], [outcome])
    assert report["unjudged@3"] == pytest.approx(1 / 3) and "condensed_precision@5" in report


def test_the_runner_refuses_a_holdout_run_without_the_frozen_configuration(tmp_path):
    """Round 16 D: no threshold / top-k tuning on HOLDOUT by re-running the runner with other options."""
    from rag_eval_framework import config_sha256
    from scripts.eval_retrieval import evaluate, run_config
    path = _write(tmp_path, [_q("a", split="holdout")])
    for frozen in (None, config_sha256(run_config(0.0, 8))):
        with pytest.raises(EvalSetError, match="frozen-config-sha256"):
            evaluate(reader=None, season_id="s", set_path=path, min_fused_score=0.2, top_k=10,
                     frozen_config_sha256=frozen)


def test_split_files_are_checked_against_each_other(tmp_path):
    from rag_eval import check_disjoint_splits
    dev = load_eval_set(_write(tmp_path, [_q("a", group="g1")]))
    (tmp_path / "h").mkdir()
    same_group = load_eval_set(_write(tmp_path / "h", [_q("b", group=" G1 ", split="holdout")]))
    with pytest.raises(EvalSetError, match="group"):
        check_disjoint_splits(dev, same_group)
    (tmp_path / "v").mkdir()
    same_question = _q("c", group="g3", split="validation")
    same_question["question"] = "Q A"
    with pytest.raises(EvalSetError, match="question"):
        check_disjoint_splits(dev, load_eval_set(_write(tmp_path / "v", [same_question])))
    (tmp_path / "ok").mkdir()
    check_disjoint_splits(dev, load_eval_set(_write(tmp_path / "ok", [_q("d", group="g4", split="holdout")])))


def test_ids_and_groups_are_compared_normalised_and_negatives_carry_no_label(tmp_path):
    with pytest.raises(EvalSetError, match="two splits"):
        load_eval_set(_write(tmp_path, [_q("a", group="G1"), _q("b", group=" g1 ", split="holdout")]))
    with pytest.raises(EvalSetError, match="duplicate id"):
        load_eval_set(_write(tmp_path, [_q("A1"), _q(" a1 ")]))
    neg = _q("n", negative=True)
    neg["acceptable"] = [{"source_id": "s", "document_id": "d"}]
    with pytest.raises(EvalSetError, match="negative"):
        load_eval_set(_write(tmp_path, [neg]))


def test_out_of_scope_category_collapses_repeated_separators():
    from rag_eval import is_out_of_scope
    assert all(is_out_of_scope(c) for c in ("out  of  scope", "OUT__OF--SCOPE", " out-of scope "))
    assert not is_out_of_scope("out of scopes")
