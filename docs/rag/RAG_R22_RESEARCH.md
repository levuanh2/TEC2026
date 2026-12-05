# Round 22: rice source and local retrieval research

Date: 2026-12-05. This is a local research artifact. It does not register a production source, ingest to hosted, or grant expert approval.

## Source register and rights

`RAG_R22_SOURCE_REGISTER.csv` starts with the nine #126 leads and adds one Vietnamese university article. The nine #126 leads remain `RIGHTS_UNCLEAR` or `SOURCE_CANDIDATE`: a public URL does not establish copying, storage, embedding, or retrieval rights. Publication years inferred from URL paths are provisional. No PDF from those nine was downloaded for this work.

R22-10 is the 2020 VNU-HCM journal article “Nghiên cứu đề xuất mô hình sinh thái tích hợp hướng đến không phát thải cho cụm hộ có sinh kế chính là trồng lúa tại khu vực Đồng bằng sông Cửu Long”, DOI 10.32508/stdjsee.v4i2.545. [The publisher PDF](https://ees.vnuhcmjournal.com.vn/index.php/ees/article/download/545/898) itself identifies a Creative Commons Attribution 4.0 International license. Local research copying, text extraction, embedding experiments, and retrieval with attribution are covered by that license for the article's own material. Third-party figures or material with separate credits need separate checks. License clearance is a rights assessment, not agronomic or source-version approval. Status: `RIGHTS_CLEARED`, **not** `APPROVED_FOR_INGESTION`.

The local PDF is 2,412,667 bytes; SHA-256 `8b61af97df93ad1c52141312d0646748025f7cd0ada3a2bf075996ae9bf0b959`. It is kept in an ignored local `.tmp` directory and is not committed. Re-acquisition must verify the exact SHA before reproducing the measurements.

## Real document parser check

`kn-pdf-2+pypdf-6.13.3`, `kn-normalize-1`, and `kn-chunk-1` produced 14 pages with text, 158 blocks (98 paragraphs, 15 headings, 45 lists), and 44 chunks. Every page appears in the chunk page locators; the normalized SHA-256 is `e7d415056f1952b4359000fde6740c233db6993d5ea43771d22d694cc5112cae`. Chunk target is 300 whitespace tokens, max 450, with only the existing sentence overlap rule. No parser or content change was made; this local research identity is `R22-10/rice-integrated-ecology@2020-local-v1`.

The PDF has two-column layout. The parser emitted zero `table_uncertain` flags, which **does not** prove its tables or reading order are correct. A human must inspect page 1, the method/results transition, every table, footnotes, and the page cited by each candidate passage before `READY_FOR_EXPERT_REVIEW`. The article is a regional research case study, not a general farming manual. No result is a Carbon Engine factor.

The **first real local research corpus** is the ignored `.tmp/r22_10_corpus.jsonl`: 44 rows with source/document/version IDs, exact chunk ID and content hash, section path, page range, token count, and extracted content. It is 81,228 bytes; SHA-256 `1a7a2bb4534ade4b0c1eae95e251d2e849362309a0643d2c9a925d4b5ec8ffb0`. It stays local because layout and third-party material have not been manually checked. It has no approval status. Recreating it from the PDF requires the recorded parser/normalizer/chunker versions and source IDs; a changed version or content needs a new `document_version` and does not inherit any earlier approval.

## Question artifact

`RAG_R22_RICE_QUESTIONS.csv` contains **30 actual Vietnamese rice questions**, all AI-assisted `DRAFT`, all in DEV. Each has an immutable ID, separate question group, source-family lead, topic, intent and difficulty. Questions R22-RICE-001 to 020 are drafting leads from the titles/topics of #126 sources whose rights remain unresolved; they are **not** evidence that those sources answer them. Questions 021 to 030 are research questions tied to R22-10; no relevance judgment is attached. No source text was reproduced in the question file.

The #127 allocation remains the target: 150 DEV, 50 VALIDATION and 50 HOLDOUT across five 50-question groups. VALIDATION and HOLDOUT need separately authored and frozen question groups. This author has seen DEV retriever output, so the untouched HOLDOUT should be authored or reviewed independently. The existing pilot 13 questions/110 candidate passages remains exploratory and separate.

Before freezing any split: normalize Unicode NFC, case, whitespace and Vietnamese diacritics; reject exact duplicates across splits; cluster paraphrases and semantic near-duplicates into one `question_group_id`; review source-family and answer-span overlap across splits. A source family may be searchable for all splits, but copied question templates or answer-bearing spans must be flagged. Record author exposure and hash exact question bytes. Never tune on HOLDOUT.

## Local retrieval experiment

The #125 harness was used from its PR worktree against **only** the 44 rights-cleared R22-10 chunks. Ten questions (R22-RICE-021 to 030), 100 BM25 calls, Windows Python 3.11 CPU: 15.44 ms/call mean in this run; peak Python-traced allocation 900,157 bytes; 63,589 UTF-8 bytes of chunk content; ten queries returned at least one hit; top-three chunk IDs were stable over three repeat checks. This is diagnostic latency and deterministic behavior, not relevance quality or a resident RAM/index measurement. All chunks retain the actual document-version identity and page locators.

Dense, hybrid RRF, and hybrid plus rerank were **not run on this real corpus**: this environment has no pinned local retrieval embedding artifact with recorded license/version/hash. The #125 deterministic overlap reranker is not a trained reranker. Synthetic fixtures in #125 establish code behavior only. There is no expert-validated relevance set, so Precision@K, Recall@K, F1, nDCG, MRR and scientific accuracy are **not reported**. Similarity scores are ranking signals only.

## Expert annotation packet and adjudication

For every question, show crop, region, season/stage context and candidate chunks in randomized order. Hide method and score. Display source title, issuer, document version, license status, exact PDF page, section path and artifact hash. Only rights-cleared versions may enter this packet.

Each of two qualified reviewers independently records: `UNREVIEWED`, `INSUFFICIENT_INFORMATION`, or relevance grade 0 (irrelevant), 1 (useful partial context), 2 (direct answer). Record separately whether the passage directly answers the question, whether application conditions match, whether it conflicts with another source or is outdated, and whether the citation page/section points to the supporting text. Record the sentence/table cell, explanation, reviewer identity and qualification reference, conflict of interest, timestamp and confidence. `UNREVIEWED` is never converted to grade 0.

An adjudicator reviews all grade disagreements, especially 0 versus 2, without seeing model identity. The adjudication record preserves both original grades, the resolved grade and a reason. Topic Cohen's kappa below 0.6 triggers a reviewer re-brief and re-label under #127. Retrieval metrics may be computed only after a frozen corpus/configuration and a hashed, expert-validated label set with adequate judged candidate coverage. Missing judgments and unjudged possible positives cannot be silently counted as irrelevant.

## Open gates

1. Owner decides the allowed intended use of CC BY 4.0 content and supplies attribution format; source custodian checks third-party elements and version/currentness.
2. Agronomy experts inspect the two-column extraction and application conditions, then independently label passages. No expert decision has been simulated.
3. A licensed, pinned local Vietnamese-capable embedding model and reranker are needed for the remaining configurations. Record model files, SHA-256, hardware, RAM and index size before comparison.
4. The other crop groups and the independent VALIDATION/HOLDOUT questions remain to be authored.
