"""Synthetic fixtures test mechanics only; no scientific quality claim."""

from dataclasses import replace
from datetime import date

import pytest

from knowledge.models import Block, ParsedDocument
from recommendation.rag.local_retrieval import (
    Filter, abstain, bm25, conflict_candidates, dense, hybrid, prepare, search,
    verify_citations,
)


def _part(key: str, text: str, **changes):
    parsed = ParsedDocument("markdown", "test", (Block("paragraph", text),))
    item = prepare(parsed, source_id=key, document_id=key,
                   document_version="v1", crop="rice", region="all")[0]
    return replace(item, approved=True, rights_cleared=True, **changes)


def test_preprocessing_reuses_versioned_normalizer_and_chunker():
    parsed = ParsedDocument("markdown", "test", (
        Block("heading", "Tưới tiêu", level=1),
        Block("paragraph", "Lúa cần\n ghi nước.", level=0),
    ))
    parts = prepare(parsed, source_id="test-a", document_id="guide-a",
                    document_version="v1", crop="rice", region="all")
    assert len(parts) == 1
    assert parts[0].content == "Lúa cần ghi nước."
    assert not parts[0].approved and not parts[0].rights_cleared


def test_scope_rights_and_effective_date_filter_before_both_retrievers():
    allowed = _part("safe", "ghi nước tưới cho lúa")
    no_rights = replace(_part("no-rights", "ghi nước tưới cho lúa"), rights_cleared=False)
    other_tenant = _part("other", "ghi nước tưới cho lúa", visibility="tenant", organization_id="org-b")
    expired = _part("old", "ghi nước tưới cho lúa", effective_to=date(2020, 1, 1))
    scope = Filter("rice", "vn", "org-a", date(2026, 12, 4))
    assert [p.source_id for p in search("nước lúa", [allowed, no_rights, other_tenant, expired], scope)] == ["safe"]
    assert search("nước lúa", [allowed], Filter("rice", "vn")) == ()


def test_bm25_dense_hybrid_and_reranking_are_local_and_deterministic():
    water = _part("water", "nước tưới lúa")
    pest = _part("pest", "sâu bệnh lúa")
    lexical = bm25("nước tưới", [water, pest])
    assert set(lexical) == {water.chunk_id}

    def local_encoder(text):
        return (1.0, 0.0) if "nước" in text else (0.0, 1.0)

    semantic = dense("nước", [water, pest], local_encoder)
    assert set(semantic) == {water.chunk_id}
    assert list(hybrid(lexical, semantic)) == [water.chunk_id]
    found = search("nước", [water, pest], Filter("rice", "vn", today=date(2026, 12, 4)),
                   encoder=local_encoder)
    assert [p.chunk_id for p in found] == [water.chunk_id]
    with pytest.raises(ValueError, match="invalid query embedding"):
        dense("nước", [water], lambda _: (float("nan"),))


def test_citation_and_conflict_gates_abstain_without_auto_approval():
    first = _part("first", "nước tưới", claim_key="water|days", claim_value="3")
    second = _part("second", "nước tưới", claim_key="water|days", claim_value="5")
    assert verify_citations([(first.source_id, first.chunk_id, "v1")], [first])
    assert not verify_citations([(first.source_id, first.chunk_id, "v2")], [first])
    assert not verify_citations([(first.source_id, first.chunk_id, "v1")]*2, [first])
    assert conflict_candidates([first, second]) == ((first.chunk_id, second.chunk_id),)
    assert abstain([first, second])
    assert abstain([])
    assert not abstain([first])
