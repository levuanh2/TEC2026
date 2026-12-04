# Round 21 PDF parser regression and version impact

This is a local technical audit of the already merged `kn-pdf-2` parser (PR #30, `main` and
`integrate/rag-v15`). It does not register, ingest, approve, or re-index a real source. The new
regression fixture is generated at test time and is **not an agricultural authority**.

## Regression matrix

| Case | Evidence | Boundary |
|---|---|---|
| `1.` / `1.1` / `1.1.1`, repeated `1.` after a new chapter, page locator | `test_knowledge_pdf_round21_regression.py` | Supported when the `1.` title has the documented shape and sequence. Locator is a PDF page number, not a character span. |
| Sequential top-level sections across pages; numbered prose/list in body | `test_knowledge_pdf_sections.py` | Supported by document-context promotion; a list must not become a section. |
| Repeated header/footer | `test_knowledge_pipeline.py::test_repeated_pdf_headers_and_footers_are_removed_by_the_rule` | Supported for the documented repeated page-edge pattern (at least three pages). Other layouts require review. |
| Decimal, date, `kg/ha`, CH4/N2O/CO2e, Vietnamese diacritics | New regression fixture plus existing heading-shape tests | Preserved as text; the parser does not interpret units, chemistry, dates or scientific claims. |
| Title broken over two lines | New regression fixture | A one-word `1. Title` followed by a continuation is **not** promoted. Manual source review or an authorized curated Markdown transcription is needed. |
| Table-like text | `test_knowledge_pipeline.py::test_pdf_text_layer_pages_headings_and_tables` | Marked `table_uncertain`; cell relationships and reading order are not verified. Separate table extraction work is required for authoritative table claims. |
| Table of contents and multiple columns | No reliable structural guarantee in the current text-layer extractor | Treat extracted order/duplicate headings as review items before approval. Do not infer accurate section or citation context from a TOC or columns alone. |
| Image-only/insufficient text layer, encrypted or malformed PDF | `test_knowledge_pipeline.py` | `no_text_layer`, `encrypted`, or `malformed` refusal as applicable. A corrupt but long text layer can still pass the byte/length gate and must be caught in the human dry-run review. OCR is a separate workstream. |

## Same-fixture comparison, old and new

The synthetic three-page Vietnamese procedure from `test_knowledge_pdf_sections.py` was parsed by
the pre-change parser at `d1b35ab` and by the merged parser, both with **pypdf 6.19.0**, the same
normalizer, chunker, source/document/version IDs and no embedding or reranker. Windows Python
3.11, CPU, 30 warmed parse → normalize → chunk runs per parser; `tracemalloc` peak is from one
additional run. These timings are local diagnostic measurements, not a performance guarantee.

| Measure | `kn-pdf-1` | `kn-pdf-2` |
|---|---:|---:|
| PDF pages | 3 | 3 |
| Detected headings | 6 | 9 |
| Chunks | 6 | 8 |
| Chunk lengths, whitespace tokens | 8, 22, 13, 10, 57, 18 | 8, 22, 8, 10, 27, 9, 8, 18 |
| Median latency | 9.24 ms | 9.13 ms |
| Approximate p95 latency | 11.33 ms | 10.72 ms |
| `tracemalloc` peak | 246.4 KiB | 247.0 KiB |

The old parser put the harvest and straw paragraphs under `1.6. Phòng chống sinh vật gây hại` in
one chunk spanning pages 2–3. The new parser gives them their own `2.` and `3.` section paths and
page-2/page-3 chunks. Both retained page numbers, but the new section context matches the fixture's
authored structure. No expert-labelled corpus exists here, so this is **not** Precision@K,
Recall@K, citation correctness on real documents, or a claim of improved agricultural answers.

## Version, identity and safe re-index plan

- Source file bytes and `file_sha256` are unchanged by a parser upgrade. For this fixture,
  `normalized_sha256` changed from
  `45d7a0481976b2ccc2d477441237400006ca09a159c13828eca83c85150c1c04` to
  `1366388f4ededee2b93f1032e119408755a12ea763b2ceda5e08fa848928a734`.
- A changed heading changes `section_path`, chunk boundaries, `content_sha256`, and/or ordinal.
  `chunk_id` includes document version, section path, section ordinal and content hash. Unaffected
  chunks may keep IDs; changed chunks cannot reuse the old citation identity.
- `parser_version` is stored with each document. Re-running the same bytes with the same parser and
  metadata is `unchanged`; a `kn-pdf-1` → `kn-pdf-2` run against the **same document version** is
  refused as `pipeline_changed`. The pypdf-build-only exception requires identical normalized
  output and chunk layout; it does not exempt a parser-family change. The existing ingestion tests
  cover unchanged re-runs, old-family refusal, and preservation of approved/archived rows.
- The V1 ingestion path is lexical only: there is no embedding, vector index, or embedding cache to
  migrate there. For any later retrieval layer, treat changed chunk IDs as new evidence: rebuild
  the lexical index/derived representations for a **new document version**, invalidate caches or
  judgments keyed by old chunk IDs, and re-check citation page/section against the stored artifact.
  Do not remap old citations by text similarity or carry old expert approval to new content.
- Any real re-index requires an operator dry-run, source rights and artifact SHA check, human
  review of page/section/table output, a new `document_version`, and the normal approval gate.
  This audit runs no hosted SQL and changes no approved row.

## Real-document gate

PR #126 lists candidate Vietnamese agricultural sources, including an official rice-cultivation
PDF lead. Its rights, exact bytes, currentness, and passage-level applicability remain unverified.
No candidate was added to the corpus or benchmark here. The first-real-source gate in
`RAG_V1_INGESTION.md` §8 remains open: acquire a permitted artifact, record publisher/version/URL
and SHA-256, inspect page/heading/chunk/table/text quality and citation locators, then obtain the
required human approval. Until then, synthetic fixtures support parser mechanics only.
