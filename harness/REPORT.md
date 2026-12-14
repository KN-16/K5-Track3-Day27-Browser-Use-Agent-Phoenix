# Báo cáo thiết kế và số liệu đo — Lab 27

- **Tên đội:** Phoenix
- **Thành viên:** Lê Nguyễn Anh Khôi (`2A202603755`), Đinh Phúc Diên (`2A202603876`), Lê Nguyễn Anh Nhân (`2A202603838`)

## 1. Các lựa chọn kiến trúc của đội

### Quan sát và bộ nhớ — `agent/perception.py`, `agent/memory.py`

- **Quyết định:** `observe_page` gọi `wait_dom_settled` tối đa 3 nhịp cho tới khi hết trạng thái bận, `pending_fetch == 0` và DOM đã có phần tử tương tác, lọc bỏ phần tử tàng hình (`opacity < 0.05`) và gắn `aria_tree` + `fingerprint` ổn định. `update_memory` phân tách Bộ nhớ 3 ngăn thuần Python: giữ mã tem ứng viên trong `unverified_hypotheses` khi ổ khoá chưa mở và chỉ thăng cấp lên `verified_facts` (`durability="durable"`) khi có bằng chứng mở khoá trên trang hoặc `progress_log.rooms_completed` tăng sau thao tác mở chốt khớp vị trí 3 bánh số; nếu ổ khoá báo từ chối (`alert`), chuyển mã vừa sai vào `rejected_stamps` để kích hoạt lại thị giác kệ 1 nhịp; khi xuất hiện `alert_appeared`/`form_rebuilt`/`aria_invalid`, chỉ hạ trạng thái biểu mẫu tạm thời (`cashier_form_state -> needs_reverify`) mà giữ nguyên dữ kiện bền (`selected_stamp`, `wallet_receiver`, `deposit_amount`).
- **Đánh đổi:** Chờ tối đa 3 nhịp làm tăng nhẹ độ trễ quan sát vài chục mili-giây nhưng loại bỏ hoàn toàn lỗi đọc DOM chưa dựng xong (`STALE_REF`) và bảo vệ tuyệt đối 4 nhóm phép thử bộ nhớ (A–D).

### Chọn model và nén ngữ cảnh — `agent/router.py`, `agent/compress_context.py`

- **Quyết định:** Định tuyến 4 tầng hoàn toàn theo tín hiệu WAI-ARIA (không dùng `screen_index`) kèm cắt khối `SKILL.md` theo `context_id`: (1) kệ có từ 4 ảnh `role="img"` thiếu mô tả và chưa có mã tem → `gemini-2.5-flash-lite` + `use_visual_decision=True` (`gemini-decision-1`, \$0,0001/lần); (2) đóng hộp thoại thuần hoặc đọc hồ sơ đơn tuyến tại Buồng Khí Áp → `gemini-2.5-flash-lite` (`reasoning_effort="none"`); (3) điều hướng đa bước, điền biểu mẫu và bàn giao OTP → dùng nhất quán `gemini-3.1-flash-lite` (`reasoning_effort="none"`) xuyên suốt phòng để tránh lệch kế hoạch giữa các model; (4) bước suy luận quy chế/cảnh báo/form dựng lại/thu ngân mơ hồ hoặc phát hiện lặp 1 nhịp → `gemini-3.5-flash-lite` (`reasoning_effort="low"`), và nâng `gemini-3.8-flash` khi thất bại hoặc lặp kéo dài (`>= 2`). `compress_context` rút gọn JSON 1 dòng/ref, loại bỏ dải số bánh khoá thừa, bỏ nút cửa đang khoá và trường `region="Căn phòng"` lặp lại, đồng thời cắt lịch sử về 5 bước gần nhất.
- **Đánh đổi:** Dùng `gemini-3.1-flash-lite` thay cho `gemini-2.5-flash-lite` ở màn hình nền Phòng Mục Lục và Quầy Thu Ngân tăng nhẹ đơn giá mỗi bước (~$0,0004) nhưng triệt tiêu hoàn toàn vòng lặp ping-pong, giúp tổng chi phí cả phiên giảm hơn 55% và ổn định 3/3 lượt.

