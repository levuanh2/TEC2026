# API Catalog — toàn bộ endpoint thật

Ngày: 2026-09-08. Sinh trực tiếp từ `docs/openapi.json` (export bằng
`python backend/scripts/export_openapi.py`) — không tay gõ, không thể lệch
schema. Nếu bảng dưới khác `docs/openapi.json`, tin `openapi.json`, export lại
tài liệu này.

34 operation, tất cả GET trừ `POST /v1/carbon/calculate`. Auth = `yes` nghĩa là
bắt buộc header `Authorization: Bearer <supabase_jwt>` (xem `docs/API_FOR_FLUTTER.md`
§0 cho error contract và semantics 404 dùng chung).

## FW-2 Part 1 + Part 3 supersession

The catalog now also includes three authenticated Farmer Web activity-write
operations: `POST /v1/crop-seasons/{crop_season_id}/activities`,
`PATCH /v1/activities/{activity_id}`, and `DELETE /v1/activities/{activity_id}`.
They support six activity types: fertilizer, irrigation, and harvest (FW-2
Part 1), plus seeding, pesticide, and straw_management (FW-2 Part 3, same
routes/transaction/idempotency — only `schemas.ActivityType`'s enum and
`infrastructure/write_repo.py`'s detail-table mapping grew). The historical
count and write-gap note below predate FW-2; `docs/openapi.json` remains the
authoritative operation inventory.

## Farmer Web V2 supersession

Also added: `GET /v1/farmer/scope` — read composition of `/v1/farms`, `/v1/farms/{farm_id}/plots` and `/v1/plots/{plot_id}/crop-seasons` for the caller's RLS scope (same item shapes, one request). No new business rule; it replaces the Farmer app's farms → plots → seasons request waterfall.

## M05 supersession

Also added: `GET /v1/crop-seasons/{crop_season_id}/recommendations` (list),
`POST .../recommendations/generate` (idempotent, farmer-scope only), and
`PATCH /v1/recommendations/{recommendation_id}` (`{"status": "accepted" |
"dismissed"}`, farmer-scope only). See `docs/modules/05-ai-recommendation.md`
and `docs/M05_RECOMMENDATION_REPORT.md`.

## RAG V1 AI Q&A

`POST /v1/crop-seasons/{crop_season_id}/questions` takes `{question, intent, mode="ask",
what_if_scenario?}`. It has no organization, farm, tenant or filter field, and unknown fields get
422. It is ephemeral: nothing is persisted.

- **Scope:** comes only from the caller's JWT. An out-of-scope season is 404 `not_found`.
- **READ intents** (`explain`, `compare`, `evidence`, `data_gap`): the answer is written by trusted
  server composition. No model is involved (D8, strategy B).
- **`recommend` / `what_if`:** READ-only by default: unless the server sets
  `RAG_QA_ACTION_TIER_ENABLED=true`, both (and any non-ASK mode) are 503 `action_tier_disabled`
  before any read, and no provider setting is loaded. With the flag they need Core V1 write
  authority on the season, plus a provider configured server-side (`RAG_LLM_*`); without a
  provider the answer is 503 `generation_unavailable`. The web offers the farmer action option
  only when built with `VITE_AI_QA_ACTION_ENABLED=true`.
- **Rate limit (every intent that passes the action-tier lock):** after Supabase Auth has verified
  the caller's JWT (401 first for an invalid, expired or revoked token) and before any season,
  Carbon or knowledge read, one question is counted against the verified user id: by default
  10 per sliding minute and 100 per sliding 24 h (`RAG_QA_RATE_LIMIT_PER_MINUTE` / `_PER_DAY`,
  proposed pilot values). Over the limit: 429 `question_rate_limited` with `Retry-After` (seconds),
  identical for every `crop_season_id`. The key is never a request field, an IP or a season id.
  Store `RAG_QA_RATE_LIMIT_STORE=postgres` (default; durable, atomic, migration 20261106090000) or
  `memory` (one API process only). A store that cannot answer gives 503
  `question_rate_limit_unavailable`; there is no "off".
- **Pilot cohort (before the rate limit):** after the JWT is verified, only the Supabase Auth user
  ids in `RAG_QA_ALLOWED_USER_IDS` (comma-separated) may ask; anyone else gets 403
  `question_not_enabled`, identical for every `crop_season_id`, with no quota used and nothing read.
  Unset or empty = nobody (fail closed); the exact value `*` opens Q&A to every signed-in user (an
  owner decision). A value that is not `*` or UUIDs fails start-up.
- **Panel visibility (`GET /v1/me` `ai_qa_available`):** true only when this server has Q&A enabled
  and wired, the verified caller is in the same cohort the route checks (one decision,
  `RagQuestionService.in_cohort`), and no password change is pending; otherwise false (also on any
  error while deciding). It reads no quota, calls no model, reads no season and never describes
  another account. The web shows the Q&A panel only when its build flag is on AND this field is
  `true`; a missing or non-boolean value hides it. Visibility is not authorization.
- **Rule recommendations (`GET /v1/me` `ai_qa_rule_recommendations`, Round 18):** true only when `ai_qa_available`
  is true AND the account is listed in `RAG_QA_RULE_RECOMMENDATIONS_USER_IDS` (with `RAG_QA_RULE_RECOMMENDATIONS_ENABLED=true`;
  `*` refused). The web offers "Gợi ý hành động" (stored Carbon Engine rule recommendations, no model) only then; every
  other account gets 503 `action_tier_disabled` for `recommend`, as before.
- **Switch:** the route is OFF unless `RAG_QA_ENABLED=true`, and returns 503
  `backend_not_configured` while off.
- **Further reading:** `docs/rag/RAG_V1_ARCHITECTURE.md`.

## M03 supersession

Also added: `POST /v1/crop-seasons/{crop_season_id}/cv/infer` (multipart
image upload, farmer scope only), `GET .../cv/inferences` (list),
`GET /v1/cv/inferences/{inference_id}`. Uses the existing draft M03
baseline model (MobileNetV2, not field-validated) — see
`docs/CV_FARMER_INTEGRATION_REPORT.md`.

| Method | Path | Tag | Auth |
|---|---|---|---|
| GET | `/health` | Health | no |
| GET | `/v1/activities/{activity_id}` | Activities | yes |
| PATCH | `/v1/activities/{activity_id}` | Activities | yes |
| DELETE | `/v1/activities/{activity_id}` | Activities | yes |
| POST | `/v1/carbon/calculate` | Carbon | yes |
| GET | `/v1/carbon/scenarios` | Carbon | no |
| GET | `/v1/crop-seasons/{crop_season_id}` | Crop Seasons | yes |
| GET | `/v1/crop-seasons/{crop_season_id}/activities` | Activities | yes |
| POST | `/v1/crop-seasons/{crop_season_id}/activities` | Activities | yes |
| GET | `/v1/crop-seasons/{crop_season_id}/carbon` | Carbon | yes |
| POST | `/v1/crop-seasons/{crop_season_id}/cv/infer` | CV | yes |
| GET | `/v1/crop-seasons/{crop_season_id}/cv/inferences` | CV | yes |
| GET | `/v1/crop-seasons/{crop_season_id}/metrics` | Metrics | yes |
| GET | `/v1/crop-seasons/{crop_season_id}/production-batches` | Production Batches | yes |
| GET | `/v1/crop-seasons/{crop_season_id}/recommendations` | Recommendations | yes |
| POST | `/v1/crop-seasons/{crop_season_id}/recommendations/generate` | Recommendations | yes |
| POST | `/v1/crop-seasons/{crop_season_id}/questions` | AI Q&A | yes |
| GET | `/v1/cv/inferences/{inference_id}` | CV | yes |
| GET | `/v1/emission-factor-sets` | Emission Factors | yes |
| GET | `/v1/emission-factor-sets/{emission_factor_set_id}` | Emission Factors | yes |
| GET | `/v1/emission-factor-sets/{emission_factor_set_id}/factors` | Emission Factors | yes |
| GET | `/v1/farmer/scope` | Farms | yes |
| GET | `/v1/farms` | Farms | yes |
| GET | `/v1/farms/{farm_id}` | Farms | yes |
| GET | `/v1/farms/{farm_id}/crop-seasons` | Crop Seasons | yes |
| GET | `/v1/farms/{farm_id}/metrics` | Metrics | yes |
| GET | `/v1/farms/{farm_id}/plots` | Plots | yes |
| GET | `/v1/me` | Auth | yes |
| GET | `/v1/mrv/cases` | MRV | yes |
| GET | `/v1/mrv/cases/{mrv_case_id}` | MRV | yes |
| GET | `/v1/mrv/cases/{mrv_case_id}/batches` | MRV | yes |
| GET | `/v1/mrv/cases/{mrv_case_id}/evidence` | MRV | yes |
| GET | `/v1/mrv/cases/{mrv_case_id}/exports` | MRV | yes |
| GET | `/v1/mrv/cases/{mrv_case_id}/steps` | MRV | yes |
| GET | `/v1/mrv/exports/{mrv_export_id}` | MRV | yes |
| GET | `/v1/organizations` | Organizations | yes |
| GET | `/v1/organizations/{organization_id}` | Organizations | yes |
| GET | `/v1/organizations/{organization_id}/farm-performance` | Organizations | yes |
| GET | `/v1/organizations/{organization_id}/farms` | Organizations | yes |
| GET | `/v1/organizations/{organization_id}/metrics` | Organizations | yes |
| GET | `/v1/organizations/{organization_id}/summary` | Organizations | yes |
| GET | `/v1/plots/{plot_id}` | Plots | yes |
| GET | `/v1/plots/{plot_id}/crop-seasons` | Crop Seasons | yes |
| GET | `/v1/production-batches/{production_batch_id}` | Production Batches | yes |
| PATCH | `/v1/recommendations/{recommendation_id}` | Recommendations | yes |

## Chưa có (biết rõ, không giả vờ)

- `POST /v1/mrv/exports` (tạo export) — bảng `mrv_exports` chỉ có `SELECT` grant
  cho `authenticated` (baseline schema), tạo export là việc của một job backend
  dùng service role; job đó CHƯA được viết trong lần hoàn thiện REST API này.
- `POST/PATCH` cho farms/plots/crop-seasons/activities — ghi dữ liệu KHÔNG qua
  backend, xem `docs/SYNC_ARCHITECTURE_GAP.md`.
- `GET /v1/organizations/{id}/farms` trả `FarmResponse` (không có `plot_count`
  scoped riêng theo org — dùng lại `plot_count` toàn cục của farm, đúng vì 1 farm
  chỉ thuộc 1 organization qua `cooperative_id`, không có multi-tenancy farm).
