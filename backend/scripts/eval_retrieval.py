"""Run the RAG V1 retrieval evaluation against a REAL store, through the production retriever.

Each query goes through `RagEvidenceService` exactly as a request would: the caller's JWT
(RLS), the D3 scope resolver, the SECURITY INVOKER lexical RPC and the relevance cutoff. The
report records the configuration, per-query ranks and the metrics of
docs/rag/RAG_V1_RETRIEVAL_EVAL_PLAN.md §5. One split per run; HOLDOUT is scored, never tuned on.

  EVAL_ACCESS_TOKEN=<JWT of a user who can read the season> \\
  python backend/scripts/eval_retrieval.py --set backend/tests/fixtures/rag_eval/<set>.jsonl \\
      --season-id <uuid> --min-fused-score 0.0 --top-k 10 --out report.json

The token is read from the environment only and never written to the report.
Exit 0 = evaluated, 2 = usage / configuration error.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from infrastructure.config import load_settings  # noqa: E402
from infrastructure.read_repo import SupabaseReadRepository  # noqa: E402
from rag_application import RagEvidenceService, RetrievalSettings  # noqa: E402
from rag_eval import METRIC_KS, EvalSetError, cap_to_top_k, judge, load_eval_set, score  # noqa: E402
from rag_eval_framework import config_sha256, file_sha256, label_status, load_provenance  # noqa: E402
from recommendation.rag import RagIntent  # noqa: E402


def run_config(min_fused_score: float, top_k: int) -> dict:
    return {"method": "lexical", "rpc": "match_knowledge_chunks_lexical", "min_fused_score": min_fused_score,
            "top_k": top_k}


def evaluate(*, reader, season_id: str, set_path: Path, min_fused_score: float, top_k: int,
             frozen_config_sha256: str | None = None) -> dict:
    queries = load_eval_set(set_path)
    frozen = config_sha256(run_config(min_fused_score, top_k))
    # protocol V2: HOLDOUT runs only the configuration frozen on VALIDATION, named by its hash BEFORE the run (no
    # threshold or top-k can be tuned on holdout by re-running it)
    if {q.split for q in queries} & {"holdout"} and frozen_config_sha256 != frozen:
        raise EvalSetError("a HOLDOUT run needs --frozen-config-sha256 equal to the hash of this exact configuration"
                           f" ({frozen}), recorded when it was frozen on VALIDATION")
    service = RagEvidenceService(RetrievalSettings(min_fused_score=min_fused_score))
    outcomes = []
    for query in queries:
        started = time.perf_counter()
        # Retrieval is the same for every intent; READ access is enough to measure it.
        result = service.evidence(reader=reader, crop_season_id=season_id, question=query.question,
                                  intent=RagIntent.EVIDENCE, top_k=top_k)
        elapsed = (time.perf_counter() - started) * 1000
        ranked = [{"source_id": c.source_id, "document_id": c.document_id, "document_version": c.document_version,
                   "section": c.section, "chunk_id": c.chunk_id, "score": c.metadata.get("fused_score")}
                  for c in result.evidence]
        outcomes.append(judge(query, ranked, elapsed))
    report = cap_to_top_k(score(queries, outcomes), top_k)
    # every score names the exact label file (ROUND11 §D4 step 6); official only if fully expert-validated
    set_sha256 = file_sha256(set_path)
    report["label_status"] = label_status(queries, load_provenance(set_path), set_sha256)
    report["config"] = {**run_config(min_fused_score, top_k), "set": set_path.name, "set_sha256": set_sha256,
                        "config_sha256": frozen}
    report["per_query"] = [o.__dict__ for o in outcomes]
    return report


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--set", type=Path, required=True)
    parser.add_argument("--season-id", required=True)
    parser.add_argument("--min-fused-score", type=float, default=0.0)
    # The @10 metrics need at least max(METRIC_KS) chunks (rag_eval.py); fewer would cap precision@10 silently.
    parser.add_argument("--top-k", type=int, default=max(METRIC_KS))
    parser.add_argument("--out", type=Path)
    parser.add_argument("--frozen-config-sha256", help="required for a HOLDOUT set (protocol V2)")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    token = (os.environ.get("EVAL_ACCESS_TOKEN") or "").strip()
    if not token:
        print("EVAL_ACCESS_TOKEN is not set", file=sys.stderr)
        return 2
    try:
        reader = SupabaseReadRepository(load_settings(), token)
        report = evaluate(reader=reader, season_id=args.season_id, set_path=args.set,
                          min_fused_score=args.min_fused_score, top_k=args.top_k,
                          frozen_config_sha256=args.frozen_config_sha256)
    except (EvalSetError, ValueError) as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 2
    text = json.dumps(report, ensure_ascii=False, indent=2, default=str)
    if args.out:
        args.out.write_text(text, encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
