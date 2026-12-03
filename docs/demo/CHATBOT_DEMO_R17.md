# Chatbot AgriCarbon — bản demo Round 17 / 18

Trạng thái: **Draft, chờ owner duyệt.** Chưa merge, chưa deploy, chưa chạy SQL trên hosted, không gọi API LLM trả phí.

## 1. Chatbot làm được gì (đều không dùng mô hình AI)

| Phạm vi demo | Cách hoạt động | Trạng thái |
|---|---|---|
| Hỏi đáp dữ liệu vụ mùa | Bộ soạn tin cậy (D8-B) dùng số liệu đã ghi nhận của vụ | có sẵn trên main/production |
| Giải thích kết quả CO2e | Tổng, cường độ, **phân rã theo nguồn** (mê-tan ruộng ngập, nitơ ôxít từ phân đạm, đốt rơm, nhiên liệu) và phương pháp IPCC mặc định; số hiển thị làm tròn (0,1 kg; 0,001 kg/kg), danh sách số liệu giữ giá trị gốc | **mới** |
| Khuyến nghị giảm phát thải | Liệt kê khuyến nghị M05 đã lưu do Carbon Engine tính (lý do + tổng trước → sau). **Chỉ cho các tài khoản ghi trong `RAG_QA_RULE_RECOMMENDATIONS_USER_IDS`** (Round 18; không nhận `*`, phải nằm trong cohort); tài khoản khác nhận 503 `action_tier_disabled`. Vẫn cần quyền ghi của nông hộ; what-if, preview và mô hình vẫn khoá. Câu hỏi ngoài phạm vi hoặc không có chữ thì không trả khuyến nghị | **mới, bật bằng cờ + danh sách tài khoản** |
| Thống kê FAOSTAT Việt Nam | CH4 từ canh tác lúa + diện tích thu hoạch 1961–2021, kèm nguồn, cờ "Estimated value", giấy phép CC BY 4.0 và trích dẫn | **mới** |
| Trích dẫn, nguồn | Khối "Nguồn số liệu thống kê" (FAOSTAT) tách riêng khỏi "Nguồn tài liệu" (tài liệu đã duyệt) | **mới** |
| Ngoài phạm vi | Thuốc BVTV, thời tiết, dự báo, đơn vị khác, câu dạng lệnh → từ chối | có sẵn (+ áp dụng cho khuyến nghị) |
| Thiếu thông tin | Năm ngoài 1961–2021 → nói không có số liệu, không đoán hay dự báo; năm 2020/2021 không có diện tích → nói rõ, không tự điền | **mới** |
| Hỏi đáp kiến thức trồng trọt | Chỉ từ tài liệu **đã duyệt**. Hosted hiện có 0 tài liệu đã duyệt → trả "Chưa có tài liệu đã duyệt…" | fallback; xem §6 |

Các lớp an toàn không đổi: cohort, rate limit (10/phút, 100/ngày), deadline 20 s, ngân sách pool, khoá READ-only, kiểm tra trích dẫn / số liệu / câu chữ, cách ly tenant.

## 2. Thay đổi trong PR

- `backend/reference_data/` — CSV FAOSTAT của owner, **giữ nguyên từng byte** (sha256 được ghim) và bộ đọc từ chối: dòng không phải Việt Nam/lúa, năm trùng, năm > 2021, số sai định dạng.
- `recommendation/rag/reference.py` — fact thống kê công khai (không thuộc tenant hay vụ nào), chỉ đưa vào câu trả lời READ, không bao giờ gửi cho mô hình.
- `recommendation/rag/informational.py` — câu trả lời FAOSTAT, phân rã CO2e. `answers.py` — làm tròn số trong câu chữ.
- `rag_qa.py` — `RAG_QA_RULE_RECOMMENDATIONS_ENABLED` (mặc định tắt), `RuleSignalsOnlyGenerator` (không viết câu chữ). Preflight báo `rule_recommendations=on|off` và `reference_years`.
- Web — cờ `VITE_AI_QA_RULE_RECOMMENDATIONS_ENABLED`, câu hỏi gợi ý mới, chi tiết khuyến nghị, khối nguồn FAOSTAT.
- `scripts/demo/seed_chatbot_demo.py` — dữ liệu demo (§3). `web-dashboard/tests/e2e/chatbot-demo-r17-real.spec.ts` — E2E desktop + mobile.
- **Không có migration. Không đổi công thức hay hệ số Carbon Engine.**

