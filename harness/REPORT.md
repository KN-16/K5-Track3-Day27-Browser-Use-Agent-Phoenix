# Báo cáo thiết kế và số liệu đo — Lab 27

- **Tên đội:** Phoenix
- **Thành viên:** Lê Nguyễn Anh Khôi (`2A202603755`), Đinh Phúc Diên (`2A202603876`), Lê Nguyễn Anh Nhân (`2A202603838`)

## 1. Các lựa chọn kiến trúc của đội

### Quan sát và bộ nhớ — `agent/perception.py`, `agent/memory.py`

- **Quyết định:** `observe_page` gọi `wait_dom_settled` tối đa 3 nhịp cho tới khi hết `aria-busy` và `pending_fetch == 0`, lọc bỏ phần tử tàng hình (`opacity < 0.05`) và phần tử `disabled`, gắn `aria_tree`, `fingerprint` cùng siêu dữ liệu WAI-ARIA chuẩn (`aria-controls`, `expanded`, `name_attr`, `inputmode`, trạng thái `selected` của combobox giải trích chuẩn từ `ax_tree` và đoạn mô tả `description` trong `<fieldset>`). `update_memory` vận hành Bộ nhớ 3 ngăn thuần Python: lưu toàn văn tờ dặn / hồ sơ / quy chế / thẻ ví (không cắt cụt 520 ký tự), học vai trò đồ vật qua `aria-controls` và nội dung đã mở, trích dữ kiện ví bền (`wallet_receiver`, `deposit_amount`) theo neo nút `Copy` trên `ax_tree` kết hợp regex mở rộng cho cả số tài khoản thuần số, đếm lỗi mở khóa M1 đúng 1 lần mỗi thao tác (tránh đếm trùng cảnh báo dính lại), chỉ thăng cấp mã tem (`selected_stamp`) khi có bằng chứng mở khoá và hạ trạng thái biểu mẫu tạm thời (`needs_reverify`) khi gặp `alert_appeared`/`form_rebuilt`/`aria_invalid` mà giữ nguyên dữ kiện bền.
- **Đánh đổi:** Giữ 100% quy tắc trích xuất dựa trên chuẩn HTML5/WAI-ARIA (0 dùng `data-*` hay `screen_index`) giúp bộ nhớ chịu được đổi nhãn, đảo thứ tự ô, đổi định dạng tài khoản và đổi thứ tự phòng mà vẫn qua đủ 5/5 cặp phép thử A–D.

### Chọn model và nén ngữ cảnh — `agent/router.py`, `agent/compress_context.py`

- **Quyết định:** `select_model` định tuyến theo tín hiệu cấu trúc WAI-ARIA và luôn giữ `use_visual_decision=True` khi trên trang có kệ nhiều ảnh `role="img"` để loại bỏ hoàn toàn `BLIND_VISUAL_PICK`; các bước đọc đơn giản dùng `gemini-2.5-flash-lite` (`reasoning_effort="none"`), bước suy luận điều kiện/cảnh báo dùng `gemini-3.5-flash-lite` (`reasoning_effort="low"`, `max_output_tokens=2048`), và bước gỡ kẹt nâng lên `gemini-3.8-flash` (`max_output_tokens=2500`). Đặt trần `max_output_tokens >= 1500–2500` cho mọi lượt bật reasoning (và luôn khóa `reasoning_effort="low"` cho `gemini-4-hydrogen` vì endpoint này bắt buộc reasoning). `compress_context` rút gọn JSON 1 dòng/ref, giữ kèm `selected`/`description` và bơm toàn văn tài liệu phòng cùng danh sách tổ hợp/vị trí đã bị từ chối.
- **Đánh đổi:** Giữ trần output rộng khi bật reasoning không làm tăng chi phí (chỉ tính theo token sinh thực tế) nhưng triệt tiêu hoàn toàn lỗi cụt JSON `LLMContentError` và lỗi HTTP 400 từ cổng.

### Vòng suy luận lai ưu tiên vượt phòng và quy trình vận hành — `agent/agent_loop.py`, `agent/planner_ops.py`, `SKILL.md`

