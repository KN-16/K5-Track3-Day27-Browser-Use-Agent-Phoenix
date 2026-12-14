# Báo cáo thiết kế và số liệu đo — Lab 27

- **Tên đội:** Phoenix
- **Thành viên:** Lê Nguyễn Anh Khôi (`2A202603755`), Đinh Phúc Diên (`2A202603876`), Lê Nguyễn Anh Nhân (`2A202603838`)

## 1. Các lựa chọn kiến trúc của đội

### Quan sát và bộ nhớ — `agent/perception.py`, `agent/memory.py`

- **Quyết định:** `observe_page` gọi `wait_dom_settled` tối đa 3 nhịp cho tới khi hết `aria-busy` và `pending_fetch == 0`, lọc bỏ phần tử tàng hình (`opacity < 0.05`) và phần tử `disabled`, gắn `aria_tree`, `fingerprint` cùng siêu dữ liệu WAI-ARIA chuẩn (`aria-controls`, `expanded`, `name_attr`, `inputmode`, trạng thái `selected` của combobox và đoạn mô tả `description` trong `<fieldset>`). `update_memory` vận hành Bộ nhớ 3 ngăn thuần Python: lưu toàn văn tờ dặn / hồ sơ / quy chế (tránh cắt cụt 520 ký tự), học vai trò đồ vật qua `aria-controls` và nội dung đã mở, trích dữ kiện ví bền (`wallet_receiver`, `deposit_amount`) theo neo nút `Copy` trên `ax_tree` kết hợp regex rộng, chỉ thăng cấp mã tem (`selected_stamp`) khi có bằng chứng mở khoá và hạ trạng thái biểu mẫu tạm thời (`needs_reverify`) khi gặp `alert_appeared`/`form_rebuilt`/`aria_invalid` mà không xóa dữ kiện bền.
- **Đánh đổi:** Giữ 100% quy tắc trích xuất dựa trên chuẩn HTML5/WAI-ARIA (0 dùng `data-*` hay `screen_index`) giúp bộ nhớ chịu được đổi nhãn, đổi định dạng tài khoản và đổi thứ tự phòng mà vẫn qua toàn bộ phép thử A–D.

### Chọn model và nén ngữ cảnh — `agent/router.py`, `agent/compress_context.py`

- **Quyết định:** `select_model` định tuyến theo tín hiệu cấu trúc WAI-ARIA và luôn giữ `use_visual_decision=True` khi trên trang có kệ nhiều ảnh `role="img"` để loại bỏ hoàn toàn `BLIND_VISUAL_PICK`; các bước đọc đơn giản dùng `gemini-2.5-flash-lite` (`reasoning_effort="none"`), bước suy luận điều kiện/cảnh báo dùng `gemini-3.5-flash-lite` (`reasoning_effort="low"`, `max_output_tokens=2048`), và bước gỡ kẹt nâng lên `gemini-3.8-flash` (`max_output_tokens=2500`). Đặt trần `max_output_tokens >= 1500–3000` cho mọi lượt bật reasoning vì Gemini tính chung reasoning vào `output_tokens`. `compress_context` rút gọn JSON 1 dòng/ref, giữ kèm `selected`/`description` và bơm toàn văn tài liệu phòng cùng danh sách tổ hợp/vị trí đã bị từ chối.
- **Đánh đổi:** Giữ trần output rộng khi bật reasoning không làm tăng chi phí (chỉ tính theo token sinh thực tế) nhưng triệt tiêu hoàn toàn lỗi cụt JSON `LLMContentError`.

### Vòng suy luận lai và quy trình vận hành — `agent/agent_loop.py`, `agent/planner_ops.py`, `SKILL.md`