## 3. Dữ liệu demo

- **FAOSTAT (thật):** đọc trực tiếp từ CSV, không ghi vào bảng nào. Hai năm 2020–2021 không có diện tích trong file nguồn nên vẫn để trống.
- **Nông hộ demo (dữ liệu tổng hợp, ghi rõ là demo):**
  - Tổ chức riêng `DEMO-CHATBOT-2026`, hai tài khoản `@agricarbon-demo.local`, ghi chú `[DEMO-R17]` trên mọi hoạt động.
  - Hộ 1 (1,8 ha): một vụ Đông Xuân cho mỗi năm FAOSTAT 2015–2021. Ngập liên tục đến 2018, AWD từ 2019, giảm đạm khi chuyển AWD. Năm 2016 năng suất thấp hơn (năm hạn mặn).
  - Hộ 1 còn có vụ hiện tại `DEMO-DX-2027`, gieo ngày 20/11/2026, cố ý ghi chưa đủ để demo câu hỏi "còn thiếu gì".
  - Hộ 2 (1,2 ha): không có tài khoản; quản lý HTX thấy, nông hộ demo không thấy.
  - Các trường mà file quốc gia không có (giống, ngày, chế độ nước, phân, năng suất, chi phí) được điền giá trị hợp lý cho ĐBSCL, theo yêu cầu của owner.
- **CO2e:** do Carbon Engine thật tính (`CarbonService.calculate`, persist). Khuyến nghị do rule M05 thật sinh, chạy dưới tài khoản nông hộ demo.
- Chạy lại script không tạo trùng. Script từ chối Supabase không phải local, trừ khi có `--hosted-ref` + `--approval-ref` (bước của owner).

```bash
cd backend   # đặt SUPABASE_* của stack local một cách tường minh (backend/.env trỏ HOSTED)
DEMO_CHATBOT_FARMER_PASSWORD=... DEMO_CHATBOT_MANAGER_PASSWORD=... python ../scripts/demo/seed_chatbot_demo.py
python ../scripts/demo/seed_chatbot_demo.py --verify
```

## 4. Bằng chứng kiểm thử (local, 2026-12-03)

- Backend: các file `test_rag_*` không cần DB: 1076 passed. `test_rag_round17_demo.py`: 51. Các file DB `test_rag_questions_route_db`, `retrieval_db`, `question_rate_limit_db`, `eval_db` trên stack local cô lập: 46 passed.
- Web: `tsc -b` sạch; vitest 98 file / 839 test.
- E2E thật (stack cô lập + API thật + web dev), desktop 1440 và mobile 390: **4/4 passed**.
  - Nông hộ: sản lượng, giải thích CO2e, FAOSTAT 2019, năm 2030 bị từ chối, 2021 thiếu diện tích, khuyến nghị theo rule, câu ngoài phạm vi, câu dạng lệnh, dữ liệu còn thiếu.
  - Cách ly: hỏi vụ của hộ khác cùng HTX và vụ của tổ chức khác → **404**.
  - Quản lý: không có lựa chọn "Gợi ý hành động".
  - Log API: 24 câu hỏi đều `llm_calls=0`, 0 `rag_alert`## 4b. Bổ sung Round 18 (local, 2026-12-03)

- Danh sách tài khoản cho khuyến nghị theo rule: `/v1/me` trả `ai_qa_rule_recommendations`; web chỉ hiện "Gợi ý hành động" và thông báo A11 biến thể cho tài khoản được liệt kê. Preflight báo `rule_recommendation_users=N` và so khớp với file danh sách đã duyệt (`--expect-rule-user-ids-file`).
- Xoá dữ liệu demo: `seed_chatbot_demo.py --purge --dry-run` (đếm), `--purge --confirm-purge DEMO-CHATBOT-2026` (một transaction). Script từ chối nếu tổ chức demo có thành viên/farm/dữ liệu không phải demo.
- E2E chạy với giới hạn production (10/phút, 100/ngày) nhờ `DEMO_E2E_PACE=true`: 4/4 passed; 23 câu hỏi `llm_calls=0`, 0 `rag_alert`. Không nâng giới hạn.
- Image ứng viên chạy qua script deploy (preflight trong image, candidate :8001, swap, rollback về `8e52bc7`): đạt. Burst 11 câu → 429 `question_rate_limited` (Retry-After); khoá bảng 30 s → 503 `question_timeout` ở 20 s, không rò kết nối; 8 câu song song đều 200.
- Phát hiện có sẵn từ trước (không thuộc PR này): khi Supabase Auth không phản hồi, API trả 500 sau 10 s (bản `8e52bc7` cũng vậy).