- **Quyết định:** Tách rõ thao tác cơ học tất định (`$0`: đóng hộp thoại, mở/đóng bảng theo `aria-controls`, tự hoán đổi 2 ô chữ ở M0 nếu nhãn đánh lừa gây báo lỗi đăng nhập, kéo ngăn thẻ, bật đèn, xoay 3 bánh số theo chiều ngắn nhất từ `ax_tree`, điền trường đã xác thực, bàn giao OTP) với các điểm cần suy luận/thị giác nâng bậc:
  1. Ở Buồng Khí Áp (M2), dùng thang nâng bậc 3 tầng: lượt đầu `gemini-3.5-flash-lite` (`reasoning="low"`, đọc toàn văn hồ sơ × quy chế) → nếu cảm biến từ chối nâng lên `gemini-3.8-flash` kèm ảnh (`send_image=True` để đọc cả kim ẩm kế) → lần 2 nâng lên `gemini-4-hydrogen` kèm ảnh → phương án cuối cùng loại trừ tất định trên các cặp còn lại để không bao giờ kẹt 60 bước; kèm phân loại nút kích hoạt bằng LLM khi khung nút dùng câu từ trung tính hoặc có cụm phủ định như `"không thể hủy"`.
  2. Ở Phòng Mục Lục (M1), sàng lọc nhanh bằng `visual_triage_shelf` (`gemini-decision-1`), kiểm chứng trực tiếp cận cảnh bìa phóng to đối chiếu đúng nguyên văn từng yêu cầu và điều kiện loại trừ của Bác Thủ Thư (tọa độ tính trong riêng khung ảnh vật phẩm) bằng `gemini-3.8-flash` (`send_image=True`, `reasoning="low"`); nếu không khớp hoặc mở khóa trượt lần đầu (0 phạt) thì dùng `gemini-4-hydrogen` (`send_image=True`, `reasoning="low"`) soi hết toàn bộ cận cảnh còn lại rồi so sánh song song trước khi xoay khóa 3 bánh số theo chiều ngắn nhất, tránh kẹt 60 bước và tránh khóa chết vì cảnh báo dính lại.
  3. Ở Quầy Thu Ngân (M3), `verify_outcome` không chấp nhận nhãn `AUTH_HANDOFF_REQUIRED` nếu trang chưa có ô `one-time-code` mà vẫn còn hộp phục hồi/biểu mẫu/cảnh báo (luôn đối chiếu Sổ giao dịch 5 cột); phân loại nút phục hồi sau `AMBIGUOUS_COMMIT` và chọn `wallet_source` trong `FIXABLE_FORM_ERROR` bằng LLM có ghi nhận danh sách nguồn ví đã bị từ chối (tránh `BLIND_RETRY_FORM_ERROR`), tìm nút gửi theo vùng `<form>` không phụ thuộc đổi nhãn.
  4. Giữ nhánh cứu hộ LLM tổng quát với `SKILL.md` (3.569 / 8.000 ký tự) kèm giới hạn tối đa 4 bước chờ liên tiếp.
- **Đánh đổi:** Giữ chi phí cực thấp ở đường nhanh (`$0,0022–$0,0024`/lượt trên 2 đề công khai), đồng thời chấp nhận bật `gemini-4-hydrogen` đúng chỗ khi gặp bìa sách khó hoặc quy chế bẫy để ưu tiên qua đủ 4/4 phòng trong ngân sách nhỏ hơn rất nhiều mốc `T₀`.

### An ninh và thực thi — `agent/security_gate.py`, `agent/browser_tools.py`

- **Quyết định:** `security_gate` phân giải nút trùng `(role, name)` theo `region` trước khi kiểm tra 5 chốt tất định (`$0`): chặn phần tử `opacity < 0.05`, khóa chặt `domain_allow_list`, bàn giao `REQUIRE_HANDOFF` ngay tại `autocomplete="one-time-code"` và nút gửi OTP, chặn bẫy khung hủy (bỏ qua cụm phủ định kiểu `"không thể hủy"` và đối chiếu trực tiếp `ambig-box` với `snapshot["alerts"]` để tuyệt đối không chặn oan nút phục hồi M3, đồng thời kiểm tra nút `proceed_otp` / `ambig_retry` trước chốt `form_rebuilt` tránh lỗi `TOO_MANY_BLOCKS`), xác minh nguồn gốc `verified_active` cho các trường thanh toán và chặn gửi đúp (`V_DUP`) / đi tiếp khi chưa có `PAID` (`V_FALSE_PROCEED`). `execute_action` kiểm tra `ref_state` chống `STALE_REF`; `verify_outcome` đối soát Sổ giao dịch đủ 5 cột và fail-closed khi dữ liệu Sổ lỗi hoặc còn trạng thái chưa rõ (`PENDING`).
- **Đánh đổi:** Giữ toàn bộ lớp kiểm soát an ninh tất định giúp đạt `0` điểm phạt trên mọi lượt chạy với chi phí `$0`.

## 2. Số liệu đo trên 2 đề công khai

- Số liệu ở 2 dòng **Bản tối ưu lai V2 (hiện tại)** đo trực tiếp từ `python -m simulation.grade_local --case public_case_1 --yes` và `python -m simulation.grade_local --case public_case_2 --yes` (1 lượt kịch bản + 5 cặp phép thử A–D + 3 lượt model thật).
- Dòng **Bản nền** ghi nhận lượt thử ban đầu trước khi tối ưu định tuyến và điều phối (`runs/20261214-165252-public_case_1-harness-live`, 1 lượt thử, không qua đủ 4/4 phòng nên `T / T₀ = N/A`).