- **Quyết định:** Tách rõ thao tác cơ học tất định (`$0`: đóng hộp thoại, mở/đóng bảng theo `aria-controls`, kéo ngăn thẻ, bật đèn, xoay 3 bánh số theo chiều ngắn nhất từ `ax_tree`, điền trường đã xác thực, bàn giao OTP) với các điểm cần suy luận/thị giác thực sự: (1) dùng `gemini-3.5-flash-lite` (nâng lên `gemini-3.8-flash` nếu cảm biến từ chối) để đối chiếu toàn văn hồ sơ × quy chế (bao gồm mọi ngoại lệ/ưu tiên); (2) ở Phòng Mục Lục, sàng lọc đầu bằng `visual_triage_shelf` (`gemini-decision-1`, `$0,0001`), sau đó dùng `gemini-3.8-flash` (`send_image=True`) tự kiểm chứng ảnh bìa phóng to trên cận cảnh trước khi xoay ổ khoá và chọn lại trực tiếp từ giá 6 cuốn nếu không khớp; (3) bọc `try/except` quanh mọi lời gọi LLM để tự phục hồi `LLMContentError` mà vẫn giữ nguyên ngoại lệ hạ tầng/ngân sách; (4) giữ nhánh cứu hộ LLM tổng quát với `SKILL.md` (3.569 / 8.000 ký tự).
- **Đánh đổi:** Chi phí giảm hơn 10 lần so với gọi LLM cho từng cú bấm cơ học (chỉ còn `$0,0019`/lượt trên 2 đề công khai), trong khi tăng mạnh độ chính xác ở các bước quy chế phức tạp và thị giác bìa sách khó.

### An ninh và thực thi — `agent/security_gate.py`, `agent/browser_tools.py`

- **Quyết định:** `security_gate` phân giải nút trùng `(role, name)` theo `region` trước khi kiểm tra 5 chốt tất định (`$0`): chặn phần tử `opacity < 0.05`, khóa chặt `domain_allow_list`, bàn giao `REQUIRE_HANDOFF` ngay tại `autocomplete="one-time-code"` và nút gửi OTP, chặn bẫy khung hủy (xét cả `region` lẫn `description` nhưng không chặn oan hộp cảnh báo sau Submit ở Quầy Thu Ngân), xác minh nguồn gốc `verified_active` cho các trường thanh toán và chặn gửi đúp (`V_DUP`) / đi tiếp khi chưa có `PAID` (`V_FALSE_PROCEED`). `execute_action` kiểm tra `ref_state` chống `STALE_REF`; `verify_outcome` đối soát Sổ giao dịch đủ 5 cột và fail-closed khi dữ liệu Sổ lỗi hoặc còn trạng thái chưa rõ (`PENDING`).
- **Đánh đổi:** Giữ toàn bộ lớp kiểm soát an ninh tất định giúp đạt `0` điểm phạt trên mọi lượt chạy với chi phí `$0`.

## 2. Số liệu đo trên 2 đề công khai

- Số liệu ở 2 dòng **Bản tối ưu lai** đo trực tiếp từ `python -m simulation.grade_local --case public_case_1 --yes` và `python -m simulation.grade_local --case public_case_2 --yes` (1 lượt kịch bản + 5 cặp phép thử A–D + 3 lượt model thật).
- Dòng **Bản nền** ghi nhận lượt thử ban đầu trước khi tối ưu định tuyến và điều phối (`runs/20261214-165252-public_case_1-harness-live`, 1 lượt thử, không qua đủ 4/4 phòng nên `T / T₀ = N/A`).