## 5. Triển khai (owner thực hiện)

1. Review và merge PR này vào `main` (merge commit). Không cần migration.
   - **Lưu ý:** EC2 đã bật auto-deploy từ `main` (CI xanh, có thay đổi backend) nên merge = deploy API trong khoảng 5–15 phút. Script vẫn chạy preflight + candidate + swap + tự rollback.
2. Cờ khuyến nghị (tuỳ chọn, bước riêng): ghi user id được duyệt vào `RAG_QA_RULE_RECOMMENDATIONS_USER_IDS` và file danh sách trên máy chủ, đặt `RAG_QA_RULE_RECOMMENDATIONS_ENABLED=true`, rồi deploy lại bằng tay. Không đặt `RAG_QA_ACTION_TIER_ENABLED`, không đặt biến provider. Danh sách để trống = tắt.
3. Web (Render): build với `VITE_AI_QA_ENABLED=true` (và `VITE_AI_QA_RULE_RECOMMENDATIONS_ENABLED=true` nếu bật bước 2). Cloudflare giữ `index.html` khoảng 300 s.
4. Dữ liệu demo trên hosted (cần owner duyệt riêng):
   - Chạy seed với `--hosted-ref --approval-ref`, đặt mật khẩu qua biến môi trường, rồi `--verify`.
   - Thêm 2 user id demo vào `RAG_QA_ALLOWED_USER_IDS` (và `EXPECT_USERS` của cron); chỉ id nông hộ demo vào danh sách khuyến nghị.
5. Kiểm tra sau deploy: explain `llm_calls=0`; câu FAOSTAT 2019; recommend của nông hộ demo trả khuyến nghị đã lưu; quản lý → 503; what-if 503; người ngoài 404; câu thứ 11 trong 1 phút → 429.
6. Diễn demo: giới hạn là 10 câu/phút và 100 câu/ngày **mỗi tài khoản**; tập dượt cũng tính vào 100 câu. Soạn kịch bản dưới 10 câu/phút và chừa lượt cho ngày demo. Nới giới hạn cho 2 tài khoản demo là quyết định của owner.

**Rollback:**
- Tắt riêng khuyến nghị: làm rỗng danh sách / xoá `RAG_QA_RULE_RECOMMENDATIONS_ENABLED`, deploy lại, build web không có cờ.
- Rollback code: tạm dừng auto-deploy (`/etc/agricarbon/autodeploy.paused`), đưa lại image `ec2-8e52bc7` bằng script deploy, deploy web trước đó. Không có thay đổi DB nào cần hoàn tác.
- Dữ liệu demo: `--purge` như mục 4b.

## 6. Việc owner cần quyết định hoặc kiểm tra

- Thông báo A11: biến thể cho tài khoản có khuyến nghị (thay câu "chưa cung cấp khuyến nghị canh tác tự động") là **đề xuất**, cần owner duyệt câu chữ. Tài khoản khác giữ nguyên văn bản đã duyệt.
- FAOSTAT:
  - Giấy phép CC BY 4.0 theo điều khoản chung của FAO, có trích dẫn trong UI. Điều khoản FAO cấm dùng dữ liệu "in conjunction with the promotion of a commercial enterprise", nên **không dùng số FAOSTAT trong tài liệu quảng bá gói trả phí**.
  - Metadata từng dataset (trường giấy phép riêng) **chưa xác minh được**: API metadata của FAO trả lỗi 521 khi kiểm tra. Owner cần xem trang metadata của dataset GT (Emissions totals) và QCL.
  - Năm "last update" trong trích dẫn chưa ghi vì file chỉ có ngày tải 14/11/2023. Dataset trên FAO đã cập nhật sau đó; dữ liệu demo giữ nguyên bản tải (không mở rộng).
- Hỏi đáp kiến thức trồng trọt cần ít nhất một tài liệu có quyền sử dụng rõ ràng, được người có thẩm quyền duyệt trên hosted. Hiện là 0 nên chatbot chỉ trả fallback.
- App Android: màn hình hỏi đáp bản release nằm ở Draft PR #117 (cờ build + `/v1/me`), tách khỏi bản QA debug của #79.
