# Round 21 — 250-question RAG evaluation preparation

Status: **protocol and annotation preparation only**. Framework #113 is merged into `integrate/rag-v15` (`backend/rag_eval_framework.py`). The handed-off pilot contains 13 questions and 110 candidate passages; keep its exact bytes and identifiers as a separate pilot artifact. It is not part of the official 250 until provenance and rights are checked. No expert relevance labels or retrieval metrics are produced here.

## Allocation and freeze

| Topic | DEV | VALIDATION | HOLDOUT | Total |
|---|---:|---:|---:|---:|
| Lúa | 30 | 10 | 10 | 50 |
| Rau màu | 30 | 10 | 10 | 50 |
| Cây ăn trái | 30 | 10 | 10 | 50 |
| Cây công nghiệp | 30 | 10 | 10 | 50 |
| Ngoài phạm vi | 30 | 10 | 10 | 50 |
| **Total** | **150** | **50** | **50** | **250** |

Each crop topic should cover cultivation, soil/nutrition, irrigation, fertilizer, pests, residues and emissions where the authorized corpus actually supports them. An unsupported topic can remain a negative question; never invent a passage to make a positive. Include regional and crop-stage qualifiers, paraphrases, diacritic variants and questions that cannot be answered from the available evidence. The out-of-scope group should include livestock, aquaculture, medical/financial advice, weather prediction, third-party tenant data and prompt injection attempts. These are design targets, not an assertion that questions or labels already exist.

Freeze question wording, `question_group_id`, intended topic, source-family relationship and split before tuning retrieval. Give each item an immutable ID; a substantive edit creates a new version. The same author may write DEV and VALIDATION, but HOLDOUT should be written or reviewed by someone who has not seen the retriever output or gate phrase lists. Record author and exposure history. Hash the exact JSONL bytes and the retrieval configuration before each evaluation.

## Leakage gates

1. Assign a `question_group_id` to paraphrases, typo variants, translated versions and multi-turn variants of one information need. One group belongs to exactly one split. The existing `rag_eval.load_eval_set` group check is the executable gate.
2. Assign `source_family_id` to editions, mirrors, translations, annexes and documents whose answer-bearing passages substantially overlap. Record the source IDs and page/span used to author each question. A source family can be in the searchable corpus for all splits, but its **question-generation templates and answer-bearing spans** should not be copied into multiple split groups. Flag exceptions for expert review; never silently count near-duplicates as independent questions.
3. Before freezing, normalize question text for case, whitespace and Vietnamese diacritics and check exact and near-duplicate clusters across splits. Review semantic near-duplicates manually. Keep a manifest of any previously seen benchmark, developer fixture or R3/holdout question; do not promote a tuned regression case to untouched HOLDOUT.
4. The pilot 13/110 is exploratory DEV material only after rights/provenance review. It must not be used as the independent HOLDOUT or as evidence of model quality. Synthetic fixture passages can test code mechanics but never be graded as authorized agricultural evidence.
5. After any corpus edition or chunk-ID change, mark affected judgments invalid and re-label; do not remap chunk IDs by text similarity without reviewer sign-off.

## Annotation packet for each expert

Show the question, crop/region/stage context and candidate passages in randomized order. Hide retrieval method, score and existing labels. Include exact source title/version/page/section and a link to the approved artifact; exclude documents with unresolved rights. Two named qualified experts independently label every candidate:

| Grade | Meaning | Required note |
|---|---|---|
| 2 — expected | Directly answers the question under stated crop, region, stage and effective date | Name the supporting sentence/table cell and any condition |
| 1 — acceptable | Useful context or partial answer, insufficient alone | State what is missing |
| 0 — not relevant | Does not support the requested claim, wrong crop/scope/version, or contradicted | State the mismatch or conflict |

Also record `answerable` / `not_answerable_in_corpus`, missing relevant passages by document/page/span, confidence, reviewer identity/qualification reference, time, date and conflict of interest. The adjudicator records reasons for grade 2-vs-0 disagreements. Follow the existing D4 rule: topic Cohen's κ below 0.6 triggers re-brief and re-label, never a published result. Only an expert-validated, hashed label set may produce official Precision@K, Recall@K, F1, nDCG, MRR or answer-grounding numbers. Draft sets and synthetic fixtures produce **no conclusion**.

## Run order

1. Acquire and clear source rights; create source/version/span registry and the 250 human-authored question drafts. The corpus candidate inventory is a queue, not source clearance.
2. Freeze DEV and annotate it. Compare existing lexical retrieval with local dense/hybrid/rerank candidates; record model artifact/license/hash, hardware and latency. No paid provider call.
3. Freeze one or more DEV-selected configurations, then use VALIDATION to choose a single configuration under the existing #113 decision rule. Record every comparison, including failed ones.
4. Hash and freeze the selected configuration before HOLDOUT. Run HOLDOUT once, with no tuning on its results. Any subsequent change creates a new evaluation cycle and a fresh holdout.

Open items: no 250-question artifact yet, no independently cleared corpus, no named expert panel, no official labels, no scientific retrieval metrics. These are explicit preparation outputs, not completed evaluation.