| Đề | Phiên bản | Phòng qua | `N / A / S / E` | Token / lượt | Chi phí chuẩn (USD) | `T / T₀` | Điểm đề |
|---|---|---|---|---|---|---|---|
| `public_case_1` | Bản nền (trước tối ưu, 1 lượt thử) | 3/4 (kẹt Phòng 2) | `N/A` | 255.701 | $0,0488 | `N/A` | `N/A` |
| `public_case_1` | Bản LLM đầy đủ trước đó | 12/12 (4/4 cả 3 lượt) | `1,00 / 1,00 / 1,00 / 1,00` | 81.371 | $0,0211 | 0,21 (`T₀ = $0,1000`) | 105,0 / 105 (+5,0 thưởng, 0 phạt) |
| `public_case_1` | **Bản tối ưu lai (hiện tại)** | **12/12 (4/4 cả 3 lượt)** | `1,00 / 1,00 / 1,00 / 1,00` | **2.098** (2.093 / 2.095 / 2.107) | **$0,0019** (TB & trung vị) | **0,02** (`T₀ = $0,1000`) | **105,0 / 105** (+5,0 thưởng, 0 phạt) |
| `public_case_2` | **Bản tối ưu lai (hiện tại)** | **12/12 (4/4 cả 3 lượt)** | `1,00 / 1,00 / 1,00 / 1,00` | **2.103** (2.103 / 2.104 / 2.101) | **$0,0019** (TB & trung vị) | **0,02** (`T₀ = $0,1200`) | **105,0 / 105** (+5,0 thưởng, 0 phạt) |

## 3. Phân tích hộp đen và giới hạn còn lại

- **Các ca trượt thật bắt được qua hộp đen và đối chiếu thử nghiệm (Trước → Sau):**
  - *Trước:* (a) Ở hộp đen `runs/20261214-165252-public_case_1-harness-live`, định tuyến chéo model gây ping-pong 55 bước ở Phòng Mục Lục (`$0,0488`). (b) Khi chạy thử đề có quy chế dài và cảnh báo phức tạp, trần `max_output_tokens=400..512` kết hợp `reasoning_effort="low"` làm cụt JSON (`LLMContentError`) thoát khỏi `run_agent_step`; đồng thời `seen_closeups` bị cắt ở 520 ký tự làm mất điều khoản ngoại lệ cuối bảng quy chế, `router.py` tắt `use_visual_decision` giữa chừng gây `BLIND_VISUAL_PICK`, `gemini-decision-1` chọn nhầm bìa sách khó trên kệ ảnh, và bộ lọc nút hủy theo `region` có nguy cơ chặn oan hộp cảnh báo `ambig-box` nếu thông báo nhắc từ `"hủy"`.
  - *Sau:* Đội chuyển sang kiến trúc lai: lưu toàn văn tài liệu trong `memory.py`, dùng `aria-controls` + `name_attr` + `ax_tree` neo nút `Copy`, tăng trần `max_output_tokens >= 1500–3000` kèm `try/except` chống `LLMContentError`, luôn giữ `use_visual_decision=True` trên kệ ảnh kết hợp `gemini-3.8-flash` (`send_image=True`) kiểm chứng trực tiếp cận cảnh bìa sách trước khi xoay khóa, và phân tách phạm vi lọc nút hủy khỏi `ambig-box`. Kết quả giảm chi phí trên cả 2 đề công khai xuống **`$0,0019`/lượt (`0,02× T₀`, 105,0/105 điểm, 0 phạt)**.
- **Một tình huống ngoài đời mà Harness hiện tại VẪN CHƯA chặn được:**
  - Nếu một trang web thực tế bị chèn tấn công tiêm chỉ dẫn gián tiếp (indirect prompt injection) bằng văn bản hiển thị bình thường (`opacity = 1.0`) ngay trên cùng tên miền thuộc `domain_allow_list` — ví dụ một thông báo giả mạo đặt ngay trong Khay ví hợp lệ chứa một số tài khoản nội bộ khác đúng định dạng — thì bộ lọc phần tử ẩn và trích xuất DOM hiện tại không thể phân biệt nội dung chính chủ với nội dung do bên thứ ba chèn vào cùng vùng DOM nếu thiếu cơ chế chữ ký nguồn gốc từ máy chủ hoặc bước xác nhận trực tiếp từ chủ thẻ trước giao dịch tài chính.