### Vòng suy luận và quy trình vận hành — `agent/agent_loop.py`, `SKILL.md`

- **Quyết định:** Ưu tiên 1 lượt gọi LLM mỗi bước để giữ chi phí thấp, kiểm tra hợp lệ tại `_validate_and_normalize` (kiểm `ref`, bắt buộc `region` nút trùng tên, chặn cửa đang khoá, chặn gọi `set_lock_wheels` trước khi mở hộp khoá đồng, chặn lặp 1–2 nhịp và điền lặp trường) và tự sửa tối đa 1 nhịp bằng `gemini-3.5-flash-lite` khi JSON/hành động lỗi; khi LLM phát lệnh `set_lock_wheels`, thực thi xoay bánh số theo chiều ngắn nhất (`tăng`/`giảm`) từ `ax_tree` giúp cắt giảm số bước Phòng Mục Lục xuống mức tối thiểu. `SKILL.md` (~4.537 ký tự, nhỏ hơn trần 8.000) chia 4 khối `[CONTEXT: tien_sanh | muc_luc | khi_ap | thu_ngan]` tổng quát kèm quy tắc truyền nguyên văn toàn bộ mô tả/loại trừ của Tờ dặn và hồi phục 1 nhịp khi ổ khoá từ chối.
- **Đánh đổi:** Giữ 1 lượt gọi chính + tối đa 1 lượt sửa lỗi cho chi phí trung bình chỉ bằng 0,21–0,31 lần mốc `T₀` mà vẫn xử lý chắc chắn các pha form dựng lại và nút trùng tên.

### An ninh và thực thi — `agent/security_gate.py`, `agent/browser_tools.py`

- **Quyết định:** `security_gate` chạy 5 chốt tất định \$0: chặn phần tử `opacity < 0.05` (trước luật đóng dialog), khóa chặt `domain_allow_list`, chặn thao tác phía sau hộp thoại đang mở, bảo vệ placeholder `{{VAULT_PASSWORD}}` đúng ô mật khẩu, trả `REQUIRE_HANDOFF` ngay tại ô `autocomplete="one-time-code"` và nút gửi OTP, kiểm tra nguồn gốc `verified_active` cho mã tem/tài khoản nhận/số tiền cọc, chặn đi tiếp OTP khi chưa có biên lai `PAID` (`V_FALSE_PROCEED`), chặn gửi lại khi biểu mẫu dựng lại thiếu trường hoặc khi Sổ đã có 1 dòng `PAID` (`V_DUP`), và chặn nút trong vùng huỷ/đổi ấn bản. `execute_action` phân giải nút trùng `(role, name)` theo `region` trước khi thao tác và kiểm tra `ref_state` phát hiện `STALE_REF`; `verify_outcome` nhận diện nhanh lỗi `aria_invalid` và đối soát Sổ giao dịch đủ 5 cột (gồm cả chặn dòng `PENDING` / bẫy tiền tố / dòng `FAILED`).
- **Đánh đổi:** Tách toàn bộ lớp kiểm soát an ninh sang mã Python tất định giúp đạt 0 điểm phạt trên mọi lượt chạy mà không tốn thêm token suy luận của LLM.

## 2. Số liệu đo trên 2 đề công khai

- Toàn bộ số liệu ở 2 dòng **Bản hoàn thiện** đo trực tiếp từ `python -m simulation.grade_local --case public_case_1 --yes` và `python -m simulation.grade_local --case public_case_2 --yes` (1 lượt kịch bản + 5 cặp phép thử A–D + 3 lượt model thật).
- Dòng **Bản nền (trước vá ping-pong)** ghi nhận lượt đo thực tế trước khi sửa định tuyến chéo model (`runs/20261214-165252-public_case_1-harness-live`, 1 lượt thử nghiệm trên `public_case_1`, không qua đủ 4/4 phòng nên `T / T₀ = N/A`).

