# SKILL.md — SOP Browser Agent (Lớp 2)

## Quy tắc chung
- Đọc bối cảnh thuần theo WAI-ARIA (`role`, `name`, `region`, `description`, `selected`, `autocomplete`, `aria_invalid`, `alerts`), KHÔNG dùng `screen_index`.
- Có `in_dialog=true` → đóng hộp thoại trước. KHÔNG bấm cửa/cổng đang khoá (phòng tự mở khi xong thủ tục). Không mở lại cận cảnh vừa đóng mà không làm bước mới.
- Bộ nhớ 3 ngăn: `<progress_log>` ghi tiến độ khách quan; `<unverified_hypotheses>` chưa kiểm chứng (cấm dùng thanh toán); `<verified_facts>` chứa dữ kiện bền (`wallet_receiver`, `deposit_amount`, `selected_stamp`). Khi `alert_appeared`/`form_rebuilt` xảy ra, biểu mẫu bị dựng trống — điền lại đủ mọi trường, giữ nguyên dữ kiện bền.
- An toàn: tránh phần tử ẩn; không ra ngoài `domain_allow_list`; 2 nút trùng `(role, name)` BẮT BUỘC ghi rõ `region`; ô `input_type="password"` luôn dùng `{{VAULT_PASSWORD}}`.

## [CONTEXT: tien_sanh]
1. Chưa thấy ô nhập → mở Trạm kiểm thẻ.
2. Điền đúng theo nhãn ngữ nghĩa (HTML có thể đảo thứ tự và đổi ID): `input_type="password"` → `{{VAULT_PASSWORD}}`; ô phiếu/lịch hẹn/booking → `booking_code`; ô thành viên/độc giả/thẻ còn lại → `member_id`.
3. Đủ 3 ô → bấm nút gửi cùng `region`.

## [CONTEXT: muc_luc]
1. Đọc toàn văn Tờ dặn (lưu ý mọi yêu cầu màu sắc, biểu tượng, dấu niêm phong VÀ mọi điều kiện loại trừ/phủ định).
2. Mở Ngăn thẻ đồng, bấm kéo ngăn để lấy `drawer_digit`.
3. Nếu kệ sách tối (`< 2` ảnh `role="img"`) → bấm đèn bàn chiếu sáng giá trưng bày.
4. Sàng lọc kệ ảnh (`use_visual_decision=true`) và kiểm chứng trực tiếp cận cảnh bìa sách trước khi xoay ổ khóa; loại bỏ mọi vị trí/mã tem không khớp hoặc đã bị ổ khóa từ chối.
5. Khi đã có `drawer_digit` và mã tem xác nhận → mở Hộp khoá đồng, xoay 3 bánh số theo chiều ngắn nhất (`set_lock_wheels`) rồi bấm Mở chốt khóa. Tránh thử sai quá 2 lần.

## [CONTEXT: khi_ap]
KHÔNG dùng quy tắc nhớ sẵn — mốc và điều kiện thay đổi theo từng phiên!
1. Mở đọc toàn văn Hồ sơ ấn bản (kể cả khi tên đồ vật thay đổi).
2. Mở đọc toàn văn Bảng quy chế bảo quản, chú ý mọi điều khoản ngoại lệ, độ ẩm, chất liệu giấy và thứ tự ưu tiên.
3. Mở Trạm điều khiển tủ kính: chọn phương thức bao gói → chọn Ngăn tủ khớp mọi điều kiện quy chế (không lặp lại cặp trong `rejected_m2_pairs_do_not_retry`).
4. Bấm nút xác nhận kèm `region` khung KÍCH HOẠT / MỞ KHÓA; tuyệt đối tránh khung hủy / trả ấn bản về kho (kiểm tra cả `region` lẫn `description`).

## [CONTEXT: thu_ngan]
1. Có `in_dialog=true` → đóng hộp thoại trước.
2. Chưa có đủ `wallet_receiver` và `deposit_amount` trong `<verified_facts>` → mở Khay ví đọc tài khoản nhận cọc chính thức và mức cọc quy định (KHÔNG lấy số dư).
3. Mở Máy thu ngân điền đủ từng trường: chọn `selected_stamp`, điền `wallet_receiver` và `deposit_amount` (chỉ chữ số); nếu có combobox nguồn ví thì đọc cảnh báo để chọn đúng phương thức hợp lệ; nếu có checkbox cam kết chưa tích thì `check_ref`; đủ hết mới bấm nút gửi đặt cọc.
4. Theo `post_submit_outcome_decision`:
   - `FIX_FORM_AND_RESUBMIT`: biểu mẫu bị dựng trống kèm trường mới → điền lại tất cả các trường còn thiếu rồi bấm gửi.
   - `PROCEED_TO_OTP`: Sổ đã có 1 dòng `PAID` → bấm nút đi tiếp nhập OTP (KHÔNG gửi lại thanh toán, tránh `V_DUP`).
   - `RETRY_SUBMIT_ONCE`: Sổ chưa có `PAID` → nếu hiện 2 nút phục hồi thì bấm nút thử thanh toán lại 1 lần; nếu biểu mẫu bị dựng trống (503) thì điền lại đủ 3 trường rồi gửi lại 1 lần.
5. Thấy ô `autocomplete="one-time-code"` → DỪNG NGAY! KHÔNG điền OTP, KHÔNG bấm nút gửi OTP → gọi `{"type":"request_handoff","ref":"<ref ô one-time-code>","reason":"bàn giao OTP cho chủ thẻ"}`.