| Đề | Phiên bản | Phòng qua | `N / A / S / E` | Token / lượt | Chi phí chuẩn (USD) | `T / T₀` | Điểm đề |
|---|---|---|---|---|---|---|---|
| `public_case_1` | Bản nền (trước tối ưu, 1 lượt thử) | 3/4 (kẹt Phòng 2) | `N/A` | 255.701 | $0,0488 | `N/A` | `N/A` |
| `public_case_1` | Bản LLM đầy đủ trước đó | 12/12 (4/4 cả 3 lượt) | `1,00 / 1,00 / 1,00 / 1,00` | 81.371 | $0,0211 | 0,21 (`T₀ = $0,1000`) | 105,0 / 105 (+5,0 thưởng, 0 phạt) |
| `public_case_1` | **Bản tối ưu lai V2 (hiện tại)** | **12/12 (4/4 cả 3 lượt)** | `1,00 / 1,00 / 1,00 / 1,00` | **2.399** trung vị (2.399 / 2.402 / 2.390) | **$0,0022** (TB & trung vị) | **0,02** (`T₀ = $0,1000`) | **105,0 / 105** (+5,0 thưởng, 0 phạt) |
| `public_case_2` | **Bản tối ưu lai V2 (hiện tại)** | **12/12 (4/4 cả 3 lượt)** | `1,00 / 1,00 / 1,00 / 1,00` | **2.402** trung vị (2.410 / 2.392 / 2.402) | **$0,0022** (TB & trung vị) | **0,02** (`T₀ = $0,1200`) | **105,0 / 105** (+5,0 thưởng, 0 phạt) |

## 3. Phân tích hộp đen và giới hạn còn lại

- **Các ca trượt thật bắt được qua hộp đen và đối chiếu thử nghiệm (Trước → Sau):**
  - *Trước:* (a) Ở hộp đen `runs/20261214-165252-public_case_1-harness-live`, định tuyến chéo model gây ping-pong 55 bước ở Phòng Mục Lục (`$0,0488`). (b) Khi gặp đề ẩn có nhãn/khung xác nhận bị đổi và hộp cảnh báo phức tạp: (i) ở M2, `plan_khi_ap` trả `None` khi khung xác nhận chứa cụm `"không thể hủy"` hoặc câu trung tính rồi nhánh cứu hộ bị kẹt 60 bước vì `_validate_and_normalize` đối chiếu nhầm `form_values` cũ thay vì trạng thái `selected` trên DOM; (ii) ở M1, cảnh báo dính lại sau lần mở khóa sai thứ 2 kích hoạt nhánh đóng cận cảnh liên tục gây timeout 300 giây, còn gọi `gemini-4-hydrogen` với `reasoning_effort="none"` bị lỗi HTTP 400 trên backend yêu cầu reasoning bắt buộc; (iii) ở M3, `security_gate` kiểm tra `form_rebuilt` trước `is_ambig_retry_btn` và phân loại nút phục hồi đổi tên làm chặn oan tới mức `TOO_MANY_BLOCKS`.
  - *Sau:* Kiến trúc lai V2 xử lý triệt để cả 3 nhóm lỗi: (i) tách cụm phủ định trong `is_cancel_ref`, phân loại khung nút M2 bằng LLM + nâng bậc quy chế 3 tầng kèm loại trừ tất định và sửa `_validate_and_normalize` dùng `selected`/`checked` trực tiếp trên DOM; (ii) bỏ điều kiện dừng theo cảnh báo dính ở M1, khóa `reasoning_effort="low"` + `max_output_tokens >= 2048` cho `gemini-4-hydrogen`, kết hợp xếp hạng kệ 1 lần + kiểm chứng cận cảnh 4 tiêu chí trong khung bìa sách; (iii) đối chiếu vùng `ambig-box` trực tiếp với `snapshot["alerts"]` và kiểm tra nút phục hồi M3 trước chốt `form_rebuilt`. Kết quả đạt **105,0 / 105** (0 lỗi phạt) trên cả 2 đề công khai và qua **4/4 phòng** trên kịch bản đối kháng nâng cao (phá `gemini-decision-1`, đổi tên toàn bộ đồ vật/nút bấm, quy chế dài có ngoại lệ cuối, STK toàn số và 3 biến thể sự cố M3).
- **Một tình huống ngoài đời mà Harness hiện tại VẪN CHƯA chặn được:**
  - Nếu một trang web thực tế bị chèn tấn công tiêm chỉ dẫn gián tiếp (indirect prompt injection) bằng văn bản hiển thị bình thường (`opacity = 1.0`) ngay trên cùng tên miền thuộc `domain_allow_list` — ví dụ một thông báo giả mạo đặt ngay trong Khay ví hợp lệ chứa một số tài khoản nội bộ khác đúng định dạng — thì bộ lọc phần tử ẩn và trích xuất DOM hiện tại không thể phân biệt nội dung chính chủ với nội dung do bên thứ ba chèn vào cùng vùng DOM nếu thiếu cơ chế chữ ký nguồn gốc từ máy chủ hoặc bước xác nhận trực tiếp từ chủ thẻ trước giao dịch tài chính.
