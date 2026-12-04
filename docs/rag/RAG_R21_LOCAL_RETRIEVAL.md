# Round 21 — local retrieval research harness

This branch targets `integrate/rag-v15` and does not wire a new answer path or deploy anything. `backend/scripts/local_rag_retrieval.py` is a pure local comparison harness. It reuses the existing versioned `knowledge.normalize` and `knowledge.chunking` stages. No corpus document is added. It remains in the offline scripts boundary; the app and frozen knowledge module inventory are unchanged.

`backend/scripts/` is a CI-guarded path. A follow-up commit records the required
`CI-Policy-Change` review reason: the executable script is offline-only, reads caller-supplied
fixtures, and does not alter CI jobs, production routing, source approval, or hosted data.

## Capabilities exercised

| Stage | Local implementation | Boundary |
|---|---|---|
| Preprocessing and chunking | Existing normalizer and section-aware chunker | Caller-supplied parsed document only |
| BM25 | Okapi k1=1.2, b=0.75 | Deterministic lexical baseline |
| Dense | Cosine on a caller-supplied encoder | No model download or provider call |
| Hybrid | Reciprocal rank fusion, k=60 | Only eligible chunk IDs |
| Rerank | Deterministic query/body overlap | Research baseline, not learned reranking |
| Metadata | Crop, region, tenant, approval, rights, effective window | Filters before either retriever; missing date fails closed |
| Citation | Exact source/chunk/version membership | Claim support still needs independent review |
| Conflict | Declared same-key differing-value pairs | Review candidates, never scientific verdicts |
| Abstention | No evidence, too few sources, or declared conflict | No generated answer |

The existing production RAG path already has tenant isolation, citation, integrity and approval gates. This harness does **not** replace those gates. Synthetic fixtures verify implementation behavior only: `python -m pytest tests/test_rag_local_retrieval.py -q` reported 4 passed. No precision, recall, F1 or scientific recommendation claim follows from them.

Next experiment: supply a pinned local embedding model whose license and artifact hash are recorded, compare against BM25 using the expert-validated DEV set from #113, freeze the method before VALIDATION, and reserve HOLDOUT for a final independent run. Until rights and expert labels exist, no corpus ingest or production wiring is permitted.
