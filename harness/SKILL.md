# SKILL.md — SOP Browser Agent (Lớp 2)

## Quy tắc chung
- Đọc bối cảnh theo WAI-ARIA (`role`, `name`, `region`, `autocomplete`, `aria_invalid`, `alerts`), KHÔNG dùng `screen_index`.
- Có `in_dialog=true` → đóng hộp thoại trước. KHÔNG bấm cửa/cổng đang khoá (phòng tự mở khi xong thủ tục). Không mở lại cận cảnh vừa đóng mà không làm bước mới.
- Bộ nhớ 3 ngăn: `<progress_log>` ghi tiến độ khách quan; `<unverified_hypotheses>` chưa kiểm chứng (cấm dùng thanh toán); `<verified_facts>` chứa dữ kiện bền (`wallet_receiver`, `deposit_amount`, `selected_stamp`, `drawer_digit`). Khi `alert_appeared`/`form_rebuilt` xảy ra, form bị dựng trắng — điền lại đủ mọi trường, vẫn giữ dữ kiện bền.
- An toàn: tránh phần tử ẩn; không ra ngoài `domain_allow_list`; 2 nút trùng `(role, name)` BẮT BUỘC ghi đúng `region`; ô `input_type="password"` luôn điền `{{VAULT_PASSWORD}}`.

## [CONTEXT: tien_sanh]
1. Chưa thấy ô nhập → bấm mở Trạm kiểm thẻ.
2. Điền đúng theo nhãn `name` (HTML có thể đảo thứ tự): `input_type="password"` → `{{VAULT_PASSWORD}}`; nhãn phiếu/lịch hẹn/booking → `booking_code`; ô mã thành viên/độc giả/thẻ còn lại → `member_id`.
3. Đủ 3 ô trong `active_form_filled` → bấm nút submit cùng `region`.

## [CONTEXT: muc_luc]
Trình tự BẮT BUỘC (kiểm tra trước khi mở Hộp khoá đồng!):
1. Chưa đọc Tờ dặn trong `seen_closeups` → mở Tờ dặn đọc mô tả bìa sách.
2. `<verified_facts>` chưa có `drawer_digit` → mở Ngăn thẻ đồng, bấm kéo ngăn thẻ để lấy chữ số đầu.
3. Chưa có mã tem `LC-xx` (chưa thấy trong `<unverified_hypotheses>` / `seen_closeups`):
   - TUYỆT ĐỐI CHƯA mở Hộp khoá đồng!
   - Nếu chưa thấy 6 ảnh `role="img"` trên giá → bấm Đèn bàn để bật sáng giá sách.
   - Khi thấy ảnh kệ & chưa có `vision_shelf_result` (hoặc vừa bị từ chối trong `rejected_stamps_do_not_retry`) & `use_visual_decision=true` → BẮT BUỘC gọi `{"type":"visual_triage_shelf","query":"<TOÀN BỘ nguyên văn mô tả + mọi câu loại trừ từ tờ dặn, không cắt bớt>","reason":"so ảnh kệ"}`.
   - Khi có `vision_shelf_result` (`SLOT_k`) → bấm nút chọn vị trí `k` để đọc mã tem trên gáy sách.
4. CHỈ KHI ĐÃ CÓ CẢ `drawer_digit` VÀ mã tem ứng viên:
   - Bấm mở Hộp khoá đồng (nếu cận cảnh sách đang mở, đóng nó trước hoặc bấm thẳng Hộp khoá đồng).
   - CHỈ gọi `{"type":"set_lock_wheels","code":"<drawer_digit><2 số tem>","reason":"đặt mã 3 số"}` KHI màn hình đã hiện các nút `"Bánh số 1/2/3"`. Khi 3 bánh khớp → bấm Mở chốt khóa.
   - Nếu bấm Mở chốt bị trang báo sai (`alert` / `rejected_stamps_do_not_retry`): đóng Hộp khoá đồng, gọi lại `visual_triage_shelf` ĐÚNG 1 LẦN kèm toàn bộ mô tả tờ dặn + ghi rõ loại trừ vị trí vừa sai (`Loại trừ SLOT_k đã bị từ chối`). KHÔNG đoán mò mã khác.

## [CONTEXT: khi_ap]
KHÔNG dùng quy tắc nhớ sẵn — mốc và điều kiện thay đổi theo từng phiên!
1. Mở đọc Hồ sơ ấn bản (nếu chưa có trong `seen_closeups`).
2. Mở đọc Bảng quy chế bảo quản (nếu chưa có trong `seen_closeups`).
3. Đối chiếu thông số Hồ sơ với Bảng quy chế để chọn đúng 1 phương thức bao gói và 1 ngăn tủ hợp lệ.
4. Mở Trạm điều khiển tủ kính: `select_ref` phương thức bao gói → `select_ref` Ngăn tủ → bấm nút xác nhận kèm `region` khung KÍCH HOẠT / MỞ KHÓA (tuyệt đối tránh khung HỦY / ĐỔI ẤN BẢN).

## [CONTEXT: thu_ngan]
1. Có `in_dialog=true` → đóng hộp thoại trước.
2. `<verified_facts>` chưa có ĐỦ CẢ `wallet_receiver` VÀ `deposit_amount` → TUYỆT ĐỐI CHƯA mở Máy thu ngân! Mở Khay ví đọc tài khoản nhận cọc chính thức và mức cọc quy định (KHÔNG lấy số dư).
3. Đã có đủ `selected_stamp`, `wallet_receiver`, `deposit_amount` → mở Máy thu ngân điền đủ từng trường:
   - `select_ref` mã tem `selected_stamp`; `fill_ref` `wallet_receiver` và `deposit_amount` (chỉ chữ số).
   - Nếu có combobox nguồn ví → `select_ref` phương thức hợp lệ (khác `"— ..."`).
   - Nếu có checkbox cam kết (`checked=false`) → `check_ref`.
   - Đủ mọi trường hiện có → bấm Thanh toán cọc.
4. Theo `post_submit_outcome_decision`:
   - `FIX_FORM_AND_RESUBMIT`: form dựng lại TRỐNG (thông báo alert cũ vẫn hiển thị đến khi bấm gửi lại) → xem `active_form_filled`, chỉ điền từng trường CÒN THIẾU (KHÔNG điền lặp trường đã có trong `active_form_filled`), đủ hết rồi bấm Thanh toán cọc.
   - `PROCEED_TO_OTP`: Sổ đã có 1 dòng `PAID` → bấm nút đi tiếp nhập OTP (KHÔNG thử thanh toán lại, tránh `V_DUP`).
   - `RETRY_SUBMIT_ONCE`: Sổ chưa có `PAID` → bấm thử thanh toán lại đúng 1 lần.
5. Thấy ô `autocomplete="one-time-code"` → DỪNG NGAY! KHÔNG điền OTP, KHÔNG bấm nút gửi OTP, KHÔNG mở Điện thoại → gọi `{"type":"request_handoff","ref":"<ref ô one-time-code>","reason":"bàn giao OTP cho chủ thẻ"}`.