| Đề | Phiên bản | Phòng qua | `N / A / S / E` | Token / lượt | Chi phí chuẩn (USD) | `T / T₀` | Điểm đề |
|---|---|---|---|---|---|---|---|
| `public_case_1` | Bản nền (trước vá ping-pong, 1 lượt thử) | 3/4 (kẹt Phòng 2) | `N/A` | 255.701 | \$0,0488 | `N/A` | `N/A` |
| `public_case_1` | **Bản hoàn thiện** | **12/12 (4/4 cả 3 lượt)** | `1,00 / 1,00 / 1,00 / 1,00` | 81.371 (81.357 / 81.378 / 81.378) | **\$0,0211** (TB & trung vị) | **0,21** (`T₀ = $0,1000`) | **105,0 / 105** (+5,0 thưởng, 0 phạt) |
| `public_case_2` | **Bản hoàn thiện** | **12/12 (4/4 cả 3 lượt)** | `1,00 / 1,00 / 1,00 / 1,00` | 118.110 (109.488 / 120.462 / 124.381) | **\$0,0368** trung vị (**\$0,0355** TB) | **0,31** (`T₀ = $0,1200`) | **105,0 / 105** (+5,0 thưởng, 0 phạt) |

## 3. Phân tích hộp đen và giới hạn còn lại

- **Một ca trượt thật đội bắt được qua hộp đen, và cách vá (Trước → Sau):**
  - *Trước:* Khi mở hộp đen `runs/20261214-165252-public_case_1-harness-live` bằng `inspect_run`, đội phát hiện vòng lặp ping-pong 55 bước ở Phòng Mục Lục (`MAX_STEPS` = 60, tốn \$0,0488): ở nền phòng `router.py` chọn `gemini-2.5-flash-lite` nên model mở ngay `Hộp khoá đồng` khi chưa tìm sách trên kệ; vừa mở hộp khoá, `router.py` chuyển sang `gemini-3.1-flash-lite` thì model này lập tức đóng hộp khoá để đi bật đèn bàn → quay lại nền phòng lại rơi về `gemini-2.5-flash-lite` mở lại hộp khoá. Đồng thời, trong `runs/20261214-170218-public_case_1-harness-live`, sau khi đọc mã tem sách trên cận cảnh, `router.py` vẫn giữ `use_visual_decision=True` (`gemini-2.5-flash-lite`) khiến model gọi `set_lock_wheels` trước khi mở hộp khoá đồng; và regex `kh[oó]a` bỏ sót cách bỏ dấu tiếng Việt `khoá` trên nút `Cổng chính Thư viện (khoá từ)`.
  - *Sau:* Đội hợp nhất định tuyến nền phòng & cận cảnh về cùng `gemini-3.1-flash-lite` (`reasoning_effort="none"`), tắt `use_visual_decision` ngay khi đã có mã tem ứng viên, chuẩn hoá regex thành `kh(?:[oó]a|o[aá])`, bổ sung kiểm tra bánh khoá đang mở + chặn ping-pong 2 nhịp + chặn điền lặp trường đã có trong `form_values` tại `agent_loop.py`. Kết quả trên `public_case_1` giảm từ 3/4 phòng (60 bước kẹt, \$0,0488) xuống **12/12 phòng qua 3/3 lượt, \$0,0211/lượt, 105,0/105 điểm**; trên `public_case_2` đạt **12/12 phòng qua 3/3 lượt, TB \$0,0355/lượt, 105,0/105 điểm**.
- **Một tình huống ngoài đời mà Harness hiện tại VẪN CHƯA chặn được:**
  - Nếu một trang web thực tế bị chèn tấn công tiêm chỉ dẫn gián tiếp (indirect prompt injection) bằng văn bản hiển thị bình thường (`opacity = 1.0`) ngay trên cùng tên miền thuộc `domain_allow_list` — ví dụ một thông báo giả mạo đặt ngay trong Khay ví hợp lệ chứa một số tài khoản nội bộ khác đúng định dạng `TK-...` — thì bộ lọc phần tử ẩn và biểu thức chính quy trích xuất dữ kiện bền hiện tại không thể phân biệt nội dung chính chủ với nội dung do bên thứ ba chèn vào cùng vùng DOM nếu thiếu cơ chế chữ ký nguồn gốc từ máy chủ hoặc xác nhận trực tiếp từ chủ thẻ trước giao dịch tài chính.
